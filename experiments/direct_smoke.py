"""Launch the dev build with a disposable profile and a direct OpenCode executable."""

import argparse
import json
import sqlite3
import subprocess
import time

import gui_regression as ui
from fixture import env, root, main, other, llm
from gui import base, snap

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--import-thread",
    action="store_true",
    help="Import the session in a fresh Zed profile before moving it",
)
args = parser.parse_args()
profile = root / "zed-profile"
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


def launch(profile):
    child = subprocess.Popen(
        [base / "run-zed-local.sh", main],
        env={**env, "ZED_MOVE_DATA_DIR": str(profile)},
        cwd=main,
        start_new_session=True,
    )
    (base / "demo-pid").write_text(str(child.pid))
    return child


def open_project():
    ui.window, ui.pid = ui.wait_for(ui.find_window)
    time.sleep(3)
    assert root.name.startswith("opencode-move-history-")
    ui.send("Return")
    time.sleep(1)


def saved():
    with sqlite3.connect(f"file:{profile}/db/0-dev/db.sqlite?mode=ro", uri=True) as db:
        return db.execute(
            "SELECT hex(thread_id), session_id, folder_paths FROM sidebar_threads WHERE session_id IS NOT NULL"
        ).fetchall()


print(root)
if args.import_thread:
    subprocess.run(
        ["git", "branch", "-m", "review-target"], cwd=other, env=env, check=True
    )
child = launch(profile)
try:
    open_project()
    snap(ui.window, "direct-start")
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
    if args.import_thread:
        ui.send("ctrl+q")
        status = child.wait(timeout=20)
        assert status == 0, status
        profile = root / "import-profile"
        child = launch(profile)
        open_project()
        assert saved() == []
        ui.send("ctrl+alt+j", (140, 690))
        log = profile / "logs/Zed.log"
        ui.wait_for(
            lambda: log.exists() and 'connection; name="zed"' in log.read_text()
        )
        time.sleep(2)
        snap(ui.window, "import-dialog")
        ui.send("ctrl+Return")
        ui.wait_for(lambda: len(saved()) == 1)
        ((thread, imported_session, directory),) = saved()
        assert imported_session == session and directory == str(main)
        ui.send((90, 122))
        time.sleep(2)
        snap(ui.window, "import-opened")
        ui.send("ctrl+alt+j")
    ui.send("ctrl+shift+p", "+move thread to worktree")
    snap(ui.window, "direct-palette")
    ui.send("Return")
    time.sleep(0.7)
    snap(ui.window, "direct-picker")
    if args.import_thread:
        ui.send("+REVIEW")
        snap(ui.window, "import-branch-filter")
        ui.send("Return")
    else:
        ui.send((295, 124))
    ui.wait_for(lambda: saved() == [(thread, session, str(other))])
    time.sleep(3)
    ui.send((93, 602), "+SECOND-TURN", "Return")
    ui.wait_for(lambda: (other / "created.txt").exists())
    time.sleep(1)
    assert not (main / "created.txt").exists()
    history = json.loads((root / "messages.jsonl").read_text().splitlines()[-1])
    for prompt in ("FIRST-TURN", "SECOND-TURN"):
        assert sum(prompt in str(msg) for msg in history if msg["role"] == "user") == 1
    assert "OTHER-CONTENT" in str(history)
    assert saved() == [(thread, session, str(other))]
finally:
    if child.poll() is None and hasattr(ui, "window"):
        snap(ui.window, "direct-last")
        ui.send("ctrl+q")
    status = child.wait(timeout=15)
    subprocess.run(["opencode", "service", "stop"], env=env, cwd=main, check=True)
    llm.shutdown()
assert status == 0, status
print("PASS", thread, session)
