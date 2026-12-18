"""Local Responses endpoint for the real Codex ACP adapter, with no user credentials."""

import json
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from fixture import root, env


class Responses(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        messages = data["input"]
        with (root / "responses.jsonl").open("a") as out:
            print(json.dumps(messages), file=out)
        for _ in range(300):
            if not (root / "hold").exists():
                break
            time.sleep(.1)
        number = len((root / "responses.jsonl").read_text().splitlines())
        trigger = "Check history" in str(messages[-1]) and data.get("tools")
        usage = 70000 if trigger else 3
        if data.get("tools") and messages[-1].get("role") == "user" and not trigger and "summar" not in str(messages[-1]).lower():
            item = dict(
                type="function_call",
                name="exec_command",
                call_id=f"call_{number}",
                arguments=json.dumps({"cmd": "cat marker.txt | tee observed.txt"}),
            )
        else:
            item = dict(
                type="message",
                id=f"msg_{number}",
                role="assistant",
                content=[dict(type="output_text", text="Codex fixture")],
            )
        response = dict(id=f"resp_{number}")
        events = [
            dict(type="response.created", response=response),
            dict(type="response.output_item.done", item=item),
            dict(type="response.completed", response=dict(
                **response, status="completed",
                usage=dict(input_tokens=usage, output_tokens=2, total_tokens=usage+2),
            )),
        ]
        body = "".join(
            f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def configure():
    adapter = shutil.which("codex-acp")
    if not adapter:
        raise RuntimeError("Add @agentclientprotocol/codex-acp to PATH")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Responses)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = root / "codex"
    home.mkdir()
    for name in list(env):
        if name.startswith(("CODEX_", "OPENAI_", "DEFAULT_AUTH_REQUEST")):
            del env[name]
    env.update(CODEX_HOME=str(home), OPENAI_API_KEY="fixture", CODEX_API_KEY="fixture",
               ZED_FIXTURE_CODEX=adapter)
    (home / "config.toml").write_text(f"""
model_auto_compact_token_limit=40000
model_provider="fixture"
model="gpt-5.4"
approval_policy="never"
sandbox_mode="workspace-write"
[model_providers.fixture]
name="fixture"
base_url="http://127.0.0.1:{server.server_port}/v1"
wire_api="responses"
env_key="OPENAI_API_KEY"
""")
