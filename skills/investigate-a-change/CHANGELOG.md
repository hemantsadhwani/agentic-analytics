# Changelog

- 2026-12-15: first version (ADR-0035, release 1): planner, four agents, follow-up round, writer; caps from the R1.0 spike.
- 2026-12-15: writer: keep each figure next to its own name; "moved the other way" only of a part that did (the checker enforces both: checker.attribution_problems).
- 2026-12-15: round2_minimum (agents.yaml): code adds a document search on the top movers and, with a knowledge graph, "what belongs to" the biggest mover the graph can expand, when the follow-up model did not ask; the plan marks tasks code added ("added by the playbook rule"). Relationships findings list names only.
- 2026-12-15: a percent metric: no line sums or shares a change across parts, and the summary may not say a part "accounts for" it (checker.ratio_problems; writer rule 5).
- 2026-12-15: a promotion that ran at the same time is tested, not just listed: the mover is split by promotion type (round2_minimum sales, preset cut); follow_up_tasks 3 -> 4; the follow-up prompt names the useful follow-ups; the writer says what share of the mover's change was sold under the promotion type.
- 2026-12-15: every answer opens with a code-written headline (metric, both values, change, percent; plain period names); the writer is told not to repeat it.
- 2026-12-15: one basis for a drill-down share: a part inside a mover is a share of that mover's change, named ("of Reseller's fall"); no whole-change share is offered for it; the checker rejects a whole-change share in a sentence about inside a mover.
- 2026-12-15: a model sentence that only repeats the code headline (no other number, no part named) is dropped by code; all dropped -> code lines, answer_mode "code".
- 2026-12-15: nothing measured twice (cuts and relationships questions; a repeat is skipped, a task with nothing new is marked skipped); the follow-up repairs a round-2 ask that repeats a round-1 ask word for word.
- 2026-12-15: no cause word in an ask: one repair, then the catalogue's standard ask for that agent ("ask reworded by the playbook rule"); both planner prompts say ask where and what was recorded.
- 2026-12-15: model_calls 14 -> 16. Real runs of the three reference questions use 8 to 13 calls now that round 2 may hold four tasks; 14 left one spare call, so a single repair could cut a run short. The dollar cap ($0.02) is unchanged; the dearest real run cost $0.0104.
