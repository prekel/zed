#!/usr/bin/env python3
"""Pass through to real OpenCode, with optional faults in the isolated test profile."""

import json
import os
import subprocess
import sys
from pathlib import Path

root = Path(os.environ["HOME"])
assert root.name.startswith("opencode-move-history-")
args = sys.argv[1:]


def trace(item):
    with (root / "trace.jsonl").open("a") as out:
        print(json.dumps(item), file=out)


trace(args)
if args[:2] == ["api", "session.get"] and (root / "fail-get").exists():
    sys.exit("Injected lookup failure")
if args[:2] == ["api", "session.move"] and (root / "reject").exists():
    sys.exit("Injected move failure")
if args[:2] == ["api", "session.move"] and (root / "lost-ack").exists():
    subprocess.run(["opencode", *args], check=True)
    sys.exit("Injected lost acknowledgment after real move")
if args != ["acp"]:
    os.execvp("opencode", ["opencode", *args])
command = [os.environ["ZED_FIXTURE_CODEX"]] if "ZED_FIXTURE_CODEX" in os.environ else ["opencode", *args]
child = subprocess.Popen(command, stdin=subprocess.PIPE)
try:
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        method = msg.get("method")
        if method in ("session/resume", "session/load", "session/prompt", "session/close", "session/set_title"):
            trace(msg)
        if method in ("session/load", "session/resume"):
            if (root / "crash").exists():
                sys.exit(1)
            if (root / "fail-load").exists():
                print(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {
                                "code": -32603,
                                "message": "Injected load failure",
                            },
                        }
                    ),
                    flush=True,
                )
                continue
        child.stdin.write(line)
        child.stdin.flush()
finally:
    child.stdin.close()
    child.wait(timeout=10)
