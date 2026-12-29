# The evals

An **eval** is a test that measures how good the answers are, not only whether the code runs. Most have two ways to run:

| Way | Model | Cost | What it proves |
|---|---|---|---|
| `--fake` | a stand-in that gives fixed replies | $0 | The harness and the code. **Nothing about a model** |
| real | the product's own models | cents | How good the answers are. The result is kept in `results/` |

**Recorded replies** make a repeat free: with `REPLY_STORE` set, each real reply is paid once and read back after that (`recorded.py`). They have
nothing to do with the replay button of the control tower.

## Start reading here
1. `tower_eval.py`: the whole control tower offline, every replay month, twice.
2. `chat_eval.py`: golden questions for the chat. A golden question has its right answer written down first.
3. `release_gate.py`: the questions that a release must pass before prod.

## The flow of a real eval
1. The golden set or the attack set is written and checked first (`datasets/`). A sealed set has a hash and runs once.
2. The eval asks the product, not a model by itself.
3. Code compares each answer. No model judges another.
4. `purse.py` stops the run at its dollar limit.
5. The numbers go to `results/`, and are reported whatever they show.

## The files
| File | What it measures |
|---|---|
| **The control tower** | |
| `tower_eval.py`, `tower_world.py` | The right cases and the right ends; the whole tower in one process |
| `tower_fixtures.py` | Not a test: writes the page's sample data from the real records |
| `action_eval.py` | The ticket code picks, the opening a model writes, and what the ticket says about a part |
| `improvement_proof.py`, `improvement_faults.py`, `improvement_script.py` | 20 planted faults: how many the improvement team finds and repairs. Not run on real models yet |
| `demand_agent_eval.py`, `demand_sample.py`, `demand_wire.py` | The demand agent's refusals, verdicts and sign-off |
| `state_machine.py`, `state_machine_rules.py` | Run the step files that Terraform deploys, in this process |
| **The release gate** | |
| `release_gate.py`, `gate_questions.py`, `gate_records.py` | 36 questions of five agents, and what the gate keeps |
| **Chat, reports, investigations** | |
| `chat_eval.py`, `chat_threads_eval.py`, `forecast_chat_eval.py` | Questions, conversations, forecast questions |
| `report_eval.py`, `schema_linking_eval.py`, `cypher_eval.py` | Reports, the link from words to tables, graph questions |
| `investigate_eval.py`, `investigate_arms.py`, `investigate_single_agent.py` | The investigation team against one agent with every tool |
| `long_investigation_eval.py` | Long investigations end, and cost what they say |
| `ontology_ablation.py` | What the ontology fixes |
| **Documents** | |
| `rag_eval.py`, `retrieval.py`, `retrieval_metrics.py` | Answers from documents |
| `ingest_eval.py`, `parser_bench.py`, `vision_bench.py`, `embed_latency.py` | Uploaded files, PDF readers, picture models, speed |
| `document_screen_eval.py`, `document_screen_known.py`, `screen_set.py`, `screen_score.py`, `own_texts.py` | The document screen |
| **Attacks** | |
| `redteam_eval.py` | How many attacks get through |
| **Data and models** | |
| `sales_gold_eval.py`, `warehouse_parity_eval.py` | The new data gives the same answers |
| `model_bench.py` | The cheapest model that passes |
| **Shared** | |
| `recorded.py`, `purse.py`, `sealed_run.py`, `git_state.py`, `fixture_store.py` | Recorded replies, the money limit, a set that runs once, the commit, a tiny forecast store |

CI runs the offline ones on every push that changes code (`.github/workflows/ci.yml`).
