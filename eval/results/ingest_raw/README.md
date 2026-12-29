# Raw parser outputs (evidence and test fixtures)

What Amazon Textract and Bedrock Data Automation returned for the three GENERATED sample
documents in `samples/documents/`, captured once on 16 Dec 2026 from ap-south-1 (Mumbai).

* `textract_<doc>.json.gz`: `GetDocumentAnalysis` for `StartDocumentAnalysis` with
  `FeatureTypes=["TABLES", "LAYOUT"]`, all pages joined. `Geometry.Polygon` was removed to save
  space; `Geometry.BoundingBox` is kept.
* `bda_<doc>.json.gz`: the standard-output `result.json` of `InvokeDataAutomationAsync` through
  the profile `apac.data-automation-v1`, from a project with element granularity, bounding boxes
  and generative fields on, Markdown text format.

The AWS account id is replaced by `000000000000`. Nothing else was edited. The adapters in
`agentic_reporting/data/ingest/parsers/` are tested against these files, and `eval/parser_bench.py`
scores them against `samples/documents/truth.json` without paying for the calls again.
