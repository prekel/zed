#!/usr/bin/env python3
"""Exercise the actual Zed GUI on an isolated X11 desktop. Requires no LLM credentials."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from gui import base, run, snap


def wait_for(predicate, seconds=25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise TimeoutError(predicate)


def find_window(previous=None):
    pid_file = base / "demo-pid"
    if not pid_file.exists():
        return
    pid = pid_file.read_text().strip()
    if not pid or pid == previous:
        return
    try:
        window = run("search", "--onlyvisible", "--pid", pid).splitlines()[0]
    except (subprocess.CalledProcessError, IndexError):
        return
    run("windowsize", window, "1280", "740")
    run("windowfocus", window)
    time.sleep(1)
    return window, pid


def send(*tokens):
    for token in tokens:
        assert run("getwindowpid", window) == pid
        assert run("getwindowfocus") == window, "Lost focus, stopping keyboard input"
        if isinstance(token, tuple):
            run("mousemove", "--window", window, *map(str, token), "click", "1")
        elif token.startswith("+"):
            run("type", "--clearmodifiers", token[1:])
        else:
            run("key", token)
        time.sleep(0.35)


def trace():
    path = root / "trace.jsonl"
    return (
        [json.loads(line) for line in path.read_text().splitlines()]
        if path.exists()
        else []
    )


def loads():
    return [
        m["params"]
        for m in trace()
        if isinstance(m, dict) and m["method"] in ("session/load", "session/resume")
    ]


def database_uri(profile):
    channel = os.environ.get("ZED_TEST_CHANNEL", "dev")
    return f"file:{profile}/db/0-{channel}/db.sqlite?mode=ro"


def rows():
    with sqlite3.connect(database_uri(root / "XDG_DATA_HOME/zed"), uri=True) as db:
        return db.execute(
            "SELECT hex(thread_id),session_id,folder_paths FROM sidebar_threads WHERE session_id IS NOT NULL"
        ).fetchall()


def verify(destination):
    assert rows() == [(tid, sid, str(root / destination))], rows()
    assert all(m["params"]["sessionId"] == sid for m in trace() if isinstance(m, dict))
    print("verified", destination, tid, sid)


def loaded(previous, destination):
    wait_for(lambda: len(loads()) > previous)
    assert loads()[-1]["cwd"] == str(root / destination)
    time.sleep(1.6)
    verify(destination)


def move(destination, fault=None):
    previous = len(loads())
    if fault:
        (root / fault).touch()
    send("ctrl+alt+m")
    time.sleep(0.7)
    if destination == "third":
        send("+third")
        snap(window, "filtered-worktrees")
    send("Return")
    loaded(previous, destination)
    if fault:
        if fault == "crash" and os.environ.get("ZED_TEST_CODEX"):
            log = root / "XDG_DATA_HOME/zed/logs/Zed.log"
            wait_for(lambda: "ACP v2 agent exited" in log.read_text())
            time.sleep(0.7)
        snap(window, "regression-" + fault)
        (root / fault).unlink()
        send((464, 669 if fault == "fail-load" else 612))
        loaded(previous + 1, destination)
    snap(window, "regression-" + destination)


if __name__ == "__main__":
    for name in ("demo-pid", "restart-demo"):
        (base / name).unlink(missing_ok=True)
    child = subprocess.Popen([sys.executable, "-u", base / "demo.py"])
    window = None
    try:
        window, pid = wait_for(find_window)
        root = Path((base / "demo-root").read_text())
        log = root / "XDG_DATA_HOME/zed/logs/Zed.log"
        wait_for(lambda: log.exists() and "opening git repository" in log.read_text())
        time.sleep(2)
        send("ctrl+alt+o")
        wait_for(lambda: 'connection; name="zed"' in log.read_text())
        time.sleep(2)
        (root / "hold").touch()
        send((93, 602), "+FIRST-TURN", "Return")
        wait_for(lambda: (root / "messages.jsonl").exists())
        send("ctrl+alt+m")
        snap(window, "regression-active")
        assert "Finish the current request" in log.read_text()
        (root / "hold").unlink()
        time.sleep(1.5)
        ((tid, sid, _),) = rows()
        verify("main")
        send("ctrl+alt+m")
        time.sleep(0.7)
        snap(window, "worktree-picker")
        send("+no-such-worktree", "Return", "Escape")
        verify("main")
        send("ctrl+alt+m")
        time.sleep(0.7)
        (root / "other").rename(root / "temporarily-missing")
        try:
            send("Return")
            wait_for(lambda: "selected worktree no longer exists" in log.read_text())
        finally:
            (root / "temporarily-missing").rename(root / "other")
        assert not any(
            m[:2] == ["api", "session.move"] for m in trace() if isinstance(m, list)
        )
        previous = len(loads())
        (root / "reject").touch()
        send("ctrl+alt+m")
        time.sleep(0.7)
        send("Return")
        wait_for(lambda: "Injected move failure" in log.read_text())
        loaded(previous, "main")
        (root / "reject").unlink()
        move("other")
        send((93, 602), "+SECOND-TURN", "Return")
        wait_for(lambda: (root / "other/created.txt").exists())
        time.sleep(1.5)
        assert (root / "other/created.txt").read_text() == "WRITTEN-IN-OTHER\n"
        assert not any(
            (root / name / "created.txt").exists() for name in ("main", "third")
        )
        messages = root / "messages.jsonl"
        assert (
            "OTHER-CONTENT" in messages.read_text()
            and "MAIN-CONTENT" not in messages.read_text()
        )
        move("third")
        previous = len(loads())
        (base / "restart-demo").write_text("third")
        send("ctrl+q")
        window, pid = wait_for(lambda: find_window(pid))
        loaded(previous, "third")
        snap(window, "regression-restart")
        send((93, 602), "+EDIT-TURN", "Return")
        wait_for(lambda: (root / "third/marker.txt").read_text() == "EDITED-IN-THIRD\n")
        time.sleep(1.5)
        assert "THIRD-CONTENT" in messages.read_text()
        assert (root / "other/marker.txt").read_text() == "OTHER-CONTENT\n"
        assert (root / "main/marker.txt").read_text() == "MAIN-CONTENT\n"
        move("main", fault="fail-load")
        move("other", fault="crash")
        (root / "lost-ack").touch()
        move("main")
        (root / "lost-ack").unlink()
        assert "confirmed the move despite a command error" in log.read_text()
        send((93, 602), "+AFTER-RESTART", "Return")
        wait_for(lambda: "AFTER-RESTART" in messages.read_text())
        time.sleep(1)
        histories = [json.loads(line) for line in messages.read_text().splitlines()]
        history = next(
            msgs
            for msgs in reversed(histories)
            if "AFTER-RESTART" in str(msgs) and "FIRST-TURN" in str(msgs)
        )
        for prompt in ("FIRST-TURN", "SECOND-TURN", "EDIT-TURN", "AFTER-RESTART"):
            assert (
                sum(prompt in str(msg) for msg in history if msg["role"] == "user") == 1
            )
        assert sum(msg["role"] == "tool" for msg in history) == 4, history
        verify("main")
        snap(window, "regression-final")
        print("PASS", root)
    finally:
        if window and child.poll() is None:
            try:
                snap(window, "regression-last")
                send("ctrl+q")
            except (subprocess.CalledProcessError, AssertionError):
                print("GUI detached, check the isolated test window")
        child.wait(timeout=20)
