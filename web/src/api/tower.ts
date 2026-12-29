// The Sales Control Tower (ADR-0053) over the typed client: one function per route. The types come
// from openapi.json (`npm run gen`). Each comment names the Python model behind the type.
import { api } from "./client";
import { said, type Said } from "./long";
import type { components } from "./schema";

type Schemas = components["schemas"];

// agentic_reporting/workflows/tower/records.py
export type Case = Schemas["Case"]; // Case
export type Step = Case["status"]; // Step
export type Finding = Schemas["Finding"]; // Finding
export type Review = Schemas["Review"]; // Review
export type ProposedAction = Schemas["ProposedAction"]; // ProposedAction
export type RuleResult = Schemas["RuleResult"]; // RuleResult
export type Decision = Schemas["Decision"]; // Decision
export type Ticket = Schemas["Ticket"]; // Ticket
export type Outcome = NonNullable<Case["outcome"]>; // Outcome
// agentic_reporting/workflows/tower/views.py
export type ReplayStarted = Schemas["ReplayStarted"]; // ReplayStarted
export type Summary = Schemas["Summary"]; // Summary
export type CaseSummary = Schemas["CaseSummary"]; // CaseSummary
export type CaseList = Schemas["CaseList"]; // CaseList
export type BoardRow = Schemas["BoardRow"]; // BoardRow
export type Board = Schemas["Board"]; // Board
export type WaitingAction = Schemas["WaitingAction"]; // WaitingAction
export type Approvals = Schemas["Approvals"]; // Approvals
export type AuditRow = Schemas["AuditRow"]; // AuditRow
export type Audit = Schemas["Audit"]; // Audit
// agentic_reporting/core/quality_views.py
export type AgentCard = Schemas["AgentCard"]; // AgentCard
export type AgentCards = Schemas["AgentCards"]; // AgentCards
export type Quality = Schemas["Quality"]; // Quality
export type FeedbackKept = Schemas["FeedbackKept"]; // FeedbackKept
// agentic_reporting/api/routes/tower_models.py
export type ReplayMonth = NonNullable<Schemas["ReplayRequest"]["month"]>; // ReplayMonth
export type CaseDecision = Schemas["CaseDecisionRequest"]; // CaseDecisionRequest
export type Thumb = Schemas["ThumbRequest"]; // ThumbRequest

/** Query keys. Under "tower", so one call can refresh everything about cases. */
export const towerKeys = {
  all: ["tower"] as const,
  summary: ["tower", "summary"] as const,
  cases: (status?: Step) => ["tower", "cases", status ?? "all"] as const,
  case: (id: string) => ["tower", "case", id] as const,
  board: (id: string) => ["tower", "board", id] as const,
  approvals: ["tower", "approvals"] as const,
  audit: ["tower", "audit"] as const,
  agents: ["agents"] as const,
  quality: ["quality"] as const,
};

/** Replay one past month; without a month, the first one not used today. */
export const startReplay = (month?: ReplayMonth): Promise<Said<ReplayStarted>> =>
  said(() => api.POST("/api/tower/replay", { body: month ? { month } : {} }));

/** Before a demo: wake everything and start one replay run. Approvers only. */
export const warmUp = (): Promise<Said<ReplayStarted>> => said(() => api.POST("/api/tower/warmup"));

/** The control room's tiles. */
export const getSummary = (): Promise<Said<Summary>> => said(() => api.GET("/api/tower/summary"));

/** The live cases and the caller's own replay cases, newest first. */
export const listCases = (status?: Step): Promise<Said<CaseList>> =>
  said(() => api.GET("/api/tower/cases", { params: { query: status ? { status } : {} } }));

/** One whole case. */
export const getCase = (id: string): Promise<Said<Case>> => said(() => api.GET("/api/tower/cases/{case}", { params: { path: { case: id } } }));

/** The live board of one case. */
export const getBoard = (id: string): Promise<Said<Board>> => said(() => api.GET("/api/tower/cases/{case}/board", { params: { path: { case: id } } }));

/** Approve, reject or edit the proposed ticket. Approvers only. */
export const decideCase = (id: string, decision: CaseDecision): Promise<Said<Case>> =>
  said(() => api.POST("/api/tower/cases/{case}/decision", { params: { path: { case: id } }, body: decision }));

/** Close a case that is no real change. Approvers only. */
export const dismissCase = (id: string): Promise<Said<Case>> => said(() => api.POST("/api/tower/cases/{case}/dismiss", { params: { path: { case: id } } }));

/** The proposed tickets that wait for a person. Signed in only. */
export const getApprovals = (): Promise<Said<Approvals>> => said(() => api.GET("/api/tower/approvals"));

/** Every decision: who, when, what and why. Signed in only. */
export const getAudit = (): Promise<Said<Audit>> => said(() => api.GET("/api/tower/audit"));

/** Close a ticket of the built-in store with its outcome. Approvers only. */
export const closeTicket = (ticket: string, outcome: Outcome): Promise<Said<Case>> =>
  said(() => api.POST("/api/tower/tickets/{ticket}/outcome", { params: { path: { ticket } }, body: { outcome } }));

/** One card per agent. */
export const getAgents = (): Promise<Said<AgentCards>> => said(() => api.GET("/api/agents"));

/** Scores, feedback by week, improvement notes, the planted-fault result. */
export const getQuality = (): Promise<Said<Quality>> => said(() => api.GET("/api/quality"));

/** A thumb up or down on one answer or case. */
export const giveThumb = (thumb: Thumb): Promise<Said<FeedbackKept>> => said(() => api.POST("/api/feedback", { body: thumb }));
