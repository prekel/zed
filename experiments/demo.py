from pathlib import Path
import subprocess
import json

from fixture import root, main, llm, env

base = Path(__file__).resolve().parent

zed = root / "XDG_DATA_HOME/zed/config"
zed.mkdir(parents=True)
server = {"type": "custom", "command": str(base / "probe_opencode.py"), "args": ["acp"]}
(zed / "settings.json").write_text(
    json.dumps(
        {
            "agent_servers": {"OpenCode": server},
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
                        {"agent": "OpenCode"},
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
    subprocess.run(["opencode", "service", "stop"], env=env, cwd=main)
    llm.shutdown()
