"""The document index in S3 Vectors: make sure it exists, and fill it (ADR-0041).

    python infra/document_index.py bucket --env dev                  # prints the bucket's name
    python infra/document_index.py fill --env dev                    # the deploy, before the new code
    python infra/document_index.py cases --env dev                   # the index of past cases (ADR-0049)
    python infra/document_index.py forget-case --env dev --id <case>  # an operator deletes one past case
    python infra/document_index.py show --env dev                    # how many chunks each part holds
    python infra/document_index.py delete --bucket <name>            # only when asked (a test bucket)

**Why a script and not Terraform.** The provider this stack is pinned to (AWS 5) has no S3 Vectors
resources. This script owns the bucket and the index, idempotently, by name, as ``neptune_graph.py`` does
for the graph; Terraform owns the rights to use them. When the stack moves to a provider that has the
resources, they move into Terraform with an ``import`` block.

**What ``fill`` writes.** The product's own sources (descriptions, promotions, data notes) become the
part ``catalogue``: only new or changed text is embedded (all of it: about $0.0001). Then every uploaded
document that has a chunk file but no part in the index is added: that moves the uploads over on the first
run, and does nothing later. It ends with a check: the golden questions' chunks must be found.

Credentials come from the standard chain (the deploy role in CI, ``AWS_PROFILE=agentic`` locally).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DB = ROOT / "samples" / "adventureworks.sqlite"
GOLDEN = ROOT / "eval" / "datasets" / "golden" / "rag_questions_adventureworks.json"
TAGS = {"project": "agentic-ref", "managed_by": "infra/document_index.py"}
TOP = 5


def bucket_name(env: str) -> str:
    import boto3
    return f"aref-{env}-vectors-{boto3.client('sts').get_caller_identity()['Account']}"


def ensure(client: Any, bucket: str, index: Any, tags: dict[str, str],
           settings: dict[str, Any] | None = None) -> list[str]:
    """Creates the bucket and the index where they are missing. Returns what it made. ``settings``:
    the index's own; None: the documents'."""
    from agentic_reporting.data.doc_index import SETTINGS
    made = []
    try:
        client.get_vector_bucket(vectorBucketName=bucket)
    except client.exceptions.NotFoundException:
        client.create_vector_bucket(vectorBucketName=bucket, tags=tags)
        made.append(f"bucket {bucket}")
    try:
        client.get_index(vectorBucketName=bucket, indexName=index.name)
    except client.exceptions.NotFoundException:
        client.create_index(vectorBucketName=bucket, indexName=index.name, dimension=index.embedder.dim,
                            **(settings or SETTINGS))
        made.append(f"index {index.name}")
    return made


def missing_uploads(store: Any, held: dict[str, int]) -> list[str]:
    """Documents with a chunk file and no part in the index."""
    from agentic_reporting.data.ingest.indexer import part_of
    doc_ids = [key[len("chunks/"):-len(".jsonl")] for key in store.keys("chunks/")]
    return [doc_id for doc_id in doc_ids if part_of(doc_id) not in held]


def fill(index: Any, store: Any) -> dict[str, Any]:
    """The product's own chunks, then the uploads the index does not know yet."""
    from agentic_reporting.data.documents import load_chunks
    from agentic_reporting.data.ingest.indexer import publish
    chunks, _ = load_chunks(DB)
    stats = index.sync(chunks)
    moved = missing_uploads(store, index.parts())
    for doc_id in moved:
        publish(store, index, doc_id)
    return {**stats, "uploads_added": moved}


def not_found(index: Any) -> list[str]:
    """The golden questions whose chunk is not among the top hits."""
    questions = json.loads(GOLDEN.read_text(encoding="utf-8"))["questions"]
    lost = []
    for question in questions:
        wanted = set(question["expected_ids"])
        if wanted and not wanted & {hit.chunk.id for hit in index.retrieve(question["question"], k=TOP).hits}:
            lost.append(question["question"])
    return lost


def _open(env: str) -> tuple[Any, str]:
    from agentic_reporting.core.aws_clients import s3_vectors
    from agentic_reporting.data.doc_index import DocIndex, index_name
    from agentic_reporting.data.embeddings import get_embedder
    bucket, embedder = bucket_name(env), get_embedder("titan")
    return DocIndex(s3_vectors(), bucket, index_name(DB.stem, embedder), embedder), bucket


def run_fill(env: str) -> int:
    from agentic_reporting.data.ingest.workspace import open_store
    index, bucket = _open(env)
    for made in ensure(index.client, bucket, index, {**TAGS, "env": env}):
        print(f"created {made}")
    store = open_store(f"s3://{bucket.replace('-vectors-', '-artifacts-')}/docs")
    print(json.dumps({"index": index.name, **fill(index, store)}))
    lost = not_found(index)
    for question in lost:
        print(f"NOT FOUND in the top {TOP}: {question}")
    print(f"golden questions: {'all found' if not lost else f'{len(lost)} lost'}; parts: {index.parts()}")
    return 1 if lost else 0


def _open_cases(env: str) -> tuple[Any, str]:
    from agentic_reporting.agents.investigation.long.cases import CaseIndex, index_name
    from agentic_reporting.core.aws_clients import s3_vectors
    from agentic_reporting.data.embeddings import get_embedder
    bucket, embedder = bucket_name(env), get_embedder("titan")
    return CaseIndex(s3_vectors(), bucket, index_name(DB.stem, embedder), embedder), bucket


def run_cases(env: str) -> int:
    """The empty index of the past cases, made once before long investigations are switched on. The
    product fills it; deleting a case empties it. Nothing is embedded here."""
    from agentic_reporting.agents.investigation.long.cases import INDEX_SETTINGS
    index, bucket = _open_cases(env)
    made = ensure(index.client, bucket, index, {**TAGS, "env": env}, INDEX_SETTINGS)
    print(f"created {', '.join(made)}" if made else f"index {index.name} is there")
    return 0


def run_forget_case(env: str, case_id: str) -> int:
    """Deletes one past case by its id: the row, its owner's pointer and its vector. For an operator
    who must take a case away that is not theirs. The id is on the page: ``/long``, or a case's link."""
    from agentic_reporting.agents.investigation.long import forget
    from agentic_reporting.core.store.base import ORG
    from agentic_reporting.core.store.dynamodb import DynamoStore
    store = DynamoStore(f"aref-{env}-state")
    row = store.get(ORG, forget.KIND, case_id)
    _open_cases(env)[0].delete([case_id])                # also a vector whose row is gone already
    if row is None:
        print(f"no past case {case_id}: nothing but its vector could be left, and that is deleted")
        return 1
    forget.delete_rows(store, case_id, row["owner"])
    print(f"deleted the past case {case_id}")
    return 0


def delete(bucket: str) -> None:
    """Deletes every index of a bucket, then the bucket."""
    from agentic_reporting.core.aws_clients import s3_vectors
    client = s3_vectors()
    for index in client.list_indexes(vectorBucketName=bucket)["indexes"]:
        client.delete_index(vectorBucketName=bucket, indexName=index["indexName"])
        print(f"deleted index {index['indexName']}")
    client.delete_vector_bucket(vectorBucketName=bucket)
    print(f"deleted bucket {bucket}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("bucket", "fill", "cases", "forget-case", "show", "delete"))
    parser.add_argument("--env", choices=("dev", "prod"))
    parser.add_argument("--bucket", help="for delete: the bucket's full name")
    parser.add_argument("--id", help="for forget-case: the case's id")
    args = parser.parse_args(argv)
    os.environ.setdefault("AWS_REGION", "ap-south-1")
    if args.action == "delete":
        if not args.bucket:
            parser.error("delete needs --bucket")
        delete(args.bucket)
        return 0
    if not args.env:
        parser.error(f"{args.action} needs --env")
    if args.action == "bucket":
        print(bucket_name(args.env))
        return 0
    if args.action == "forget-case":
        if not args.id:
            parser.error("forget-case needs --id")
        return run_forget_case(args.env, args.id)
    if args.action in ("fill", "cases"):
        return (run_fill if args.action == "fill" else run_cases)(args.env)
    print(json.dumps(_open(args.env)[0].parts(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
