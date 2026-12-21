from pathlib import Path
import os
import subprocess
import json

from fixture import root, main, llm, env

base = Path(__file__).resolve().parent

zed = root / "XDG_DATA_HOME/zed/config"
zed.mkdir(parents=True)
env["LOCAL_TITLE_API_KEY"] = "mock-key"
agent = "opencode-v2" if os.getenv("ZED_TEST_LEGACY_OPENCODE") else "OpenCode"
if os.getenv("ZED_TEST_CODEX"):
    from codex_fixture import configure
    configure()
    agent = "codex-acp"
server = {"type": "custom", "command": str(base / "probe_opencode.py"), "args": ["acp"]}
(zed / "settings.json").write_text(
    json.dumps(
        {
            "agent_servers": {agent: server},
            "agent": {
                "commit_message_model": {
                    "provider": "local-title",
                    "model": "title-test",
                }
            },
            "language_models": {
                "openai_compatible": {
                    "local-title": {
                        "api_url": f"http://127.0.0.1:{llm.server_port}/v1",
                        "available_models": [
                            {"name": "title-test", "max_tokens": 8192}
                        ],
                    }
                }
            },
            "session": {"trust_all_worktrees": True},
            "telemetry": {"metrics": False, "diagnostics": False},
        }
    )
)
(zed / "keymap.json").write_text(
    json.dumps(
        [
            {
                "context": "Workspace",
                "bindings": {
                    "ctrl-alt-o": [
                        "agent::NewExternalAgentThread",
                        {"agent": agent},
                    ],
                    "ctrl-alt-m": "agent::MoveThreadToWorktree",
                },
            }
        ]
    )
)
env["ZED_MOVE_DATA_DIR"] = str(zed.parent)
print(root, flush=True)
(base / "demo-root").write_text(str(root))
binary = base / "run-zed-local.sh"
opened = main
try:
    while True:
        zed_process = subprocess.Popen(
            [binary, opened],
            cwd=opened if isinstance(opened, Path) else main,
            env=env,
            start_new_session=True,
        )
        (base / "demo-pid").write_text(str(zed_process.pid))
        status = zed_process.wait()
        if not (base / "restart-demo").exists():
            raise SystemExit(status)
        target = (base / "restart-demo").read_text().strip() or "main"
        opened = target if target.startswith("zed://agent/session/") else root / target
        (base / "restart-demo").unlink()
finally:
    if agent in ("OpenCode", "opencode-v2"):
        subprocess.run(["opencode", "service", "stop"], env=env, cwd=main)
    llm.shutdown()
