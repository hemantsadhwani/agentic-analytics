// Fails when a committed generated file differs from a fresh generation.
//   1. src/api/schema.d.ts and src/blocks/types.ts from the committed openapi.json and
//      blocks.schema.json (always; needs only Node).
//   2. openapi.json and blocks.schema.json from the Python service (when Python with the
//      package is found: $PYTHON or ../.venv-ar; skipped with a note otherwise, or failed
//      with --strict).
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { genBlocks } from "./gen-blocks.mjs";
import { dump } from "./dump-contracts.mjs";

const web = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const strict = process.argv.includes("--strict");
const read = (p) => readFileSync(p, "utf-8").replace(/\r\n/g, "\n");
const tmp = mkdtempSync(path.join(os.tmpdir(), "web-gen-"));
const stale = [];

try {
  const apiOut = path.join(tmp, "schema.d.ts");
  execFileSync(process.execPath,
    [path.join(web, "node_modules", "openapi-typescript", "bin", "cli.js"), path.join(web, "openapi.json"), "-o", apiOut],
    { stdio: "ignore" });
  if (read(apiOut) !== read(path.join(web, "src/api/schema.d.ts"))) stale.push("src/api/schema.d.ts");
  if ((await genBlocks()) !== read(path.join(web, "src/blocks/types.ts"))) stale.push("src/blocks/types.ts");

  try {
    dump(tmp);
    for (const f of ["openapi.json", "blocks.schema.json"]) {
      if (read(path.join(tmp, f)) !== read(path.join(web, f))) stale.push(f);
    }
  } catch (e) {
    const msg = `could not dump from the Python service (${String(e.message).split("\n")[0]})`;
    if (strict) { console.error(msg); process.exit(1); }
    console.warn(`note: ${msg}; checked the TypeScript files only`);
  }
} finally {
  rmSync(tmp, { recursive: true, force: true });
}

if (stale.length) {
  console.error(`generated files are stale: ${stale.join(", ")}\nrun: npm run gen`);
  process.exit(1);
}
console.log("generated files match a fresh generation");
