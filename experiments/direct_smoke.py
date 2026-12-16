"""Launch the test build with a disposable profile and a direct OpenCode executable."""

import argparse
import json
import sqlite3
import subprocess
import time

import gui_regression as ui
from fixture import env, root, main, other, llm
from gui import base, snap

parser = argparse.ArgumentParser(description=__doc__)
mode = parser.add_mutually_exclusive_group()
mode.add_argument(
    "--import-thread",
    action="store_true",
    help="Import the session in a fresh Zed profile before moving it",
)
mode.add_argument(
    "--external-move",
    choices=("worktree", "project", "failed-load", "live", "race"),
    help="Move via the real OpenCode API outside Zed, then recover the existing thread",
)
args = parser.parse_args()
profile = root / "zed-profile"
(profile / "config").mkdir(parents=True)
keymap = [
    {
        "context": "Workspace",
        "bindings": {
            "ctrl-alt-m": "agent::MoveThreadToWorktree",
            "ctrl-alt-o": ["agent::NewExternalAgentThread", {"agent": "OpenCode"}],
        },
    }
]
(profile / "config/keymap.json").write_text(json.dumps(keymap))


if args.external_move:
    ui.root = root
    (profile / "config/settings.json").write_text(
        json.dumps(
            {
                "agent_servers": {
                    "OpenCode": {
                        "type": "custom",
                        "command": str(base / "probe_opencode.py"),
                        "args": ["acp"],
                    }
                },
                "session": {"trust_all_worktrees": True},
            }
        )
    )


def move_externally(destination):
    param = ["--param", f"sessionID={session}"]

    def api(*args):
        return subprocess.check_output(
            ["opencode", "api", *args], env=env, cwd=main, timeout=20
        )

    api("session.move", *param, "--data", json.dumps({"directory": str(destination)}))
    ui.wait_for(
        lambda: json.loads(api("session.get", *param))["data"]["location"]["directory"]
        == str(destination)
    )


def launch(profile, path=main):
    child = subprocess.Popen(
        [base / "run-zed-local.sh", path],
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
    with sqlite3.connect(ui.database_uri(profile), uri=True) as db:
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
    time.sleep(4)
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
    destination = other
    if args.external_move:
        if args.external_move != "live":
            ui.send("ctrl+q")
            assert child.wait(timeout=20) == 0
        if args.external_move in ("project", "failed-load", "race"):
            destination = root / "outside"
            destination.mkdir()
            (destination / "marker.txt").write_text("EXTERNAL-CONTENT\n")
            for command in (
                ["init", "-q"],
                ["add", "marker.txt"],
                [
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-qm",
                    "external",
                ],
            ):
                subprocess.run(["git", *command], cwd=destination, env=env, check=True)
        move_externally(destination)
        if args.external_move != "live":
            if args.external_move == "failed-load":
                (root / "fail-get").touch()
            child = launch(profile, f"zed://agent/session/{session}")
            ui.window, ui.pid = ui.wait_for(ui.find_window)
            ui.wait_for(
                lambda: ["api", "session.get"]
                in [item[:2] for item in ui.trace() if isinstance(item, list)]
            )
            time.sleep(2)
            snap(ui.window, "external-open")
            assert saved() == [(thread, session, str(main))]
            if args.external_move == "failed-load":
                (root / "fail-get").unlink()
                assert ui.loads()[-1]["cwd"] == str(main)
            else:
                assert not ui.loads(), ui.loads()
        if args.external_move == "race":
            move_externally(other)
            ui.send("ctrl+alt+m")
            ui.wait_for(lambda: "OpenCode moved again" in log.read_text())
            assert saved() == [(thread, session, str(main))]
            assert not ui.loads()
            move_externally(destination)
        sidebar = args.external_move in ("worktree", "failed-load")
        if args.external_move == "project":
            ui.send((70, 680))
        elif sidebar:
            ui.send("ctrl+alt+j")
            assert ui.run("getwindowfocus") == ui.window
            ui.run("mousemove", "--window", ui.window, "75", "83", "click", "3")
            time.sleep(0.5)
            snap(ui.window, "external-sidebar-menu")
            ui.send((157, 123))
        else:
            ui.send("ctrl+alt+m")
        if args.external_move in ("failed-load", "live"):
            time.sleep(1)
            snap(ui.window, "external-picker")
            ui.send("Return")
        ui.wait_for(lambda: ui.loads() and ui.loads()[-1]["cwd"] == str(destination))
        if sidebar:
            ui.send("ctrl+alt+j")
        assert not any(
            item[:2] == ["api", "session.move"]
            for item in ui.trace()
            if isinstance(item, list)
        )
        assert all(load["sessionId"] == session for load in ui.loads())
    else:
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
    ui.wait_for(lambda: saved() == [(thread, session, str(destination))])
    time.sleep(3)
    ui.send((93, 602), "+SECOND-TURN", "Return")
    ui.wait_for(lambda: (destination / "created.txt").exists())
    time.sleep(1)
    assert not (main / "created.txt").exists()
    history = json.loads((root / "messages.jsonl").read_text().splitlines()[-1])
    for prompt in ("FIRST-TURN", "SECOND-TURN"):
        assert sum(prompt in str(msg) for msg in history if msg["role"] == "user") == 1
    assert (destination / "marker.txt").read_text().strip() in str(history)
    if args.external_move:
        previous = len(ui.loads())
        ui.send("ctrl+q")
        assert child.wait(timeout=20) == 0
        child = launch(profile, f"zed://agent/session/{session}")
        ui.window, ui.pid = ui.wait_for(ui.find_window)
        ui.wait_for(lambda: len(ui.loads()) > previous)
        assert ui.loads()[-1]["sessionId"] == session
        assert ui.loads()[-1]["cwd"] == str(destination)
    assert saved() == [(thread, session, str(destination))]
finally:
    if child.poll() is None and hasattr(ui, "window"):
        snap(ui.window, "direct-last")
        ui.send("ctrl+q")
    status = child.wait(timeout=15)
    subprocess.run(["opencode", "service", "stop"], env=env, cwd=main, check=True)
    llm.shutdown()
assert status == 0, status
print("PASS", thread, session)
