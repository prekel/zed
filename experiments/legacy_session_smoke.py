"""Exercise both OpenCode registry IDs and deep links with disposable Zed profiles."""
import json
import sqlite3
import subprocess
import time

import gui_regression as ui
from fixture import env, root, main, other, llm
from gui import base, snap

ui.root = root
legacy = root / "legacy"
fresh = root / "fresh"
server = {"type": "custom", "command": str(base / "probe_opencode.py"), "args": ["acp"]}
child = None


def start(profile, target, *agents):
    global child
    config = profile / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text(json.dumps({
        "agent_servers": {agent: server for agent in agents},
        "session": {"trust_all_worktrees": True},
        "telemetry": {"metrics": False, "diagnostics": False},
    }))
    (config / "keymap.json").write_text(json.dumps([{
        "context": "Workspace",
        "bindings": {"ctrl-alt-o": ["agent::NewExternalAgentThread", {"agent": agents[0]}]},
    }]))
    child = subprocess.Popen(
        [base / "run-zed-local.sh", target],
        env={**env, "ZED_MOVE_DATA_DIR": str(profile)},
        cwd=other,
        start_new_session=True,
    )
    (base / "demo-pid").write_text(str(child.pid))
    ui.window, ui.pid = ui.wait_for(ui.find_window)
    time.sleep(3)


def stop():
    ui.send("ctrl+q")
    assert child.wait(timeout=20) == 0


def rows(profile):
    with sqlite3.connect(ui.database_uri(profile), uri=True) as db:
        return db.execute(
            "SELECT hex(thread_id),session_id,folder_paths,agent_id,archived "
            "FROM sidebar_threads WHERE session_id IS NOT NULL"
        ).fetchall()


def check_load(previous):
    ui.wait_for(lambda: any(
        item["sessionId"] == session and item["cwd"] == str(main)
        for item in ui.loads()[previous:]
    ))
    time.sleep(2)


print(root)
try:
    start(legacy, main, "opencode-v2")
    ui.send("ctrl+alt+o")
    time.sleep(4)
    ui.send((93, 602), "+FIRST-TURN", "Return")
    ui.wait_for(lambda: (root / "messages.jsonl").exists())
    time.sleep(2)
    ((thread, session, directory, agent_id, archived),) = rows(legacy)
    assert (directory, agent_id, archived) == (str(main), "opencode-v2", 0)
    link = f"zed://agent/session/opencode/{session}"
    stop()
    print("legacy created", thread, session)
    start(legacy, other, "opencode", "opencode-v2")
    ui.send("ctrl+alt+j", (140, 690))
    time.sleep(4)
    snap(ui.window, "legacy-migrate")
    ui.send((568, 305))
    time.sleep(2)
    expected = [(thread, session, str(main), "opencode", 0)]
    assert rows(legacy) == expected
    print("migration", rows(legacy))
    stop()
    previous = len(ui.loads())
    start(legacy, link, "opencode")
    check_load(previous)
    assert rows(legacy) == expected
    snap(ui.window, "legacy-restart")
    print("reopened with only opencode")
    stop()
    previous = len(ui.loads())
    start(fresh, link, "opencode")
    snap(ui.window, "legacy-import")
    assert not rows(fresh)
    ui.send((880, 672))
    time.sleep(5)
    print("import", rows(fresh), ui.loads()[previous:])
    snap(ui.window, "legacy-open")
    check_load(previous)
    ((_, imported, location, agent, archived),) = rows(fresh)
    assert (imported, location, agent, archived) == (session, str(main), "opencode", 0)
    stop()
    history = root / "history"
    start(history, other, "opencode")
    ui.send("ctrl+alt+j", (140, 690))
    time.sleep(4)
    ui.send("ctrl+Return")
    ui.wait_for(lambda: len(rows(history)) == 1)
    ((stored_id, imported, location, agent, archived),) = rows(history)
    assert (imported, location, agent, archived) == (session, str(main), "opencode", 1)
    stop()
    previous = len(ui.loads())
    start(history, link, "opencode")
    snap(ui.window, "legacy-restore")
    ui.send((880, 672))
    check_load(previous)
    assert rows(history) == [(stored_id, session, str(main), "opencode", 0)]
    print("PASS restored imported session")
    stop()
finally:
    if child and child.poll() is None:
        snap(ui.window, "legacy-last")
        stop()
    subprocess.run(["opencode", "service", "stop"], env=env, cwd=main)
    llm.shutdown()
