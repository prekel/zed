import os
import sys
import subprocess as sp
import struct
import time
from pathlib import Path

base = Path(__file__).resolve().parent
prefix = base / "sysroot/usr"
if not (prefix / "bin/xdotool").exists():
    prefix = Path("/usr")
os.environ["LD_LIBRARY_PATH"] = str(prefix / "lib/x86_64-linux-gnu")
sys.path.insert(0, str(prefix / "lib/python3/dist-packages"))


def run(*args):
    return sp.check_output([prefix / "bin/xdotool", *args]).decode().strip()


def snap(w, name):
    from PIL import Image

    b = sp.check_output([prefix / "bin/xwd", "-id", w, "-silent"])
    h = struct.unpack(">25I", b[:100])
    im = Image.frombytes(
        "RGB", (h[4], h[5]), b[h[0] + h[19] * 12 :], "raw", "BGRX", h[12], 1
    )
    im.save(base / (name + ".png"))
    im.thumbnail((910, 620))
    im.save(base / "check.png")


if __name__ == "__main__":
    w = sys.argv[1]
    if w == "list":
        print(sp.check_output([prefix / "bin/xwininfo", "-root", "-tree"]).decode())
        quit()
    if len(sys.argv) > 3:
        run("windowfocus", w)
    for token in sys.argv[3:]:
        if token.startswith("@"):
            run("mousemove", "--window", w, *token[1:].split(","), "click", "1")
        elif token.startswith("+"):
            run("type", "--clearmodifiers", token[1:])
        elif token.startswith("~"):
            time.sleep(float(token[1:]))
        else:
            run("key", token)
        time.sleep(0.2)
    time.sleep(0.6)
    snap(w, sys.argv[2])
