// GET /api/ops with the agent and prompt of every model call on each row, as core/ops.py sends them
// (`calls_by_prompt`). The rows are those of trace.ts; the hashes are examples.
// No relative-path aliases: Playwright imports this.
import { opsBody } from "./trace";

type Calls = { agent: string | null; prompt: string | null; hash: string | null; calls: number; cost_usd: number };

const STAMPS: Record<string, Calls[]> = {
  investigate: [
    { agent: "investigation", prompt: "planner", hash: "9f2c41d07a3b", calls: 1, cost_usd: 0.00208 },
    { agent: "investigation", prompt: "writer", hash: "51be0c77d2e9", calls: 1, cost_usd: 0.003 },
    { agent: "sales_chat", prompt: "document_answer", hash: "cb0ec8681c4e", calls: 1, cost_usd: 0.001 },
  ],
  documents: [{ agent: "sales_chat", prompt: "document_answer", hash: "cb0ec8681c4e", calls: 1, cost_usd: 0.0001 }],
  sql: [{ agent: null, prompt: null, hash: null, calls: 2, cost_usd: 0.00025864 }], // from before the stamps
};

const stamped = <Row extends { route: string }>(rows: Row[]) => rows.map((row) => ({ ...row, calls_by_prompt: STAMPS[row.route] ?? [] }));

export const opsWithAgents = { ...opsBody, slowest: stamped(opsBody.slowest), recent: stamped(opsBody.recent) };
