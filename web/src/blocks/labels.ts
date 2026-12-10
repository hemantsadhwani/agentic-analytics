// Words the page shows for codes the service sends. Carried over from infra/site/app.js.

export const STATUS: Record<string, string> = {
  answered: "Answered",
  clarify: "Asks back",
  refused: "Refused",
  not_understood: "Not found",
  unavailable: "Unavailable",
  limited: "Limit reached",
  error: "Error",
};

export const ROUTE: Record<string, string> = {
  sql: "from the warehouse (one read-only SQL query)",
  documents: "from product documents",
  forecast: "from the forecast store (one forecast tool, over MCP)",
  graph: "from the knowledge graph (one read-only Cypher query, Amazon Neptune)",
};

/** Stage names from agentic_reporting/progress.py, as the step list shows them. */
export const STEP: Record<string, string> = {
  understand: "Understanding the question",
  rewrite: "Reading the follow-up as one full question",
  resolve_dates: "Turning time words into exact dates",
  write_sql: "Writing one read-only SQL query",
  run_sql: "Running the query",
  run_sql_earlier: "Running the earlier period",
  retrieve: "Searching the product documents",
  list_tools: "Listing the forecast tools",
  pick_tool: "Picking a forecast tool",
  check_pick: "Checking the tool and its arguments",
  call_tool: "Reading the forecast",
  write_cypher: "Writing one read-only graph query",
  run_cypher: "Running the graph query",
  write_answer: "Writing the answer",
  check: "Checking every number",
};

export const stepLabel = (name: string) => STEP[name] ?? name.replace(/_/g, " ");

export const SOURCE: Record<string, string> = {
  "governed metric": "Governed metric",
  "governed dimension": "Governed dimension",
  ontology: "Ontology",
  "knowledge graph": "Knowledge graph", // answers cached before 10 Dec 2026
  "time rule": "Time rule",
};

export type Tone = "good" | "bad" | "warn" | "info" | "busy" | "neutral";

/** Pill tone per status, chat and report statuses alike (web.js PILL). */
export const TONE: Record<string, Tone> = {
  answered: "good",
  approved: "good",
  clarify: "info",
  paused: "warn",
  queued: "busy",
  running: "busy",
  refused: "bad",
  rejected: "bad",
  failed: "bad",
  not_understood: "bad",
  error: "bad",
  limited: "warn",
  unavailable: "neutral",
  stopped: "neutral",
};
