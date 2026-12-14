"""Install Bun and matching OpenCode SDK locally without running package scripts."""

import base64
import hashlib
import json
import pathlib
import subprocess
import tarfile
import urllib.request

folder = pathlib.Path(__file__).parent.resolve() / "sdk"
folder.mkdir(exist_ok=True)
with urllib.request.urlopen(
    "https://registry.npmjs.org/@oven%2fbun-linux-x64/1.4.5", timeout=30
) as resp:
    dist = json.load(resp)["dist"]
archive = folder / "bun.tgz"
urllib.request.urlretrieve(dist["tarball"], archive)
assert (
    "sha512-" + base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode()
    == dist["integrity"]
)
with tarfile.open(archive) as tar:
    tar.extract("package/bin/bun", folder, filter="data")
(folder / "package.json").write_text(
    json.dumps(
        {
            "private": True,
            "dependencies": {"@opencode/sdk": "2.2.1", "@opencode/client": "2.2.1"},
        }
    )
)
subprocess.run(
    [folder / "package/bin/bun", "install", "--ignore-scripts"], cwd=folder, check=True
)
