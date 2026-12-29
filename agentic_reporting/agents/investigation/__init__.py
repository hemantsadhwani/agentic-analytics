"""Investigations: "why did it change?" (step A: the deterministic ground, no model).

* ``plan``: the shared types (periods, scope, cuts, completeness, forecast evidence);
* ``periods``: the two periods, from the question's words, by the product's time rules;
* ``dims``: the cut catalogue (``specs/investigate.yaml``) and which cuts a scope may use;
* ``cuts``: the numbers, one governed compiled query per period, joined in code;
* ``completeness``: whether a period runs past a source's data, and the like-for-like filter;
* ``forecast_evidence``: what the forecast expected, through the forecast MCP tools;
* ``warm``: fill the lazy caches on one thread before work fans out to others.
"""
