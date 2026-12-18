#!/usr/bin/env python3
"""Exercise real OpenCode with a local OpenAI-compatible provider and isolated data."""

import json
import os
import pathlib
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

root = pathlib.Path(tempfile.mkdtemp(prefix="opencode-move-history-"))
main, other, third = root / "main", root / "other", root / "third"
main.mkdir()


def git(*args):
    subprocess.run(
        ["git", "-C", str(main), *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


git("init")
git("config", "user.name", "ACP Test")
git("config", "user.email", "acp@example.invalid")
(main / "marker.txt").write_text("MAIN-CONTENT\n")
git("add", "marker.txt")
git("commit", "-m", "initial")
if os.environ.get("ZED_TEST_SINGLE_WORKTREE") != "1":
    git("worktree", "add", "-b", "other", str(other))
    (other / "marker.txt").write_text("OTHER-CONTENT\n")
    git("worktree", "add", "-b", "third", str(third))
    (third / "marker.txt").write_text("THIRD-CONTENT\n")
requests = []


class LLM(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        requests.append(data)
        names = [tool.get("function", {}).get("name") for tool in data.get("tools", [])]
        with (root / "tools.jsonl").open("a") as log:
            print(json.dumps(names), file=log)
        msgs = data.get("messages", [])
        with (root / "messages.jsonl").open("a") as log:
            print(json.dumps(msgs), file=log)
        for _ in range(300):
            if not (root / "hold").exists():
                break
            time.sleep(0.1)
        last_user = max(
            (i for i, m in enumerate(msgs) if m.get("role") == "user"), default=-1
        )
        latest = json.dumps(msgs[last_user]) if msgs else ""
        second = "SECOND-TURN" in latest
        edit = "EDIT-TURN" in latest
        absolute = "ABSOLUTE-TURN" in latest
        tool_count = sum(m.get("role") == "tool" for m in msgs[last_user + 1 :])
        if ((second or edit) and tool_count < 2) or (absolute and tool_count == 0):
            tool_name = "read" if tool_count == 0 else "write"
            tool_input = (
                {"path": "marker.txt"}
                if tool_count == 0
                else {"path": "created.txt", "content": "WRITTEN-IN-OTHER\n"}
            )
            if edit and tool_count == 1:
                tool_input = {"path": "marker.txt", "content": "EDITED-IN-THIRD\n"}
            if absolute:
                tool_input = {"path": str(main / "marker.txt")}
            chunks = [
                {
                    "choices": [
                        {
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_"
                                        + tool_name
                                        + ("_edit" if edit else ""),
                                        "type": "function",
                                        "function": {
                                            "name": tool_name,
                                            "arguments": "",
                                        },
                                    }
                                ],
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {
                                            "arguments": json.dumps(tool_input)
                                        },
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        else:
            message = "MOCK-RESPONSE"
            if os.getenv("ZED_TEST_TITLE_PLUGIN") and "<excerpt>" in latest:
                message = "Plugin update" if "Validate edits" in latest else "Plugin title"
            elif data.get("model") == "title-test":
                with (root / "title-requests.jsonl").open("a") as log:
                    print(json.dumps(data), file=log)
                if "Check history" in latest:
                    message = "History check"
                elif "Validate edits" in latest:
                    message = "Worktree validation"
                elif "Review worktrees" in latest:
                    message = "Worktree title"
                else:
                    message = "First title"
            elif "## Objective" in latest and not str(
                msgs[last_user].get("content")
            ).startswith("<conversation-checkpoint>"):
                if "HIGH-USAGE-AGAIN" in str(msgs):
                    active = "Check history"
                else:
                    active = "Validate edits" if "HIGH-USAGE" in str(msgs) else "(none)"
                message = (
                    "## Objective\n- Review worktrees\n\n## Requirements\n- PRIVATE-FILES\n"
                    "## Decisions\n- (none)\n## Work State\n### Completed\n- (none)\n"
                    f"### Active\n- {active}\n### Blocked\n- (none)\n## Next Move\n1. (none)\n"
                    "## Relevant Files\n- (none)\n## Important Context\n- (none)"
                )
            if "UNRELATED" in latest and (root / "session-link").exists():
                message = f"[Open session]({(root / 'session-link').read_text()})"
            chunks = [
                {"choices": [{"delta": {"role": "assistant"}, "finish_reason": None}]},
                {"choices": [{"delta": {"content": message}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            ]
        tokens = (
            95000 if "HIGH-USAGE" in latest and "## Objective" not in latest else 10
        )
        chunks.append(
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": tokens,
                    "completion_tokens": 1,
                    "total_tokens": tokens + 1,
                },
            }
        )
        payload = (
            "".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
            + "data: [DONE]\n\n"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload.encode())))
        self.end_headers()
        self.wfile.write(payload.encode())


llm = ThreadingHTTPServer(("127.0.0.1", 0), LLM)
threading.Thread(target=llm.serve_forever, daemon=True).start()
env = {
    key: value
    for key, value in os.environ.items()
    if not (
        key.endswith("_API_KEY")
        or key.endswith("_TOKEN")
        or key.startswith("OPENCODE_")
    )
}
env.update(
    {
        "HOME": str(root),
        "OPENCODE_TEST_HOME": str(root),
        "OPENCODE_DB": str(root / "opencode.db"),
        "OPENCODE_PASSWORD": "isolated-test-password",
        "OPENCODE_DISABLE_AUTOUPDATE": "true",
        "OPENCODE_DISABLE_MODELS_FETCH": "true",
        "OPENCODE_DISABLE_FILEWATCHER": "true",
        "OPENCODE_FLAGS": "-full_codemode",
        "OPENCODE_CONFIG_DIR": str(root / "config"),
    }
)
for key in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
    env[key] = str(root / key)
    pathlib.Path(env[key]).mkdir()
config = root / "config"
config.mkdir()
(config / "opencode.json").write_text(
    json.dumps(
        {
            "update": "disable",
            "plugins": [os.environ["ZED_TEST_TITLE_PLUGIN"]] if os.getenv("ZED_TEST_TITLE_PLUGIN") else [],
            "model": "test/test-model",
            "providers": {
                "test": {
                    "name": "Test",
                    "package": "@opencode/ai/providers/openai-compatible",
                    "settings": {
                        "apiKey": "test-key",
                        "baseURL": f"http://127.0.0.1:{llm.server_port}/v1",
                    },
                    "models": {
                        "test-model": {
                            "name": "Test Model",
                            "capabilities": {
                                "tools": True,
                                "input": ["text"],
                                "output": ["text"],
                            },
                            "cost": {"input": 0, "output": 0},
                            "limit": {"context": 100000, "output": 10000},
                        }
                    },
                }
            },
        }
    )
)

env.update(
    HTTP_PROXY="http://127.0.0.1:1",
    HTTPS_PROXY="http://127.0.0.1:1",
    NO_PROXY="127.0.0.1,localhost",
)
