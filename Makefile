# agentic-reporting: every target is offline and $0 unless it says otherwise.
# Uses the repo venv if it exists, else whatever `python` is on PATH (CI, Docker).
PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python)
OLLAMA_HOST ?= http://localhost:11434
OLLAMA_MODEL ?= qwen2.5:7b-instruct
IMAGE ?= agentic-reporting:0.1.0
SPEC ?= specs/sales_mbr.yaml
DATA ?= samples/sales.sqlite
AW ?= samples/adventureworks.sqlite
Q ?= Which region had the highest net revenue last month?

.PHONY: help install samples test lint eval demo demo-ask demo-chat demo-report skills eval-chat resume list demo-private \
        docker-build docker-demo clean ontology ontology-check graphdb graphdb-check eval-cypher forecast

help:
	@echo "install samples test lint eval demo demo-ask demo-chat demo-report skills eval-chat resume THREAD=.. DECISION=.. list"
	@echo "demo-private docker-build docker-demo clean ontology ontology-check graphdb graphdb-check eval-cypher"
	@echo "forecast (writes forecasting/out/forecast_store.sqlite; demo-report then fills its demand outlook section)"

install:
	$(PY) -m pip install -e ".[all]"

samples:
	$(PY) samples/make_sales_db.py
	$(PY) samples/make_ops_db.py

test: samples
	$(PY) -m pytest -q

# The house standard (ADR-0039): ruff with ruff.toml, then the code map; then the release record
# (ADR-0057; write it with `python -m agentic_reporting.core.release_record`). CI runs the same three checks.
# The map script comes from the public golden-rules repo at a pinned commit; CI downloads the same file.
CODE_MAP_COMMIT ?= 42173186c03f24925b254faded75f51594a1f677
CODE_MAP ?= .cache/code_map-$(CODE_MAP_COMMIT).py

$(CODE_MAP):
	$(PY) -c "import pathlib, urllib.request; p = pathlib.Path('$(CODE_MAP)'); p.parent.mkdir(exist_ok=True); \
	p.write_bytes(urllib.request.urlopen('https://raw.githubusercontent.com/hemantsadhwani/golden-rules/$(CODE_MAP_COMMIT)/plugins/golden-rules/skills/dev-cycle/scripts/code_map.py').read())"

lint: $(CODE_MAP)
	$(PY) -m ruff check .
	$(PY) $(CODE_MAP) . --check
	$(PY) -m agentic_reporting.core.release_record --check

# The report goldens include every skills/*/golden.json; the monthly review skill runs on AdventureWorks.
eval: $(AW)
	$(PY) -m eval.report_eval --fake
	$(PY) -m eval.schema_linking_eval --fake

# Offline, deterministic: drafts the sales MBR with the fake provider and PAUSES at the gate.
demo: samples
	$(PY) -m agentic_reporting.agents.report.run --spec $(SPEC) --db $(DATA) --provider fake

# Offline: question -> schema graph -> linked subset -> SQL (fake writer) -> rows, read-only.
# make demo-ask DATA=samples/ops.sqlite Q="Which team had the most incidents last month?"
demo-ask: samples
	$(PY) -m agentic_reporting.agents.sales_chat.ask --db $(DATA) "$(Q)"

# The analytics chatbot on AdventureWorks DW (downloads the pinned public sample once).
# make demo-chat Q="What were internet sales of Mountain-200 Black, 38 in the Northwest in 2013?"
# Offline the fake writer knows only the golden questions; add PROVIDER=bedrock-converse for Gemma.
PROVIDER ?= fake
samples/adventureworks.sqlite:
	$(PY) samples/load_adventureworks.py

demo-chat: $(AW)
	$(PY) -m agentic_reporting.agents.sales_chat.chat --db $(AW) --provider $(PROVIDER) "$(Q)"

eval-chat: $(AW)
	$(PY) -m eval.chat_eval --fake
	$(PY) -m eval.rag_eval --fake
	$(PY) -m eval.forecast_chat_eval
	$(PY) -m eval.investigate_eval --fake

# The AdventureWorks monthly review (the report skill skills/monthly-business-review/, ADR-0017) as
# one HTML page (tiles, needs-a-decision, charts), paused at the gate; the preview path is printed.
# Offline fake prose; PROVIDER=bedrock-converse LLM_MODEL=deepseek.v3.2 for the model chosen for this report. Its demand outlook section reads
# the forecast store (run `make forecast` first); without one, that section says "Not drafted:
# forecast unavailable" and the rest of the report is unchanged.
demo-report: $(AW)
	$(PY) -m agentic_reporting.agents.report.run --skill monthly-business-review --provider $(PROVIDER)

# The report skill catalog (frontmatter of every skills/*/SKILL.md).
skills:
	$(PY) -m agentic_reporting.agents.report.skills list

# Demand forecasts (ADR-0010 to 0013; needs pip install -e ".[forecast,mcp]"): panel, backtest, gate,
# forecast, then one read-only store file that the report's forecast sections read over MCP. $0.
forecast: $(AW)
	$(PY) -m forecasting.pipeline --db $(AW) --out forecasting/out

# The ontology layer (ADR-0007; needs pip install -e ".[ontology]"): regenerate ontology/*.ttl from
# specs/, and, when AdventureWorks is loaded, build its instance graph and validate it with SHACL.
ontology:
	$(PY) -m agentic_reporting.data.ontology $(if $(wildcard $(AW)),--db $(AW),)

# Fails if ontology/*.ttl is stale (a spec changed and the files were not regenerated).
ontology-check:
	$(PY) -m agentic_reporting.data.ontology --check $(if $(wildcard $(AW)),--db $(AW),)
	$(PY) -m pytest -q tests/data/test_ontology.py

# The graph database (ADR-0007 step 5, ADR-0030; needs pip install -e ".[graphdb]"): Neptune when
# NEPTUNE_GRAPH_ID is set (plus AWS credentials), else Neo4j 5 from NEO4J_URI / NEO4J_USER /
# NEO4J_PASSWORD. Loads the AdventureWorks graph into :AgenticKG (idempotent) and checks the
# database equals the plan, node by node and edge by edge.
graphdb: $(AW)
	$(PY) -m agentic_reporting.data.graphdb --db $(AW)

graphdb-check: $(AW)
	$(PY) -m agentic_reporting.data.graphdb --db $(AW) --check
	$(PY) -m pytest -q tests/data/test_graphdb.py tests/agents/sales_chat/test_graph_chat.py

# Text-to-Cypher on the golden graph questions. Offline writer by default ($0); real models:
# make eval-cypher CYPHER_ARGS="--provider bedrock-converse --model google.gemma-3-12b-it --fallback-model deepseek.v3.2"
CYPHER_ARGS ?= --fake
eval-cypher: $(AW)
	$(PY) -m eval.cypher_eval $(CYPHER_ARGS)

# make resume THREAD=sales_mbr-20260930T101500Z DECISION=approve   (or reject)
resume:
	@test -n "$(THREAD)" || (echo "usage: make resume THREAD=<thread> DECISION=approve|reject" && exit 2)
	$(PY) -m agentic_reporting.agents.report.run --resume --thread $(THREAD) $(if $(DECISION),--decision $(DECISION) --role approver,)

list:
	$(PY) -m agentic_reporting.agents.report.run --list

# Local model, no cloud: needs `ollama serve` and the model pulled. Exits 0 with a hint if not.
demo-private: samples
	@if ! curl -s --max-time 3 $(OLLAMA_HOST)/api/tags >/dev/null 2>&1; then \
		echo "Ollama is not reachable at $(OLLAMA_HOST)."; \
		echo "Start it with \`ollama serve\` and pull the model: \`ollama pull $(OLLAMA_MODEL)\`."; \
		echo "(or: docker compose up -d ollama && docker compose exec ollama ollama pull $(OLLAMA_MODEL))"; \
		exit 0; \
	fi; \
	LLM_PROVIDER=ollama OLLAMA_HOST=$(OLLAMA_HOST) OLLAMA_MODEL=$(OLLAMA_MODEL) \
		$(PY) -m agentic_reporting.agents.report.run --spec $(SPEC) --db $(DATA) --provider ollama

docker-build:
	docker build -t $(IMAGE) .

docker-demo: docker-build
	mkdir -p .agentic_reporting
	docker run --rm --user "$$(id -u):$$(id -g)" -v "$$PWD/.agentic_reporting:/app/.agentic_reporting" \
		$(IMAGE) --spec specs/sales_mbr.yaml --db samples/sales.sqlite --provider fake

clean:
	rm -rf reports .agentic_reporting samples/*.sqlite .pytest_cache .ruff_cache
