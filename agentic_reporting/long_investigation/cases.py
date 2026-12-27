"""Past cases: what an approved investigation found, so the next one can test it first.

    cases.save(case)                                  # only from ``steps.finish``, after an approval
    cases.similar(question, metric, groups)           # up to three this person may read, by meaning
    cases.read(case_id, groups)                       # one, or None: the same for hidden and made-up
    cases.delete(case_id) / cases.forget(owner)

**A case is a hint, never a fact.** It holds the question, the scope, the periods and WHERE the
change sat (one split and one part). It holds no figure at all, so no old number can reach a new
answer. Code reads the split and the part, checks both against today's catalogue, and the agents
measure them on today's data. No text of a case is put in any prompt.

**Who may see one.** A case carries the readers of the data it was built on. The search asks S3
Vectors only for rows open to the person's groups; then code reads the case itself from the store
and checks the readers again. So a wrong or old row in the index shows nobody anything.

**Two places.** The store holds the case (owner ``org``, because its readers share it) and a
pointer under the person it came from. The index holds only a vector, the readers and the metric.
Saving writes the index last and deleting clears it first, so a half-done save is not found and a
half-done delete shows nothing; both can be repeated.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.doc_search import EVERYONE, NOBODY
from agentic_reporting.embeddings import Embedder
from agentic_reporting.investigate.dims import by_name
from agentic_reporting.long_investigation.access import may_read
from agentic_reporting.long_investigation.records import seconds_of
from agentic_reporting.long_investigation.rules import LongRules
from agentic_reporting.store.base import ORG, PutOptions, StateStore

KIND, MINE = "past_case", "my_case"
SEARCHED = 20                    # rows asked of the index; code keeps the few that pass
FILTER_GROUPS = 90               # the service takes 100 values in one filter
INDEX_SETTINGS = {"dataType": "float32", "distanceMetric": "cosine"}


class Place(BaseModel):
    """Where the change sat: ``part`` of the split ``cut``, inside ``within`` when it was found there."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    cut: str                                  # a name from specs/investigate.yaml
    part: str
    within_cut: str | None = None
    within_part: str | None = None

    def words(self) -> str:
        """"United Kingdom, by sales territory country"."""
        inside = f", inside {self.within_part}" if self.within_part else ""
        return f"{self.part}, by {by_name(self.cut).label}{inside}"


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    owner: str
    question: str
    metric: str
    metric_label: str
    filters: list[str] = Field(default_factory=list)       # "country = Canada"
    periods: list[str]                                     # the two periods' labels
    direction: str                                         # "fall" | "rise" | "change"
    place: Place
    readers: list[str] = Field(min_length=1)
    found_at: str
    expires_at: str


@dataclass
class Cases:
    store: StateStore
    index: Any                       # ``CaseIndex``
    rules: LongRules
    clock: Callable[[], float] = field(default=time.time)

    def save(self, case: Case) -> None:
        options = PutOptions(expires_at=int(seconds_of(case.expires_at)))
        self.store.put(case.owner, MINE, case.id, {}, options)
        self.store.put(ORG, KIND, case.id, case.model_dump(), options)
        self.index.put(case)

    def read(self, case_id: str, groups: Iterable[str] | None) -> Case | None:
        """The case, when somebody in ``groups`` may read it now. Hidden, expired, deleted and
        made-up ids all get the same None."""
        try:
            body = self.store.get(ORG, KIND, case_id)
        except ValueError:
            return None
        if body is None:
            return None
        case = Case.model_validate(body)
        if seconds_of(case.expires_at) <= self.clock() or not may_read(case.readers, groups):
            return None
        return case

    def similar(self, question: str, metric: str, groups: Iterable[str] | None) -> list[Case]:
        """The nearest past cases about ``metric`` this person may read, best first."""
        if groups is None or self.rules.past_cases == 0:
            return []
        kept: list[Case] = []
        for case_id, similarity in self.index.nearest(question, metric, sorted(groups)):
            if similarity < self.rules.min_similarity or len(kept) == self.rules.past_cases:
                break
            case = self.read(case_id, groups)
            if case is not None and case.metric == metric:
                kept.append(case)
        return kept

    def embedding_usd(self) -> float:
        """What this process has spent on vectors for cases so far."""
        return self.index.embedder.cost_usd

    def mine(self, owner: str) -> list[str]:
        return [key for key, _ in self.store.query(owner, MINE, limit=200)]

    def is_mine(self, owner: str, case_id: str) -> bool:
        try:
            return self.store.get(owner, MINE, case_id) is not None
        except ValueError:
            return False

    def delete(self, case_id: str) -> bool:
        """Delete one case everywhere. The pointer goes last: a repeat finds what is left."""
        body = self.store.get(ORG, KIND, case_id)
        self.index.delete([case_id])
        gone = self.store.delete(ORG, KIND, case_id)
        if body is not None:
            self.store.delete(body["owner"], MINE, case_id)
        return gone

    def forget(self, owner: str) -> int:
        """Delete every case that came from ``owner``. Returns how many."""
        count = 0
        while mine := self.mine(owner):
            for case_id in mine:
                self.delete(case_id)
                self.store.delete(owner, MINE, case_id)
                count += 1
        return count


# --- the index -------------------------------------------------------------------------------------

def index_name(source: str, embedder: Embedder) -> str:
    """One index for each source database and embedding model, apart from the documents' index: a
    past case must never turn up as a document."""
    from agentic_reporting.doc_index import index_name as documents_index_name
    return "cases-" + documents_index_name(source, embedder).removeprefix("docs-")


class CaseIndex:
    """The vectors of the cases, in Amazon S3 Vectors (or ``MemoryVectors``, the same calls)."""

    def __init__(self, client: Any, bucket: str, name: str, embedder: Embedder) -> None:
        self.client, self.bucket, self.name, self.embedder = client, bucket, name, embedder
        self._where = {"vectorBucketName": bucket, "indexName": name}

    def _vector(self, text: str) -> list[float]:
        # both sides are questions, so both are embedded as questions
        return self.embedder.embed([text], kind="query")[0]

    def put(self, case: Case) -> None:
        self.client.put_vectors(**self._where, vectors=[{
            "key": case.id, "data": {"float32": self._vector(case.question)},
            "metadata": {"readers": case.readers, "metric": case.metric}}])

    def delete(self, case_ids: list[str]) -> None:
        self.client.delete_vectors(**self._where, keys=case_ids)

    def nearest(self, question: str, metric: str, groups: list[str]) -> list[tuple[str, float]]:
        """``(case id, similarity)`` of the nearest rows open to ``groups``. The filter runs inside
        the service, before ranking, so a hidden case takes nobody's place."""
        vector = self._vector(question)
        if not any(vector):
            return []
        readers = [EVERYONE, *[group for group in groups if group not in (EVERYONE, NOBODY)]]
        if len(readers) > FILTER_GROUPS:
            logging.getLogger(__name__).warning("a person in %d groups: %d are searched", len(readers),
                                                FILTER_GROUPS)
            readers = readers[:FILTER_GROUPS]
        answer = self.client.query_vectors(
            **self._where, topK=SEARCHED, returnMetadata=True, returnDistance=True,
            queryVector={"float32": vector},
            filter={"$and": [{"readers": {"$in": readers}}, {"metric": {"$in": [metric]}}]})
        return [(row["key"], 1 - row["distance"]) for row in answer["vectors"]]


def open_cases(source: str, embedder: Embedder, store: StateStore, rules: LongRules) -> Cases:
    """The cases of this deployment: the bucket ``DOC_INDEX_BUCKET``, or memory for the fake embedder."""
    bucket = os.environ.get("DOC_INDEX_BUCKET")
    if bucket:
        from agentic_reporting.aws_clients import s3_vectors
        client: Any = s3_vectors()
    elif embedder.model_id.startswith("fake"):
        from agentic_reporting.vectors_memory import MemoryVectors
        client, bucket = MemoryVectors(), "memory"
    else:
        raise RuntimeError("DOC_INDEX_BUCKET is not set: past cases need the S3 Vectors bucket")
    return Cases(store, CaseIndex(client, bucket, index_name(source, embedder), embedder), rules)
