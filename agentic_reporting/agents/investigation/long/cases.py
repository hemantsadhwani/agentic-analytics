"""Past cases: where a finished investigation found the change, so the next one can look there first.

    cases.save(case)                                  # only from ``answer.keep``: a checked answer
    cases.similar(question, metric, groups)           # up to three this person may read, by meaning
    cases.read(case_id, groups)                       # one, or None: the same for hidden and made-up
    cases.delete(case_id) / cases.forget(owner)

**A case is a hint, never a fact.** It holds the question, the scope, the periods and WHERE the
change sat (one split and one part). It holds no figure at all, so no old number can reach a new
answer. Code reads the split and the part, checks both against today's catalogue, and the agents
measure them on today's data. No text of a case is put in any prompt. That is why no person approves
one: a hint that is wrong costs one more query, and the answer says that today's numbers disagree.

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

from agentic_reporting.agents.investigation.dims import by_name
from agentic_reporting.agents.investigation.long import forget
from agentic_reporting.agents.investigation.long.access import may_read
from agentic_reporting.agents.investigation.long.forget import KIND, MINE
from agentic_reporting.agents.investigation.long.records import seconds_of
from agentic_reporting.agents.investigation.long.rules import LongRules
from agentic_reporting.core.store.base import ORG, PutOptions, StateStore
from agentic_reporting.data.doc_search import EVERYONE, NOBODY
from agentic_reporting.data.embeddings import Embedder

SEARCHED = 20                    # rows asked of the index; code keeps the few that pass
SEARCHES = 5                     # searches again after rows that lead nowhere were deleted
FILTER_GROUPS = 90               # the service takes 100 values in one filter
INDEX_SETTINGS = {"dataType": "float32", "distanceMetric": "cosine"}

LOG = logging.getLogger(__name__)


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
        """The nearest past cases about ``metric`` this person may read, best first. Rows whose case is
        gone (expired, or deleted while the feature was off) are deleted here and searched past, so
        they take nobody's place."""
        if groups is None or self.rules.past_cases == 0:
            return []
        search = self.index.search(question, metric, sorted(groups))
        for _ in range(SEARCHES):
            near = [(case_id, close) for case_id, close in search() if close >= self.rules.min_similarity]
            gone = [case_id for case_id, _ in near if self.store.get(ORG, KIND, case_id) is None]
            if not gone or not self._clear(gone):
                break
        kept: list[Case] = []
        for case_id, _ in near:
            case = self.read(case_id, groups)
            if case is not None and case.metric == metric:
                kept.append(case)
        return kept[:self.rules.past_cases]

    def _clear(self, case_ids: list[str]) -> bool:
        """Delete rows that lead nowhere. A search must not fail over it: False, and the log says why."""
        try:
            self.index.delete(case_ids)
        except Exception as e:  # noqa: BLE001  whatever the service said: these rows show nothing anyway
            LOG.warning("%d rows of past cases that are gone could not be deleted: %s", len(case_ids),
                        type(e).__name__)
            return False
        return True

    def embedding_usd(self) -> float:
        """What this process has spent on vectors for cases so far."""
        return self.index.embedder.cost_usd

    def mine(self, owner: str) -> list[str]:
        return forget.mine(self.store, owner)

    def is_mine(self, owner: str, case_id: str) -> bool:
        try:
            return self.store.get(owner, MINE, case_id) is not None
        except ValueError:
            return False

    def delete(self, case_id: str) -> bool:
        """Delete one case everywhere: out of the search first, then its rows."""
        body = self.store.get(ORG, KIND, case_id)
        self.index.delete([case_id])
        return body is not None and forget.delete_rows(self.store, case_id, body["owner"])

    def delete_own(self, case_id: str, owner: str) -> None:
        """The same for the person it came from; it also ends a delete that stopped halfway."""
        self.index.delete([case_id])
        forget.delete_rows(self.store, case_id, owner)

    def forget(self, owner: str) -> int:
        """Forget every case that came from ``owner``, and those its jobs would still make. The rows
        go even when the search index does not answer: without them it shows nothing."""
        found = self.mine(owner)
        count = forget.everything(self.store, owner, self.clock())
        if found:
            self._clear(found)
        return count


# --- the index -------------------------------------------------------------------------------------

def index_name(source: str, embedder: Embedder) -> str:
    """One index for each source database and embedding model, apart from the documents' index: a
    past case must never turn up as a document."""
    from agentic_reporting.data.doc_index import index_name as documents_index_name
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
        return self.search(question, metric, groups)()

    def search(self, question: str, metric: str,
               groups: list[str]) -> Callable[[], list[tuple[str, float]]]:
        """A search that can be run again without paying for the question's vector again. It gives
        ``(case id, similarity)`` of the nearest rows open to ``groups``. The filter runs inside the
        service, before ranking, so a hidden case takes nobody's place."""
        vector = self._vector(question)
        if not any(vector):
            return list
        readers = [EVERYONE, *[group for group in groups if group not in (EVERYONE, NOBODY)]]
        if len(readers) > FILTER_GROUPS:
            LOG.warning("a person in %d groups: %d are searched", len(readers), FILTER_GROUPS)
            readers = readers[:FILTER_GROUPS]

        def ask() -> list[tuple[str, float]]:
            answer = self.client.query_vectors(
                **self._where, topK=SEARCHED, returnMetadata=True, returnDistance=True,
                queryVector={"float32": vector},
                filter={"$and": [{"readers": {"$in": readers}}, {"metric": {"$in": [metric]}}]})
            return [(row["key"], 1 - row["distance"]) for row in answer["vectors"]]
        return ask


def open_cases(source: str, embedder: Embedder, store: StateStore, rules: LongRules) -> Cases:
    """The cases of this deployment: the bucket ``DOC_INDEX_BUCKET``, or memory for the fake embedder."""
    bucket = os.environ.get("DOC_INDEX_BUCKET")
    if bucket:
        from agentic_reporting.core.aws_clients import s3_vectors
        client: Any = s3_vectors()
    elif embedder.model_id.startswith("fake"):
        from agentic_reporting.data.vectors_memory import MemoryVectors
        client, bucket = MemoryVectors(), "memory"
    else:
        raise RuntimeError("DOC_INDEX_BUCKET is not set: past cases need the S3 Vectors bucket")
    return Cases(store, CaseIndex(client, bucket, index_name(source, embedder), embedder), rules)
