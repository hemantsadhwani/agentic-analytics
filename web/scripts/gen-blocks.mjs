// blocks.schema.json (from agentic_reporting/agents/sales_chat/blocks.py) -> src/blocks/types.ts. Never edit the output.
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { compile } from "json-schema-to-typescript";

const web = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

// Pydantic writes the JSON Schema in validation mode, where a field with a default (every
// block's `type`) is optional. On the wire the discriminator is always present (the service
// dumps it), and the page narrows on it, so every member named in a `discriminator.mapping`
// gets its `propertyName` added to `required`. Nothing else is changed.
export function requireDiscriminators(schema) {
  const defs = schema.$defs ?? {};
  const walk = (node) => {
    if (!node || typeof node !== "object") return;
    if (node.discriminator?.mapping && node.discriminator.propertyName) {
      const prop = node.discriminator.propertyName;
      for (const ref of Object.values(node.discriminator.mapping)) {
        const def = defs[String(ref).replace("#/$defs/", "")];
        if (def && !(def.required ?? []).includes(prop)) def.required = [...(def.required ?? []), prop];
      }
    }
    for (const v of Object.values(node)) walk(v);
  };
  walk(schema);
  return schema;
}

export async function genBlocks(schemaPath = path.join(web, "blocks.schema.json")) {
  const schema = requireDiscriminators(JSON.parse(readFileSync(schemaPath, "utf-8")));
  const ts = await compile(schema, "AnswerState", {
    bannerComment:
      "/* GENERATED from blocks.schema.json (python -m agentic_reporting.agents.sales_chat.blocks --schema) by\n" +
      " * scripts/gen-blocks.mjs. Do not edit: change agentic_reporting/agents/sales_chat/blocks.py, then `npm run gen`. */",
    additionalProperties: false,
    unreachableDefinitions: true,
    strictIndexSignatures: true,
    format: true,
    style: { singleQuote: false, semi: true, printWidth: 100 },
  });
  return ts.replace(/\r\n/g, "\n");
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const out = path.join(web, "src", "blocks", "types.ts");
  writeFileSync(out, await genBlocks());
  console.log("wrote src/blocks/types.ts");
}
