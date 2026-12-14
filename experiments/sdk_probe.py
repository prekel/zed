from fixture import env, llm
from pathlib import Path
import subprocess

folder = Path(__file__).parent.resolve() / "sdk"
script = """
import assert from "node:assert/strict";
const localFetch = globalThis.fetch;
globalThis.fetch = (input, ...args) => {
  const url = new URL(input.url ?? input);
  if (url.hostname !== "127.0.0.1") throw Error("Blocked external fetch: "+url.hostname);
  return localFetch(input,...args);
};
const { OpenCode } = await import("@opencode/sdk");
const directory = process.env.OPENCODE_CONFIG_DIR;
const content = await Bun.file(directory+"/opencode.json").text();
await using host = await OpenCode.create({ config:{directory, project:false, content},models:{fetch:false}, database: { path: process.env.OPENCODE_DB } });
const target = process.env.HOME + "/other";
const session = await host.sessions.create({location:{directory:process.env.HOME+"/main"}});
const sessionID = session.id;
console.log("created",sessionID,session.location.directory);
await host.sessions.prompt({sessionID,text:"SDK-FIRST-TURN"});
await host.experimental.session.wait({sessionID});
await host.sessions.move({sessionID,directory:target});
await host.experimental.session.wait({sessionID});
const moved = await host.sessions.get({sessionID});
console.log("moved",moved.id,moved.location.directory);
assert.equal(moved.id,sessionID);
assert.equal(moved.location.directory,target);
const history = await host.sessions.context({sessionID});
console.log(JSON.stringify(history).slice(-1800));
assert(JSON.stringify(history).includes("SDK-FIRST-TURN"));
assert(JSON.stringify(history).includes("MOCK-RESPONSE"));
console.log("PASS");
"""
env.update(
    HTTP_PROXY="http://127.0.0.1:1",
    HTTPS_PROXY="http://127.0.0.1:1",
    NO_PROXY="127.0.0.1,localhost",
)
try:
    subprocess.run(
        [folder / "package/bin/bun", "-e", script],
        env=env,
        cwd=folder,
        timeout=60,
        check=True,
    )
finally:
    llm.shutdown()
