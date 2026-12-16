#!/usr/bin/env bash
# Run GUI automation without sending input to the user's WSLg desktop.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
prefix="$here/sysroot/usr"
if [[ ! -x "$prefix/bin/Xvfb" ]]; then
  exec xvfb-run -a -s "-screen 0 1440x900x24" "$@"
fi
export LD_LIBRARY_PATH="$prefix/lib/x86_64-linux-gnu"
export PATH="$prefix/bin:$PATH"
tmp=$(mktemp -d)
mkdir "$tmp/socket"
chmod 1777 "$tmp/socket"
export XAUTHORITY="$tmp/auth"
export WAYLAND_DISPLAY=""
export DISPLAY=":$((200 + RANDOM % 15000))"
touch "$XAUTHORITY"
xauth add "$DISPLAY" . "$(mcookie)"
PROOT_NO_SECCOMP=1 setsid proot -b "$prefix/bin/xkbcomp:/usr/bin/xkbcomp!" -b "$tmp/socket:/tmp/.X11-unix!" Xvfb "$DISPLAY" -noreset -nolisten tcp -auth "$XAUTHORITY" -screen 0 1440x900x24 > "$here/xvfb.log" 2>&1 &
server=$!
cleanup() {
  kill -TERM -- "-$server" 2>/dev/null || true
  wait "$server" || true
  rm -f "$XAUTHORITY" "$tmp/socket/X${DISPLAY#:}"
  rmdir "$tmp/socket" "$tmp"
}
trap cleanup EXIT
for i in {1..50}; do
  if xwininfo -root >/dev/null 2>&1; then
    "$@"
    exit
  fi
  sleep 0.1
done
cat "$here/xvfb.log" >&2
exit 1
