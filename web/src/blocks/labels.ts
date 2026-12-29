// Words the page shows for codes the service sends. Carried over from infra/site/app.js.

import type { Tone } from "@agentic/console-kit/status-pill";

export const STATUS: Record<string, string> = {
  answered: "Answered",
  clarify: "Asks back",
  refused: "Refused",
  not_understood: "Not found",
  unavailable: "Unavailable",
  limited: "Limit reached",
  error: "Error",
  working: "Working",
};

export const ROUTE: Record<string, string> = {
  sql: "from the warehouse (one read-only SQL query)",
  documents: "from product documents",
  forecast: "from the forecast store (one forecast tool, over MCP)",
  graph: "from the knowledge graph (one read-only Cypher query, Amazon Neptune)",
  investigate: "an investigation: a plan, several agents at the same time, every finding checked by code",
};

/** Stage names from agentic_reporting/core/progress.py, as the step list shows them. */
export const STEP: Record<string, string> = {
  guardrail: "Screening the text with Bedrock Guardrails",
  answer_cache: "Looking for an answer given before",
  understand: "Understanding the question",
  read: "Reading the question with our fine-tuned small model",
  check_reading: "Checking that reading against the data",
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
  // investigations (agentic_reporting/agents/investigation). Their SQL is compiled by code, never written
  // by a model, so they report "measure" and "run_cut", not write_sql / run_sql.
  measure: "Measuring the change in both periods (queries compiled by code)",
  plan: "Planning which agents to ask",
  pick_cuts: "Choosing how to split the change",
  run_cut: "Splitting the change (queries compiled by code)",
  pick_drills: "Choosing where to look closer",
  follow_up: "Deciding on follow-up questions",
};

/** Who does a step, for the steps that always have the same doer. The others (write_sql,
 *  write_answer, plan...) are a model for one question and code for another: see workflow.ts. */
export const STEP_DOER: Record<string, string> = {
  guardrail: "Guardrail",
  read: "Fine-tuned SLM",
  answer_cache: "Code",
  check_reading: "Code",
  resolve_dates: "Code",
  run_sql: "Code",
  run_sql_earlier: "Code",
  run_cypher: "Code",
  retrieve: "Search tool",
  check_pick: "Code",
  call_tool: "Forecast tool",
  check: "Code",
};

/** A model as the workflow names it, from its span ("chat google.gemma-3-12b-it"). A model this
 *  page does not know keeps its own id. */
export function modelLabel(spanName: string): string {
  const id = spanName.replace(/^chat /, "");
  if (id.includes("(fine-tuned)")) return "Fine-tuned SLM";
  if (id.includes("gemma-3-12b")) return "Gemma 3 12B";
  if (id.includes("deepseek.v3.2")) return "DeepSeek V3.2";
  return id;
}

/** The four agents of an investigation (agents/investigation/wire.py AGENT_LABEL). */
export const AGENT: Record<string, string> = {
  sales: "Sales analyst",
  forecast: "Forecast check",
  documents: "Documents",
  relationships: "Relationships",
};

/** A task's status in the plan, as words (never colour alone). */
export const TASK_STATUS: Record<string, string> = {
  queued: "Waiting",
  running: "Running",
  done: "Done",
  failed: "Failed",
  skipped: "Skipped",
};

/** The investigation's own status, as the plan shows it. */
export const PLAN_STATUS: Record<string, string> = {
  planning: "Planning",
  running: "Agents at work",
  writing: "Writing the answer",
  done: "Done",
  partial: "Partly done",
};

export const stepLabel = (name: string) => STEP[name] ?? name.replace(/_/g, " ");

export const SOURCE: Record<string, string> = {
  "governed metric": "Governed metric",
  "governed dimension": "Governed dimension",
  ontology: "Ontology",
  "knowledge graph": "Knowledge graph", // answers cached before 10 Dec 2026
  "time rule": "Time rule",
  "model reading, checked": "Fine-tuned SLM, checked by code",
};


/** Pill tone per status, chat and report statuses alike (web.js PILL). */
export const TONE: Record<string, Tone> = {
  answered: "good",
  approved: "good",
  clarify: "info",
  paused: "warn",
  queued: "busy",
  running: "busy",
  working: "busy",
  planning: "busy",
  writing: "busy",
  done: "good",
  partial: "warn",
  skipped: "neutral",
  refused: "bad",
  rejected: "bad",
  failed: "bad",
  not_understood: "bad",
  error: "bad",
  limited: "warn",
  unavailable: "neutral",
  stopped: "neutral",
};
