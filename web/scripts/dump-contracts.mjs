// Dump the two contracts from the Python service into web/:
//   openapi.json        the REST contract (FastAPI's app.openapi())
//   blocks.schema.json  the typed-block contract (python -m agentic_reporting.agents.sales_chat.blocks --schema)
// Python: $PYTHON, else the repo's ../.venv-ar, else `python` on PATH.
import { execFileSync } from "node:child_process";
import { existsSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const web = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const repo = path.dirname(web);
const venv = path.join(repo, "..", ".venv-ar", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const python = process.env.PYTHON || (existsSync(venv) ? venv : "python");
const env = { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8", ANTHROPIC_API_KEY: "", LOGFIRE_TOKEN: "", AR_TRACING: "off",
  LONG_INVESTIGATIONS: "1" }; // the contract holds every route, also of a feature that is off by default (ADR-0049)

const OPENAPI = [
  "import json, sys",
  "from agentic_reporting.api.service import create_app",
  "app = create_app(get_app=lambda: None, get_web=lambda: None, verifier=None)",
  "sys.stdout.write(json.dumps(app.openapi(), indent=2, sort_keys=True))",
].join("\n");

function run(args) {
  return execFileSync(python, args, { cwd: repo, env, encoding: "utf-8", maxBuffer: 32 * 1024 * 1024 });
}

export function dump(outDir = web) {
  const api = JSON.parse(run(["-c", OPENAPI]));
  const blocks = JSON.parse(run(["-m", "agentic_reporting.agents.sales_chat.blocks", "--schema"]));
  writeFileSync(path.join(outDir, "openapi.json"), JSON.stringify(api, null, 2) + "\n");
  writeFileSync(path.join(outDir, "blocks.schema.json"), JSON.stringify(blocks, null, 2) + "\n");
  return { python };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const { python: used } = dump(process.argv[2] ? path.resolve(process.argv[2]) : web);
  console.log(`dumped openapi.json and blocks.schema.json with ${used}`);
}
