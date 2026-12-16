#!/usr/bin/env python3
import json
import os
import select
import socket
import subprocess
import time
from fixture import root, main, other, third, llm, env, requests


class ACP:
    def __init__(self):
        self.p = subprocess.Popen(
            ["opencode", "acp"],
            cwd=main,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=open(root / "acp.log", "ab"),
            bufsize=0,
        )
        self.seq = 0

    def req(self, method, params):
        self.seq += 1
        i = self.seq
        self.p.stdin.write(
            (
                json.dumps(
                    {"jsonrpc": "2.0", "id": i, "method": method, "params": params}
                )
                + "\n"
            ).encode()
        )
        updates = []
        end = time.monotonic() + 90
        buf = b""
        while time.monotonic() < end:
            ready, _, _ = select.select([self.p.stdout], [], [], end - time.monotonic())
            if not ready:
                break
            ch = os.read(self.p.stdout.fileno(), 1)
            if not ch:
                break
            if ch != b"\n":
                buf += ch
                continue
            item = json.loads(buf)
            buf = b""
            if item.get("id") == i and ("result" in item or "error" in item):
                if "error" in item:
                    raise RuntimeError(f"{method}: {item}, updates={updates}")
                return item["result"], updates
            if "id" in item and item.get("method") == "session/request_permission":
                opts = item["params"]["options"]
                choice = next(
                    (
                        x
                        for x in opts
                        if x.get("kind") in ("allow_once", "allow_always")
                    ),
                    None,
                )
                if not choice:
                    raise RuntimeError("No allow option: " + str(opts))
                self.p.stdin.write(
                    (
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": item["id"],
                                "result": {
                                    "outcome": {
                                        "outcome": "selected",
                                        "optionId": choice["optionId"],
                                    }
                                },
                            }
                        )
                        + "\n"
                    ).encode()
                )
            updates.append(item)
        raise RuntimeError(
            f"{method} timed out/exited {self.p.poll()}; updates={updates}; root={root}"
        )

    def init(self):
        return self.req(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": {"name": "history-probe", "version": "1"},
            },
        )

    def close(self):
        self.p.terminate()
        self.p.wait(timeout=10)


def prompt(acp, sid, text):
    return acp.req(
        "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}
    )


a = ACP()
a.init()
new, _ = a.req("session/new", {"cwd": str(main), "mcpServers": []})
sid = new["sessionId"]
print("session ID", sid, flush=True)
first, updates = prompt(a, sid, "FIRST-TURN")
print("first prompt", first, "updates", json.dumps(updates), flush=True)
assert first["stopReason"] == "end_turn"
a.req("session/close", {"sessionId": sid})
a.close()


def move(destination, expect_success=True):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        ["opencode", "serve", "--hostname", "127.0.0.1", "--port", str(port)],
        cwd=main,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        time.sleep(2)
        if destination == other:
            info = subprocess.check_output(
                [
                    "opencode",
                    "api",
                    "--server",
                    f"http://127.0.0.1:{port}",
                    "session.get",
                    "--param",
                    f"sessionID={sid}",
                ],
                cwd=main,
                env=env,
                timeout=30,
            )
            assert json.loads(info)["data"]["location"]["directory"] == str(main), info
            print("Confirmed session still in main before move")
        result = subprocess.run(
            [
                "opencode",
                "api",
                "--server",
                f"http://127.0.0.1:{port}",
                "session.move",
                "--param",
                f"sessionID={sid}",
                "--data",
                json.dumps({"directory": str(destination)}),
            ],
            cwd=main,
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
        )
        print(
            "move",
            destination,
            result.returncode,
            result.stdout,
            result.stderr,
            flush=True,
        )
        if expect_success:
            result.check_returncode()
        else:
            assert result.returncode != 0, "invalid destination unexpectedly accepted"
        time.sleep(2)
    finally:
        server.terminate()
        server.wait(timeout=10)


a = ACP()
a.init()
for method, code in [("session/load", -32602), ("session/move", -32601)]:
    try:
        _, updates = a.req(
            method, {"sessionId": sid, "cwd": str(other), "mcpServers": []}
        )
    except RuntimeError as error:
        assert str(code) in str(error), error
        print("Observed", method, code)
    else:
        assert method == "session/load", method
        assert "FIRST-TURN" in json.dumps(updates)
        a.req("session/close", {"sessionId": sid})
a.close()
move(other)
a = ACP()
a.init()
_, history = a.req(
    "session/load", {"sessionId": sid, "cwd": str(other), "mcpServers": []}
)
print("loaded history", json.dumps(history), flush=True)
assert "FIRST-TURN" in json.dumps(history) and "MOCK-RESPONSE" in json.dumps(history)
second, updates = prompt(a, sid, "SECOND-TURN")
print("second prompt", second, "updates", json.dumps(updates), flush=True)
print("requests", len(requests), flush=True)
assert second["stopReason"] == "end_turn"
assert "OTHER-CONTENT" in json.dumps(requests)
assert "MAIN-CONTENT" not in json.dumps(requests)
assert (other / "created.txt").read_text() == "WRITTEN-IN-OTHER\n"
assert not (main / "created.txt").exists()
a.req("session/close", {"sessionId": sid})
a.close()
a = ACP()
a.init()
_, replay = a.req(
    "session/load", {"sessionId": sid, "cwd": str(other), "mcpServers": []}
)
replay_text = json.dumps(replay)
print("replay", replay_text, flush=True)
assert replay_text.count("FIRST-TURN") == 1 and replay_text.count("SECOND-TURN") == 1
assert "call_read" in replay_text and "WRITTEN-IN-OTHER" in replay_text
absolute, updates = prompt(a, sid, "ABSOLUTE-TURN")
assert absolute["stopReason"] == "end_turn"
assert "MAIN-CONTENT" in json.dumps(requests[-1]["messages"]), (
    "expected explicit path to old marker"
)
print("Confirmed explicit absolute path to main is not redirected")
a.req("session/close", {"sessionId": sid})
a.close()
move(root / "missing", expect_success=False)
a = ACP()
a.init()
_, unchanged = a.req(
    "session/load", {"sessionId": sid, "cwd": str(other), "mcpServers": []}
)
assert "FIRST-TURN" in json.dumps(unchanged)
a.req("session/close", {"sessionId": sid})
a.close()
for dest in (third, main):
    move(dest)
    a = ACP()
    a.init()
    _, replay = a.req(
        "session/load", {"sessionId": sid, "cwd": str(dest), "mcpServers": []}
    )
    assert "FIRST-TURN" in json.dumps(replay) and "call_read" in json.dumps(replay)
    listing, _ = a.req("session/list", {"cwd": str(dest)})
    assert sum(x["sessionId"] == sid for x in listing["sessions"]) == 1
    a.req("session/close", {"sessionId": sid})
    a.close()
llm.shutdown()
print("PASS", root)
