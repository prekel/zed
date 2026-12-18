"""Check timestamps in a real ACP conversation across a move and restart."""
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from uuid import UUID

import gui_regression as ui
from gui import base, snap, run


def saved_times():
    with sqlite3.connect(ui.database_uri(ui.root / "XDG_DATA_HOME/zed"), uri=True) as db:
        row = db.execute(
            "SELECT value FROM scoped_kv_store WHERE namespace = ? AND key = ?",
            ("agent_message_times", str(UUID(ui.tid))),
        ).fetchone()
        return json.loads(row[0]) if row else {}


def main():
    codex = "--codex" in sys.argv
    name = "codex" if codex else "opencode"
    if codex:
        os.environ["ZED_TEST_CODEX"] = "1"
    for filename in ("demo-pid", "restart-demo"):
        (base / filename).unlink(missing_ok=True)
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
        hold = ui.root / "hold"
        hold.touch()
        before = time.time()
        ui.send((93, 602), "+FIRST-TURN", "Return")
        ui.wait_for(lambda: (ui.root / ("responses.jsonl" if codex else "messages.jsonl")).exists())
        ((ui.tid, ui.sid, _),) = ui.rows()
        time.sleep(2)
        snap(ui.window, name + "-times-running")
        (pending,) = saved_times().values()
        assert pending["answer"] is None
        released = time.time()
        hold.unlink()
        ui.wait_for(lambda: any(t["answer"] for t in saved_times().values()))
        times = saved_times()
        print(name, times)
        (turn,) = times.values()
        assert pending["sent"] == turn["sent"]
        assert "FIRST-TURN" not in str(times)
        assert before <= datetime.fromisoformat(turn["sent"]).timestamp() < released
        finish, duration = turn["answer"]
        assert released <= datetime.fromisoformat(finish).timestamp() <= time.time()
        assert duration["secs"] >= 2
        time.sleep(1)
        snap(ui.window, name + "-times")
        run("mousemove", "--window", ui.window, "479", "120")
        time.sleep(1)
        snap(ui.window, name + "-times-tooltip")
        run("mousemove", "--window", ui.window, "760", "250")
        ui.move("other")
        assert saved_times() == times
        snap(ui.window, name + "-times-moved")
        previous = len(ui.loads())
        (base / "restart-demo").write_text(f"zed://agent/session/{name}/{ui.sid}")
        ui.send("ctrl+q")
        ui.window, ui.pid = ui.wait_for(lambda: ui.find_window(ui.pid))
        ui.loaded(previous, "other")
        assert saved_times() == times
        snap(ui.window, name + "-times-restart")
        ui.send((93, 602), "+FIRST-TURN", "Return")
        ui.wait_for(lambda: len(saved_times()) == 2 and all(t["answer"] for t in saved_times().values()))
        assert times.items() <= saved_times().items()
        time.sleep(1)
        snap(ui.window, name + "-times-repeat")
        completed = saved_times()
        hold.touch()
        try:
            ui.send((93, 602), "+CANCEL-ME", "Return")
            ui.wait_for(lambda: len(saved_times()) == 3)
            ui.send((499, 690))
            time.sleep(1)
        finally:
            hold.unlink(missing_ok=True)
        time.sleep(2)
        snap(ui.window, name + "-times-cancelled")
        current = saved_times()
        assert completed.items() <= current.items()
        (cancelled,) = [t for key, t in current.items() if key not in completed]
        assert cancelled["answer"] is None, cancelled
        print("PASS", name, "timestamps, move, restart, repeated question, cancellation")
    finally:
        if ui.window and child.poll() is None:
            ui.send("ctrl+q")
        child.wait(timeout=20)


if __name__ == "__main__":
    main()
