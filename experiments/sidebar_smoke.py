"""Right-click an inactive OpenCode session in the real Threads Sidebar."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time

import gui_regression as ui
from pathlib import Path
from uuid import UUID
from gui import base, run, snap

CUSTOM_PROMPT = "Дай название из двух слов.\nСохрани имя API."


def set_title_prompt(prompt):
    settings_path = ui.root / "XDG_DATA_HOME/zed/config/settings.json"
    settings = json.loads(settings_path.read_text())
    if prompt is None:
        del settings["agent"]["opencode_title_prompt"]
    else:
        settings["agent"]["opencode_title_prompt"] = prompt
    settings_path.write_text(json.dumps(settings))


def check_rows(destination):
    expected = {(thread, session, str(ui.root / destination)), unrelated}
    assert len(ui.rows()) == 2 and set(ui.rows()) == expected, ui.rows()
    print("verified", destination, ui.rows())


def right_click(y, offset=40, preview=None):
    assert run("getwindowpid", ui.window) == ui.pid
    assert run("getwindowfocus") == ui.window
    run("mousemove", "--window", ui.window, "75", str(y), "click", "3")
    time.sleep(0.5)
    snap(ui.window, "sidebar-menu-" + str(y))
    if preview:
        run("mousemove", "--window", ui.window, "157", str(y + offset))
        time.sleep(0.7)
        snap(ui.window, preview)
    else:
        ui.send((157, y + offset))


def clipboard():
    return subprocess.check_output(
        ["xclip", "-selection", "clipboard", "-out"], text=True, timeout=5
    )


def generated_title():
    with sqlite3.connect(
        ui.database_uri(ui.root / "XDG_DATA_HOME/zed"), uri=True
    ) as db:
        return db.execute(
            "SELECT title_override FROM sidebar_threads WHERE session_id=?", (session,)
        ).fetchone()[0]


def automatic():
    with sqlite3.connect(
        ui.database_uri(ui.root / "XDG_DATA_HOME/zed"), uri=True
    ) as db:
        row = db.execute(
            "SELECT value FROM kv_store WHERE key='opencode.auto_title_threads'"
        ).fetchone()
        return row is not None and str(UUID(thread)) in json.loads(row[0])


def right_click_title_button(enabled):
    assert run("getwindowpid", ui.window) == ui.pid
    assert run("getwindowfocus") == ui.window
    run("mousemove", "--window", ui.window, "552", "50", "click", "3")
    ui.wait_for(lambda: automatic() == enabled, seconds=5)
    run("mousemove", "--window", ui.window, "700", "200")
    time.sleep(0.5)
    snap(ui.window, "auto-title-button-on" if enabled else "auto-title-button-off")


def check_title_plugin():
    def title():
        with sqlite3.connect(ui.database_uri(ui.root / "XDG_DATA_HOME/zed"), uri=True) as db:
            return db.execute(
                "SELECT title, title_override FROM sidebar_threads WHERE session_id=?", (session,)
            ).fetchone()

    ui.wait_for(lambda: title() == ("MOCK-RESPONSE", None))
    ui.send((93, 602), "+/retitle", "Escape", "Return")
    ui.wait_for(lambda: title() == ("Plugin title", None))
    ui.send((93, 602), "+/auto-title on", "Escape", "Return")
    time.sleep(2)
    ui.send((93, 602), "+HIGH-USAGE", "Return")
    time.sleep(3)
    ui.send((93, 602), "+Next input", "Return")
    ui.wait_for(lambda: title() == ("Plugin update", None))
    calls = [
        json.loads(line) for line in (ui.root / "messages.jsonl").read_text().splitlines()
        if "<excerpt>" in line
    ]
    assert len(calls) == 2 and all(len(call) == 1 for call in calls)
    assert "FIRST-TURN" in calls[0][0]["content"]
    assert "Review worktrees — Validate edits" in calls[1][0]["content"]
    assert "PRIVATE-FILES" not in str(calls)
    assert not (ui.root / "title-requests.jsonl").exists()
    assert ui.rows() == [(thread, session, str(ui.root / "main"))]
    print("PASS OpenCode plugin titles in Zed")


def check_auto_title():
    ui.send("ctrl+alt+j")
    time.sleep(1)
    requests = ui.root / "title-requests.jsonl"
    messages = ui.root / "messages.jsonl"
    assert not automatic()
    right_click_title_button(True)
    right_click(116, 132, "auto-title-menu")
    ui.send("Escape")
    right_click_title_button(False)
    right_click(116, 132)
    ui.wait_for(automatic, seconds=5)
    right_click_title_button(False)
    right_click_title_button(True)
    assert not requests.exists()
    print("Header right-click and sidebar setting in sync")
    ui.send((390, 604), "+HIGH-USAGE", "Return")
    ui.wait_for(lambda: "HIGH-USAGE" in messages.read_text())
    time.sleep(2)
    ui.send((390, 604), "+Next input", "Return")
    ui.wait_for(lambda: generated_title() == "Worktree validation")
    time.sleep(1)
    snap(ui.window, "auto-title-result")
    assert automatic()
    assert ui.rows() == [(thread, session, str(ui.root / "main"))]
    sent = json.loads(requests.read_text())
    system, user = sent["messages"]
    assert system["role"] == "system" and user["role"] == "user"
    assert "2–4 words" in system["content"] and "32 characters" in system["content"]
    assert user["content"] == "Review worktrees — Validate edits", user
    assert "PRIVATE-FILES" not in str(sent) and session not in str(sent)
    assert not sent.get("tools")
    print("Automatic title verified")
    previous = len(messages.read_text().splitlines())
    ui.send((390, 604), "+/compact")
    time.sleep(1)
    ui.send("Escape", "Return")
    ui.wait_for(lambda: len(messages.read_text().splitlines()) > previous)
    time.sleep(2)
    assert len(requests.read_text().splitlines()) == 1
    print("Manual /compact skipped")
    previous = len(ui.loads())
    (base / "restart-demo").write_text(link)
    ui.send("ctrl+q")
    ui.window, ui.pid = ui.wait_for(lambda: ui.find_window(ui.pid))
    ui.wait_for(
        lambda: any(load["sessionId"] == session for load in ui.loads()[previous:])
    )
    time.sleep(2)
    snap(ui.window, "auto-title-restart")
    assert automatic() and generated_title() == "Worktree validation"
    assert len(requests.read_text().splitlines()) == 1
    print("Restart and replay verified")
    set_title_prompt(CUSTOM_PROMPT)
    ui.send((170, 604), "+HIGH-USAGE-AGAIN", "Return")
    ui.wait_for(lambda: "HIGH-USAGE-AGAIN" in messages.read_text())
    time.sleep(2)
    ui.send((170, 604), "+Check again", "Return")
    ui.wait_for(lambda: generated_title() == "History check")
    time.sleep(1)
    first, second = map(json.loads, requests.read_text().splitlines())
    assert first == sent
    assert second["messages"][0] == {"role": "system", "content": CUSTOM_PROMPT}
    assert second["messages"][1]["content"] == "Review worktrees — Check history"
    assert automatic()
    print("Second automatic title verified")
    ui.send((75, 50), "ctrl+a", "+Pinned", "Return")
    ui.wait_for(lambda: not automatic() and generated_title() == "Pinned", seconds=5)
    snap(ui.window, "auto-title-pinned")
    print("PASS automatic title and manual pin")


def check_title():
    ui.send("ctrl+alt+j")
    set_title_prompt(CUSTOM_PROMPT)
    time.sleep(1)
    requests = ui.root / "title-requests.jsonl"
    right_click(116, 109, "title-preview")
    ui.send("Escape")
    assert not requests.exists()
    right_click(116, 109)
    ui.wait_for(lambda: generated_title() == "First title")
    set_title_prompt(None)
    ui.send((390, 604), "+/compact")
    time.sleep(1)
    ui.send("Escape", "Return")
    ui.wait_for(lambda: "## Objective" in (ui.root / "messages.jsonl").read_text())
    time.sleep(2)
    right_click(116, 109, "title-summary")
    ui.send("Escape")
    run("mousemove", "--window", ui.window, "552", "50")
    time.sleep(1)
    snap(ui.window, "title-button")
    ui.send((552, 50))
    ui.wait_for(lambda: generated_title() == "Worktree title")
    assert not automatic()
    sent = [json.loads(line) for line in requests.read_text().splitlines()]
    assert len(sent) == 2
    for data, expected in zip(sent, ["FIRST-TURN", "Review worktrees"]):
        system, user = data["messages"]
        assert system["role"] == "system" and user["role"] == "user"
        if expected == "FIRST-TURN":
            assert system["content"] == CUSTOM_PROMPT
        else:
            assert (
                "2–4 words" in system["content"]
                and "32 characters" in system["content"]
            )
        assert user["content"] == expected, user
        assert not data.get("tools")
        assert "PRIVATE-FILES" not in str(data) and session not in str(data)
    time.sleep(0.5)
    snap(ui.window, "title-result")
    ui.send("ctrl+alt+j")
    print("Title generation verified")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--session-link", action="store_true")
parser.add_argument("--title", action="store_true")
parser.add_argument("--auto-title", action="store_true")
parser.add_argument("--single-worktree", action="store_true")
parser.add_argument("--title-plugin", type=Path)
args = parser.parse_args()
if args.title_plugin:
    os.environ["ZED_TEST_TITLE_PLUGIN"] = str(args.title_plugin.resolve(strict=True))
if args.single_worktree:
    os.environ["ZED_TEST_SINGLE_WORKTREE"] = "1"
(base / "demo-pid").unlink(missing_ok=True)
(base / "restart-demo").unlink(missing_ok=True)
child = subprocess.Popen([sys.executable, "-u", base / "demo.py"])
try:
    ui.window, ui.pid = ui.wait_for(ui.find_window)
    ui.root = Path((base / "demo-root").read_text())
    log = ui.root / "XDG_DATA_HOME/zed/logs/Zed.log"
    ui.wait_for(lambda: log.exists() and "opening git repository" in log.read_text())
    time.sleep(2)
    ui.send("ctrl+alt+o")
    time.sleep(3)
    ui.send((93, 602), "+FIRST-TURN", "Return")
    ui.wait_for(lambda: len(ui.rows()) == 1)
    time.sleep(2)
    ((thread, session, _),) = ui.rows()
    link = f"zed://agent/session/opencode/{session}"
    if args.single_worktree:
        ui.send("ctrl+alt+j", "ctrl+alt+m")
        time.sleep(0.5)
        snap(ui.window, "title-only-worktree")
        ui.send((552, 50))
        ui.wait_for(lambda: generated_title() == "First title")
        assert not any(
            m[:2] == ["api", "session.move"] for m in ui.trace() if isinstance(m, list)
        )
        assert ui.rows() == [(thread, session, str(ui.root / "main"))]
        print("PASS single worktree")
        sys.exit(0)
    if args.title_plugin:
        check_title_plugin()
        sys.exit(0)
    if args.auto_title:
        check_auto_title()
        sys.exit(0)
    if args.title:
        check_title()
    if args.session_link:
        (ui.root / "session-link").write_text(link)
    ui.send("ctrl+alt+j", "ctrl+alt+o")
    time.sleep(2)
    ui.send((390, 604), "+UNRELATED", "Return")
    ui.wait_for(lambda: len(ui.rows()) == 2)
    time.sleep(2)
    (unrelated,) = [row for row in ui.rows() if row[0] != thread]
    assert unrelated[1] != session
    check_rows("main")
    if args.session_link:
        right_click(140, 63)
        assert clipboard() == session
        right_click(140, 86)
        assert clipboard() == link
        print("Copied the inactive session ID and link", link)
    right_click(140)
    time.sleep(1)
    snap(ui.window, "sidebar-worktrees")
    ui.send("Return")
    ui.wait_for(lambda: (thread, session, str(ui.root / "other")) in ui.rows())
    time.sleep(3)
    check_rows("other")
    snap(ui.window, "sidebar-selected")
    (base / "restart-demo").write_text("main")
    ui.send("ctrl+q")
    ui.window, ui.pid = ui.wait_for(lambda: ui.find_window(ui.pid))
    time.sleep(3)
    ui.send("ctrl+alt+j")
    previous = len(ui.loads())
    if args.session_link:
        ui.send((82, 118))
        ui.wait_for(
            lambda: len(ui.loads()) > previous
            and ui.loads()[-1]["sessionId"] == unrelated[1]
        )
        time.sleep(2)
        snap(ui.window, "session-link-before")
        ui.send((576, 50))
        assert clipboard() == f"zed://agent/session/opencode/{unrelated[1]}"
        previous = len(ui.loads())
        ui.send((358, 149))
    else:
        right_click(172)
    ui.wait_for(lambda: len(ui.loads()) > previous)
    assert ui.loads()[-1]["sessionId"] == session
    time.sleep(2)
    snap(ui.window, "sidebar-back")
    if args.session_link:
        assert ui.loads()[-1]["cwd"] == str(ui.root / "other")
        check_rows("other")
        ui.send("ctrl+shift+p")
        time.sleep(1)
        ui.send("+agent copy session link")
        snap(ui.window, "session-link-command")
        ui.send("Return")
        ui.wait_for(lambda: clipboard() == link, seconds=5)
        ui.send((75, 85))
        time.sleep(2)
        snap(ui.window, "session-link-neighbor")
        ui.send("ctrl+shift+p")
        time.sleep(1)
        ui.send("ctrl+v")
        snap(ui.window, "session-link-palette")
        ui.send("Return")
        time.sleep(2)
        snap(ui.window, "session-link-after")
        check_rows("other")
        ui.send("ctrl+alt+m")
    ui.send("+main", "Return")
    ui.wait_for(lambda: (thread, session, str(ui.root / "main")) in ui.rows())
    time.sleep(3)
    check_rows("main")
    assert ui.loads()[-1]["sessionId"] == session
    assert ui.loads()[-1]["cwd"] == str(ui.root / "main")
    if args.session_link:
        previous = len(ui.loads())
        (base / "restart-demo").write_text(link)
        ui.send("ctrl+q")
        ui.window, ui.pid = ui.wait_for(lambda: ui.find_window(ui.pid))
        ui.wait_for(
            lambda: any(
                load["sessionId"] == session and load["cwd"] == str(ui.root / "main")
                for load in ui.loads()[previous:]
            )
        )
        time.sleep(2)
        check_rows("main")
        snap(ui.window, "session-link-startup")
    if args.title:
        assert generated_title() == "Worktree title"
    print("PASS")
finally:
    if child.poll() is None and hasattr(ui, "window"):
        snap(ui.window, "sidebar-last")
        ui.send("ctrl+q")
    child.wait(timeout=20)
