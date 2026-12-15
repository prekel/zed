from pathlib import Path
import os
import subprocess
import json

from fixture import root, main, llm, env

base = Path(__file__).resolve().parent

zed = root / "XDG_CONFIG_HOME/zed"
zed.mkdir()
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
env.update(
    LD_LIBRARY_PATH=str(base / "sysroot/usr/lib/x86_64-linux-gnu"),
    WAYLAND_DISPLAY="",
    ZED_ALLOW_EMULATED_GPU="1",
    ZED_RELEASE_CHANNEL="dev",
    OPENCODE_TEST_HOME=str(root),
    OPENCODE_DISABLE_MODELS_FETCH="true",
)
print(root, flush=True)
(base / "demo-root").write_text(str(root))
binary = Path(os.environ.get("TEST_ZED", base.parent / "target/debug/zed"))
opened = main
try:
    while True:
        zed_process = subprocess.Popen(
            [binary, opened], cwd=opened, env=env, start_new_session=True
        )
        (base / "demo-pid").write_text(str(zed_process.pid))
        status = zed_process.wait()
        if not (base / "restart-demo").exists():
            break
        opened = root / ((base / "restart-demo").read_text().strip() or "main")
        (base / "restart-demo").unlink()
finally:
    subprocess.run(["opencode", "service", "stop"], env=env, cwd=main)
    llm.shutdown()
