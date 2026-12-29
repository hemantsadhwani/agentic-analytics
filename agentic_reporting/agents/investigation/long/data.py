"""The one version of the data a job reads: copied when it starts, read by every step after it.

    version = shelf.keep(job_id, investigator)          # copies the two data files, and names the version
    investigator = shelf.open(job_id, version, investigator)       # the same data, on any worker, any day
    changed(version, version_of(investigator))          # [] or what a new release changed, in words

**New data never stops a job.** The warehouse file and the forecast store are small files that say
which version of the numbers to read (ADR-0050). A job keeps its own copy of both. New data goes live
beside the old one, and the job goes on with the version it began with, so one answer never mixes two.
The numbers of an old version stay in the database until three newer ones are there.

**What still ends a job** is a new release of the product that changes what a number means (the metric
definitions), or the promotions and data notes an agent may cite. They are in the code, not in the data.

**Not in it: the knowledge graph.** Neptune gives a graph no version that can be read. A graph fact is
"as it was when it was read", and the answer says so (``answer``). Nor is the order in which the search
index ranks the documents: that can change what is cited, never what a cited document says.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass, field, is_dataclass, replace
from pathlib import Path
from typing import Any

from agentic_reporting.agents.investigation.agents import DOC_SOURCES
from agentic_reporting.agents.investigation.dims import DEFAULT_CUTS
from agentic_reporting.agents.investigation.investigator import Investigator
from agentic_reporting.data.doc_search import stamp_of
from agentic_reporting.data.schema_graph import DEFAULT_METRICS, ROOT

DEFINITIONS = (Path(DEFAULT_METRICS), ROOT / "specs" / "entities.yaml", Path(DEFAULT_CUTS))
WORDS = {"definitions": "the metric definitions", "documents": "the promotions and data notes"}
FOLDER = "long"                 # the files of a job, beside its large results (``ledger``)
NONE = "none"


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:16]


def _documents_mark(documents: Any) -> str:
    """One hash over the documents an investigation may cite. They are in memory: no call is made."""
    if documents is None:
        return NONE
    seen = sorted(f"{chunk.id} {chunk.hash} {stamp_of(chunk)}" for chunk in documents.chunks
                  if chunk.source in DOC_SOURCES)
    return _hash("\n".join(seen).encode())


def version_of(investigator: Investigator) -> dict[str, str]:
    """What this release says: the definitions, and the documents that may be cited."""
    definitions = "".join(_hash(path.read_bytes()) for path in DEFINITIONS)
    return {"definitions": _hash(definitions.encode()), "documents": _documents_mark(investigator.docs)}


def changed(fixed: dict[str, str], now: dict[str, str]) -> list[str]:
    """What is not the same any more, in words a person knows."""
    return [words for part, words in WORDS.items() if fixed.get(part) != now.get(part)]


def _forecast_file(forecasts: Any) -> Path | None:
    """``forecasts``: a ``forecast_chat.Forecasts``, a store path, or None."""
    path = getattr(forecasts, "store", forecasts)
    return Path(path) if path is not None and Path(path).is_file() else None


@dataclass
class Shelf:
    """The data files of the jobs: in the blob store, and on this worker's disk once it needed them."""
    blobs: Any
    folder: Path = field(default_factory=lambda: Path(tempfile.gettempdir()) / "long-data")

    def keep(self, job_id: str, investigator: Investigator) -> dict[str, str]:
        """Copy the live data files for ``job_id`` and return the version it will read. Two workers may
        both do this: a file's name holds its hash, so the version that is kept names its own files."""
        version = version_of(investigator)
        files = {"warehouse": Path(investigator.db), "forecasts": _forecast_file(investigator.forecasts)}
        for part, path in files.items():
            version[part] = NONE
            if path is not None:
                content = path.read_bytes()
                version[part] = _hash(content)
                self.blobs.put(_key(job_id, part, version[part]), content, "application/octet-stream")
        return version

    def open(self, job_id: str, version: dict[str, str], investigator: Investigator) -> Investigator:
        """``investigator`` on the data this job began with."""
        db = self._file(job_id, "warehouse", version["warehouse"], Path(investigator.db).name)
        if version["forecasts"] == NONE:
            return replace(investigator, db=db, forecasts=None)
        store = str(self._file(job_id, "forecasts", version["forecasts"], "forecast_store.sqlite"))
        live = investigator.forecasts
        return replace(investigator, db=db,
                       forecasts=replace(live, store=store) if is_dataclass(live) else store)

    def _file(self, job_id: str, part: str, mark: str, name: str) -> Path:
        """The local copy. Its folder is named by its content, so jobs on one version share it, and the
        file keeps its name: other parts of the product look things up by it."""
        path = self.folder / mark / name
        if not path.is_file():
            content = self.blobs.get(_key(job_id, part, mark))
            if content is None:
                raise RuntimeError("the data this job began with is gone")
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as half:
                half.write(content)
            os.replace(half.name, path)                    # a reader never sees half a file
        return path


def _key(job_id: str, part: str, mark: str) -> str:
    return f"{FOLDER}/{job_id}/{part}-{mark}.sqlite"
