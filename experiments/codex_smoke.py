"""Move one real Codex thread, generate a title, then reopen its link after restart."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import gui_regression as ui
from gui import base, snap, run


def check_tool(folder, text, block_move=False):
    observed = ui.root / folder / "observed.txt"
    observed.unlink(missing_ok=True)
    others = [ui.root / name / "observed.txt" for name in ("main", "other", "third") if name != folder]

    def other_writes():
        return {path: path.stat().st_mtime_ns for path in others if path.exists()}

    before = other_writes()
    if block_move:
        (ui.root / "hold").touch()
    ui.send((93, 602), "+" + text, "Return")
    if block_move:
        try:
            ui.wait_for(lambda: (ui.root / "responses.jsonl").exists())
            ui.send("ctrl+alt+m")
            log = ui.root / "XDG_DATA_HOME/zed/logs/Zed.log"
            ui.wait_for(lambda: "Finish the current request" in log.read_text())
        finally:
            (ui.root / "hold").unlink()
    ui.wait_for(lambda: observed.exists() and observed.read_text() == folder.upper() + "-CONTENT\n")
    time.sleep(2)
    assert other_writes() == before


def check_session_link():
    ui.send("ctrl+alt+j", "ctrl+alt+o")
    time.sleep(3)
    ui.send((390, 604), "+UNRELATED", "Return")
    ui.wait_for(lambda: len(ui.rows()) == 2)
    time.sleep(2)
    rows = set(ui.rows())
    assert (ui.tid, ui.sid, str(ui.root / "main")) in rows

    def last_prompt():
        return next(m["params"]["sessionId"] for m in reversed(ui.trace())
                    if isinstance(m, dict) and m["method"] == "session/prompt")

    assert last_prompt() != ui.sid
    for offset, expected in [(63, ui.sid), (86, f"zed://agent/session/codex/{ui.sid}")]:
        assert run("getwindowfocus") == ui.window
        run("mousemove", "--window", ui.window, "75", "140", "click", "3")
        time.sleep(.5)
        snap(ui.window, "codex-session-menu")
        ui.send((157, 140 + offset))
        copied = subprocess.check_output(
            ["xclip", "-selection", "clipboard", "-out"], text=True, timeout=5
        )
        assert copied == expected, copied
    ui.send("ctrl+shift+p")
    time.sleep(1)
    ui.send("ctrl+v", "Return")
    time.sleep(2)
    ui.send((390, 604), "+VIA-LINK", "Return")
    ui.wait_for(lambda: last_prompt() == ui.sid)
    assert set(ui.rows()) == rows
    print("PASS Codex sidebar ID, link and switch")


def main():
    for name in ("demo-pid", "restart-demo"):
        (base / name).unlink(missing_ok=True)
    os.environ["ZED_TEST_CODEX"] = "1"
    child = subprocess.Popen([sys.executable, "-u", base / "demo.py"])
    ui.window = None
    try:
        ui.window, ui.pid = ui.wait_for(ui.find_window)
        ui.root = Path((base / "demo-root").read_text())
        log = ui.root / "XDG_DATA_HOME/zed/logs/Zed.log"
        ui.wait_for(lambda: log.exists() and "opening git repository" in log.read_text())
        time.sleep(2)
        ui.send("ctrl+alt+o")
        time.sleep(4)
        check_tool("main", "FIRST-TURN", block_move="--faults" in sys.argv)
        ((ui.tid, ui.sid, _),) = ui.rows()
        ui.verify("main")
        ui.send((399, 50))
        ui.wait_for(lambda: any(isinstance(m, dict) and m["method"] == "session/set_title"
                                and m["params"]["title"] == "First title" for m in ui.trace()))
        request = json.loads((ui.root / "title-requests.jsonl").read_text())
        assert request["messages"][1]["content"] == "FIRST-TURN"
        if "--auto-title" in sys.argv:
            assert run("getwindowfocus") == ui.window
            run("mousemove", "--window", ui.window, "399", "50", "click", "3")
            time.sleep(.8)
            ui.send((93, 602), "+Check history", "Return")
            time.sleep(4)
            ui.send((93, 602), "+Next task", "Return")
            ui.wait_for(lambda: any(isinstance(m, dict) and m["method"] == "session/set_title"
                                    and m["params"]["title"] == "History check" for m in ui.trace()))
            sent = (ui.root / "title-requests.jsonl").read_text().splitlines()
            assert len(sent) == 2 and json.loads(sent[1])["messages"][1]["content"] == "Check history"
            print("PASS Codex automatic title")
            return
        faults = {"other": "fail-load", "third": "crash"} if "--faults" in sys.argv else {}
        if faults:
            ui.send("ctrl+alt+m")
            time.sleep(.7)
            (ui.root / "other").rename(ui.root / "temporarily-missing")
            try:
                ui.send("Return")
                ui.wait_for(lambda: "selected worktree no longer exists" in log.read_text())
            finally:
                (ui.root / "temporarily-missing").rename(ui.root / "other")
            ui.verify("main")
            assert not any(isinstance(m, dict) and m["method"] == "session/close" for m in ui.trace())
        for folder in ("other", "third", "main"):
            ui.move(folder, fault=faults.get(folder))
            check_tool(folder, "TURN-" + folder)
            ui.verify(folder)
        previous = len(ui.loads())
        (base / "restart-demo").write_text(f"zed://agent/session/codex/{ui.sid}")
        ui.send("ctrl+q")
        ui.window, ui.pid = ui.wait_for(lambda: ui.find_window(ui.pid))
        ui.loaded(previous, "main")
        check_tool("main", "AFTER-RESTART")
        history = json.loads((ui.root / "responses.jsonl").read_text().splitlines()[-1])
        for prompt in ("FIRST-TURN", "TURN-other", "TURN-third", "TURN-main", "AFTER-RESTART"):
            assert sum(prompt in str(msg) for msg in history if msg.get("role") == "user") == 1
        assert sum(msg["type"] == "function_call_output" for msg in history) == 5
        check_session_link()
        print("PASS Codex", ui.root)
    finally:
        if ui.window and child.poll() is None:
            snap(ui.window, "codex-last")
            ui.send("ctrl+q")
        child.wait(timeout=20)


if __name__ == "__main__":
    main()
