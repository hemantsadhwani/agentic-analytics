# Glossary

One line each. The numbers in brackets are the guide pages that use the word.

| Word | Meaning |
|---|---|
| Agent | Software where a model decides the next step, often by calling tools. (1) |
| Agentic workflow | Fixed steps, some done by a model. Less freedom than an agent. (1) |
| Allow-list | A list of the only things that are permitted. (9) |
| Amazon Bedrock | An AWS service that runs many companies' models. (7, 10) |
| Anchor (time anchor) | The last date in the data. Relative dates count back from it. (6, spine) |
| API Gateway | The AWS front door for an API. It can limit requests. (10) |
| Append-only | New records can be added, but old ones cannot be changed. (11) |
| Attribution warning | A true number whose row or column is not named in its sentence. Shown to the reviewer. (5) |
| Audit log (audit row) | A record of every decision: who, what, when, which model, what cost. (1, 4) |
| Benchmark | Running real models on a golden set and measuring accuracy, cost and speed. (7, 8) |
| Blast radius | How much breaks if one key or system is compromised. (9) |
| BM25 | The classic keyword-search score: shared words, weighted by how rare they are. (12) |
| Bounded autonomy | The model acts only inside limits enforced by code. (1) |
| Budget | A limit on money and model calls for one run. (4) |
| Chatbot | A program you ask questions in plain words. (1) |
| Checkpoint | Saved state after each step, so a crashed run can resume. (4, 11) |
| Chunk (passage) | A piece of a document, indexed and retrieved on its own. (12, 13) |
| CI | Continuous integration: tests that run on every push. (8, 11) |
| Citation (fact key) | The model's claim of where a number came from, like `revenue[0]`. (4, 5) |
| Clarifying question | The bot asks the user instead of guessing a meaning. (6) |
| Classifier | A small model that sorts inputs into groups. (12) |
| CloudFront | AWS's network that serves web pages fast, over HTTPS. (10) |
| Container | A packed app with everything it needs to run. (10) |
| Converse API | Amazon Bedrock's single way to call any of its models. (7) |
| CronJob | A Kubernetes job that runs on a timetable. (10) |
| Cross-encoder (reranker) | A model that reads the question and a passage together and scores the match. Precise, but costs a call. (12) |
| Data lineage | Knowing exactly where each number came from. (2) |
| Data minimisation | Not loading data you do not need, especially personal data. (2) |
| Data warehouse | A database built for questions like "sales by region by month". (2, data) |
| Dataset (view) | A saved query that puts several tables in one shape, like `FactSales`. (spine) |
| Defence in depth | Several independent security layers. (9) |
| Deterministic | Same input, same output, every time. (5) |
| Dimension table | Describes things in an event: product, customer, territory. (2) |
| DPDP Act | India's Digital Personal Data Protection Act, 2023. (2, 7) |
| DynamoDB | AWS's pay-per-use database for small records. (10, 11) |
| Embedding (vector) | A list of numbers for a text's meaning. Similar meanings are close together. (12, 13) |
| Entity | A column whose values are names users type ("Mountain Bikes"). (spine) |
| Entity resolution | Recognising that different names or codes mean the same thing. (12) |
| Escalation tier | A stronger, pricier model used only when the default fails. (7) |
| Evaluation (eval) | Measuring the AI's results on a fixed set of examples. (8) |
| Fact (in a report) | One number from a query result, keyed by column and row. (4, 5) |
| Fact table | One row per business event, such as a sales line. (2) |
| Fail closed | When unsure, refuse. An unknown price stops the call. (7) |
| Faithfulness | Every claim in an answer is supported by the cited text. (12) |
| Fake model (fake provider) | A small stand-in that acts like a model but never changes. Used in tests. (7, 8) |
| Fan trap | A join that repeats rows, so sums come out too big. (6) |
| Filter | A condition that keeps only some rows, like "region = Northwest". (6) |
| Forecast | A number for a future month, made by the forecasting code. (4) |
| Foreign key (key) | A column that points to a row in another table. (2) |
| Git | A tool that keeps every version of every file, with who changed it. (spine) |
| Golden set (golden file) | Inputs with known correct results, used as a test. (3, 8) |
| Governed metric | A business number defined once, with an owner, used everywhere. (3) |
| GraphRAG | An LLM pulls entities from text into a knowledge graph, and search uses that graph. (12) |
| Hash chain | Each log line stores the fingerprint of the one before. Edits break the chain. (6, 9) |
| Hierarchy | Which value rolls up into which: product, then subcategory, then category. (spine) |
| HNSW | The usual index for fast approximate nearest-neighbour vector search. (12) |
| Human-in-the-loop | A person approves before an AI result takes effect. (4) |
| Hybrid search | Keyword and vector search together, results combined. (12) |
| Idempotent | Safe to run twice: the second run changes nothing. (12) |
| In-region | The model runs in the same cloud region as the data. (7) |
| Indirect prompt injection | Instructions hidden inside a retrieved document rather than in the question. (12) |
| Join | Linking rows of two tables by a shared key. (6) |
| JSON | A simple text format for structured data. (4, 7) |
| Keyword search | Search by shared words. (12, 13) |
| Kill switch | One setting that turns the demo off at once. (9) |
| Knowledge graph | Business things (products, regions) and how they relate, as a graph. (6) |
| Kubernetes | A system that runs containers on a group of servers. An older option here. (10) |
| Lambda | AWS's serverless function: your code runs once per request. (10) |
| LangGraph | A library for building model workflows as graphs, with checkpoints and pauses. (4) |
| Least privilege | Each identity gets only the access its job needs. (9) |
| Licence (MIT) | The terms of use. MIT lets anyone use and share the data. (data) |
| Linked subset | The few tables and columns a question needs. It is all the SQL model sees. (6) |
| Linker | Code that matches question words to metrics, tables and joins. (6) |
| LLM | Large language model: predicts text. Fluent, not a source of truth. (1) |
| LLM as a judge | Asking a second model whether the first one was right. (5) |
| LLM gateway | One place through which all model calls go. (7) |
| Long context | Putting the whole corpus in the prompt instead of retrieving. (12) |
| Meaning search (vector search) | Search by closeness of meaning, using embeddings. (12, 13) |
| Metric | A governed number, with one SQL expression, an owner and other words for it. (3, spine) |
| Module | One Python file with one job. (architecture) |
| MRR | Mean reciprocal rank: on average, how high the first right result appears. (12) |
| Mutation testing | Deliberately breaking inputs to prove a check catches them. (5) |
| Negative control | A test input built to fail, proving the gate can fail. (8) |
| Node | One step (one box) in a LangGraph graph. (4) |
| Ollama | A tool that runs a model on your own computer. (7) |
| Ontology | A written, shared model of business words and how they relate. (spine) |
| OWASP | A group that publishes the standard lists of web and AI security risks. (9) |
| OWASP LLM Top 10 | The standard list of the ten biggest security risks of LLM apps. (9) |
| p50 / p95 | Times that half / 95% of answers are faster than. (13) |
| pgvector | A Postgres extension that stores vectors and searches them. (12) |
| Prompt | The text you send to a model. (1, 8) |
| Prompt injection | Text that tricks a model into ignoring its instructions. (9) |
| Provider | The one piece of code every model call goes through. (7) |
| pytest | The tool that runs the Python tests. (8) |
| Query | One request to a database for data. (6) |
| RAG | Retrieval-augmented generation: find relevant documents, then answer from them. (12, 13) |
| Rank fusion (RRF) | See reciprocal rank fusion. (12) |
| Read replica | A read-only copy of a database, for analytics. (2, 10) |
| Read-only | Can look, cannot change. (2, 9) |
| Recall@k | How often the right passage is in the top k results. (12) |
| Reciprocal rank fusion (RRF) | Combining ranked lists by summing 1/(60 + rank). No model needed. (12) |
| Regular expression | A text pattern that code uses to find things, like numbers. (5) |
| Release manifest | One record of everything a release depends on: code, model, prompts, data. (7) |
| Reseller | A shop that buys bikes to sell them on. (data) |
| Role | A label on a user that says what they may do, like `approver`. (4, 9) |
| Router | Code or a small model that sends each question down the cheapest path that works. (12) |
| Row-level security (RLS) | The database filters rows by who is asking. (9, 10) |
| Runbook | Written steps to fix a known problem. (10) |
| S3 | AWS file storage. (10) |
| S3 Vectors | Amazon S3's low-cost vector storage, for large collections queried less often. (12) |
| Schema graph | A map of tables, columns, joins and metrics, built from metadata. (6) |
| SELECT | The SQL command that reads data and changes nothing. (3, 9) |
| Semantic cache | Reusing an earlier answer for a question with the same meaning. (12) |
| Semantic layer | The company's shared definitions of business metrics. (3) |
| Serverless | Cloud code that runs only when called, and costs nothing when idle. (10) |
| SHA-256 (fingerprint) | A fingerprint of a file. Any change gives a different fingerprint. (2, 3) |
| Skill (report skill) | A folder under `skills/` holding one report's SQL, prompts and tests. (3, 4) |
| SLM | Small language model: a few billion parameters. Cheaper and faster, less capable. (12) |
| SLO | Service level objective: a reliability target, like "95% under 5 seconds". (10) |
| Spec (report spec) | A YAML file: per section, one SQL query and one writing instruction. (3) |
| Specs as code | Report definitions kept and reviewed like program code. (3) |
| SQL | The language used to ask a database for data. (1) |
| SQLite | A small database kept in one file. (11) |
| Star schema | A warehouse layout: facts in the middle, dimensions around. (2) |
| Structured output | The model must reply in a fixed JSON shape. (4, 7) |
| Synonym | Another word people use for the same thing. (3) |
| Terraform | A tool that builds cloud infrastructure from code. (10) |
| Text-to-SQL | A model turns a question into a SQL query. (6) |
| Thread | One user's chain of questions, saved so follow-ups make sense. (6) |
| Token | A small piece of text. Models are billed per token. (7, 13) |
| Tolerance | How far a number may be from the fact and still pass. (5) |
| Unit test | A small test of one piece of code. (8) |
| Value index | A lookup from business names to exact values in the data. (6) |
| Vector database | A system built to store embeddings and find the nearest ones fast. (12) |
| View | A saved query that looks like a table, like `FactSales`. (data, spine) |
| VPC | A private network inside the cloud. (10) |
| YAML | A simple text format for settings and lists. (3, spine) |
