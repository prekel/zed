"""Launch the dev build with a disposable profile and a direct OpenCode executable."""

import json
import sqlite3
import subprocess
import time

import gui_regression as ui
from fixture import env, root, main, other, llm
from gui import base, snap

profile = root / "zed-profile"
env["ZED_MOVE_DATA_DIR"] = str(profile)
(profile / "config").mkdir(parents=True)
keymap = [
    {
        "context": "Workspace",
        "bindings": {
            "ctrl-alt-o": ["agent::NewExternalAgentThread", {"agent": "OpenCode"}]
        },
    }
]
(profile / "config/keymap.json").write_text(json.dumps(keymap))


def saved():
    with sqlite3.connect(f"file:{profile}/db/0-dev/db.sqlite?mode=ro", uri=True) as db:
        return db.execute(
            "SELECT hex(thread_id), session_id, folder_paths FROM sidebar_threads WHERE session_id IS NOT NULL"
        ).fetchall()


print(root)
child = subprocess.Popen(
    [base / "run-zed-local.sh", main], env=env, cwd=main, start_new_session=True
)
(base / "demo-pid").write_text(str(child.pid))
try:
    ui.window, ui.pid = ui.wait_for(ui.find_window)
    time.sleep(3)
    snap(ui.window, "direct-start")
    assert root.name.startswith("opencode-move-history-")
    ui.send("Return")
    time.sleep(1)
    log = profile / "logs/Zed.log"
    ui.send("ctrl+alt+o")
    ui.wait_for(lambda: log.exists() and 'connection; name="zed"' in log.read_text())
    time.sleep(2)
    snap(ui.window, "direct-agent")
    ui.send((93, 602), "+FIRST-TURN", "Return")
    ui.wait_for(lambda: (root / "messages.jsonl").exists())
    time.sleep(2)
    ((thread, session, directory),) = saved()
    assert directory == str(main)
    ui.send("ctrl+shift+p", "+move thread to worktree")
    snap(ui.window, "direct-palette")
    ui.send("Return")
    time.sleep(0.7)
    snap(ui.window, "direct-picker")
    ui.send((295, 124))
    ui.wait_for(lambda: saved() == [(thread, session, str(other))])
    time.sleep(3)
    ui.send((93, 602), "+SECOND-TURN", "Return")
    ui.wait_for(lambda: (other / "created.txt").exists())
    time.sleep(1)
    assert not (main / "created.txt").exists()
    assert "OTHER-CONTENT" in (root / "messages.jsonl").read_text()
    assert saved() == [(thread, session, str(other))]
    print("PASS", thread, session)
finally:
    if child.poll() is None and hasattr(ui, "window"):
        snap(ui.window, "direct-last")
        ui.send("ctrl+q")
    child.wait(timeout=15)
    subprocess.run(["opencode", "service", "stop"], env=env, cwd=main)
    llm.shutdown()
