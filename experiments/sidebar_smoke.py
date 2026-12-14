"""Right-click an inactive OpenCode session in the real Threads Sidebar."""

import subprocess
import sys
import time

import gui_regression as ui
from pathlib import Path
from gui import base, run, snap


def check_rows(destination):
    expected = {(thread, session, str(ui.root / destination)), unrelated}
    assert len(ui.rows()) == 2 and set(ui.rows()) == expected, ui.rows()
    print("verified", destination, ui.rows())


def right_click(y):
    assert run("getwindowpid", ui.window) == ui.pid
    assert run("getwindowfocus") == ui.window
    run("mousemove", "--window", ui.window, "75", str(y), "click", "3")
    time.sleep(0.5)
    snap(ui.window, "sidebar-menu-" + str(y))
    ui.send((157, y + 40))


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
    ui.send("ctrl+alt+j", "ctrl+alt+o")
    time.sleep(2)
    ui.send((390, 604), "+UNRELATED", "Return")
    ui.wait_for(lambda: len(ui.rows()) == 2)
    time.sleep(2)
    (unrelated,) = [row for row in ui.rows() if row[0] != thread]
    assert unrelated[1] != session
    check_rows("main")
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
    right_click(172)
    ui.wait_for(lambda: len(ui.loads()) > previous)
    assert ui.loads()[-1]["sessionId"] == session
    time.sleep(2)
    snap(ui.window, "sidebar-back")
    ui.send("+main", "Return")
    ui.wait_for(lambda: (thread, session, str(ui.root / "main")) in ui.rows())
    time.sleep(3)
    check_rows("main")
    assert ui.loads()[-1]["sessionId"] == session
    assert ui.loads()[-1]["cwd"] == str(ui.root / "main")
    print("PASS")
finally:
    if child.poll() is None and hasattr(ui, "window"):
        snap(ui.window, "sidebar-last")
        ui.send("ctrl+q")
    child.wait(timeout=20)
