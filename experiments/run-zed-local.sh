#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root="$here/sysroot"
export LD_LIBRARY_PATH="$root/usr/lib/x86_64-linux-gnu:$root/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export WAYLAND_DISPLAY=''
export ZED_ALLOW_EMULATED_GPU=1
export ZED_RELEASE_CHANNEL=dev
profile="${ZED_MOVE_DATA_DIR:-$here/zed-move-profile}"
mkdir -p "$profile/config"
if [[ ! -e "$profile/config/settings.json" ]]; then
    python3 - "$profile/config/settings.json" "$(command -v opencode)" <<'PY'
import json, sys
if not sys.argv[2]:
    sys.exit("Install opencode or add it to PATH")
server = {"type": "custom", "command": sys.argv[2], "args": ["acp"]}
with open(sys.argv[1], "x") as settings:
    json.dump({"agent_servers": {"OpenCode": server}}, settings, indent=2)
PY
fi
exec "$here/../target/debug/zed" --user-data-dir "$profile" "$@"
