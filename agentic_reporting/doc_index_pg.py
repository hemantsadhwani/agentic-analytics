"""The document index on Postgres with pgvector: the same behaviour as ``doc_index.DocIndex``,
for sets too large for one SQLite file or shared by many copies of the service (ADR-0040).

    index = PostgresDocIndex("postgresql://...", "adventureworks", embedder)
    index.sync(chunks)
    found = index.retrieve("Which road frame is the lightest?", k=5, scope=SearchScope(readers={"sales"}))

One set of tests runs on both indexes (``tests/test_doc_index_contract.py``).

* **One table per index name and embedding model.** A change of model starts a new table, so the
  old one still answers for the copies that use it, and going back needs no new embedding.
* **Vector search.** ``vector(dim)`` with an HNSW index (a graph of near neighbours, approximate).
  The rows a caller may see are counted first: up to ``EXACT_ROWS`` are compared one by one, which
  is exact; more go through HNSW, which reads on until it has enough allowed rows
  (``hnsw.iterative_scan``, pgvector 0.8 or later). HNSW alone can miss rows behind a narrow filter.
* **Keyword search.** A ``tsvector`` column with a GIN index: any of the question's words, ranked
  by ``RANK``. Postgres has no BM25, so the order differs from SQLite's.
* **Filters are part of the SQL condition**, before any ranking. Every value is a parameter.
* **Writers take turns** (an advisory lock per table) and write in one transaction: readers see the
  old rows until the commit, and copies that start together embed the text once.
* **Uploaded rows are marked.** ``adopt`` copies rows from the upload pipeline's file; ``sync``
  leaves them alone, so a new copy that starts does not delete them for the others.
* **A connection per operation**, so a serverless database with no work can pause. The first
  connection after a pause is slow: it may take ``RESUME_SECONDS``.

Needs ``psycopg`` 3 and a server with pgvector. Creating the first table also needs the right to
create it (and the extension, if the database does not have it yet).
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.doc_index import read_rows, vector_of
from agentic_reporting.doc_search import (
    CANDIDATES,
    EVERYONE,
    Allowed,
    Retrieval,
    SearchScope,
    all_queries,
    dumps,
    embed_plan,
    embed_queries,
    plan_sync,
    query_words,
    retrieve,
)
from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import Embedder
from agentic_reporting.store.postgres import vector_text

EXACT_ROWS = 5000                     # up to this many allowed rows are compared one by one
SCAN_ROWS = 20_000                    # HNSW gives up after reading this many rows
RESUME_SECONDS = 60                   # a paused Aurora Serverless takes 15 to 30 s or more to answer
RANK = "ts_rank"                      # measured against ts_rank_cd on the golden questions (ADR-0040)
SETUP_LOCK = 4_000_040                # any fixed number: one creator of tables at a time
_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,23}")

# Punctuation becomes a space first: Postgres would read "Mountain-200" as "mountain" and "-200".
DDL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS {table} (
    id        text PRIMARY KEY,
    source    text NOT NULL,
    title     text NOT NULL,
    text      text NOT NULL,
    entities  jsonb NOT NULL,
    meta      jsonb NOT NULL,
    hash      text NOT NULL,
    embedding vector({dim}) NOT NULL,
    uploaded  boolean NOT NULL,       -- copied by adopt(): sync() leaves it alone
    words     tsvector GENERATED ALWAYS AS (to_tsvector('english',
              regexp_replace(title || ' ' || text, '[^A-Za-z0-9]+', ' ', 'g'))) STORED
);
CREATE INDEX IF NOT EXISTS {table}_vector ON {table} USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS {table}_words ON {table} USING gin (words);
"""
UPSERT = """
INSERT INTO {table} AS held (id, source, title, text, entities, meta, hash, embedding, uploaded)
VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::vector, %s)
ON CONFLICT (id) DO UPDATE SET source = excluded.source, title = excluded.title, text = excluded.text,
    entities = excluded.entities, meta = excluded.meta, hash = excluded.hash,
    embedding = excluded.embedding, uploaded = excluded.uploaded
WHERE (held.source, held.hash, held.entities, held.meta, held.uploaded)
    IS DISTINCT FROM (excluded.source, excluded.hash, excluded.entities, excluded.meta, excluded.uploaded)
"""


def table_name(name: str, embedder: Embedder) -> str:
    """The table for one index name and one embedding model. The name goes into SQL text, so
    anything but a plain lower-case name is refused."""
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"index name {name!r}: use 1 to 24 of a-z, 0-9 and _, starting with a letter")
    model = f"{embedder.model_id}/{embedder.dim}"
    readable = re.sub(r"[^a-z0-9]+", "_", embedder.model_id.lower())[:16]
    return f"docs_{name}_{readable}_{hashlib.sha256(model.encode()).hexdigest()[:8]}"


def _storable(text: str) -> str:
    """Postgres text cannot hold the NUL character, which some PDFs contain."""
    return text.replace("\x00", " ")


class PostgresDocIndex:
    shared = True                     # its rows outlive this copy of the service (``remote_index``)

    def __init__(self, url: str, name: str, embedder: Embedder) -> None:
        self.url, self.embedder = url, embedder
        self.table = table_name(name, embedder)
        self._lock = threading.RLock()        # for an embedder that cannot tell one call's cost
        with self._connect() as conn:
            if conn.execute("SELECT to_regclass(%s)", (self.table,)).fetchone()[0] is None:
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (SETUP_LOCK,))
                conn.execute(DDL.format(table=self.table, dim=embedder.dim))

    def _connect(self) -> Any:
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        wait = conninfo_to_dict(self.url).get("connect_timeout") or RESUME_SECONDS
        return psycopg.connect(self.url, connect_timeout=int(wait))

    @contextmanager
    def _writer(self) -> Iterator[Any]:
        """One transaction, one writer at a time: committed on success, rolled back on error."""
        with self._connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (self.table,))
            yield conn

    @contextmanager
    def _snapshot(self) -> Iterator[_Rows]:
        """The rows as they are now: every query of one search sees the same version."""
        import psycopg
        with self._connect() as conn:
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            conn.read_only = True
            yield _Rows(conn, self.table)

    def close(self) -> None:
        """Nothing to close: no connection is kept."""

    def drop(self) -> None:
        """Delete this index's table (a test, or a model no longer used)."""
        with self._writer() as conn:
            conn.execute(f"DROP TABLE IF EXISTS {self.table}")

    # --- ingestion ----------------------------------------------------------------------------

    def sync(self, chunks: list[Chunk]) -> dict[str, Any]:
        """Make the index hold exactly ``chunks``, plus the uploaded rows ``adopt`` brought.
        Unchanged text is never re-embedded; a changed stamp is rewritten in place."""
        with self._writer() as conn:
            rows = conn.execute(f"SELECT id, hash, entities::text, meta::text FROM {self.table}"
                                " WHERE NOT uploaded").fetchall()
            plan = plan_sync(chunks, {r[0]: (r[1], r[2], r[3]) for r in rows})
            vectors, stats = embed_plan(plan, self.embedder)
            self._write(conn, [
                (c.id, c.source, _storable(c.title), _storable(c.text), dumps(c.entities), dumps(c.meta),
                 c.hash, vector_text(v), False) for c, v in zip(plan.to_embed, vectors, strict=True)])
            for c in plan.restamped:
                conn.execute(f"UPDATE {self.table} SET entities = %s::jsonb, meta = %s::jsonb WHERE id = %s",
                             (dumps(c.entities), dumps(c.meta), c.id))
            conn.execute(f"DELETE FROM {self.table} WHERE id = ANY(%s)", (plan.gone,))
        return stats

    def _write(self, conn: Any, rows: list[tuple[Any, ...]]) -> None:
        """Adds or replaces rows; a row that is already the same is not written again."""
        if rows:
            with conn.cursor() as cursor:
                cursor.executemany(UPSERT.format(table=self.table), rows)

    def adopt(self, path: str | Path, source: str) -> dict[str, Any]:
        """Make this index hold, for ``source``, exactly the rows of the SQLite index file at
        ``path`` (the upload pipeline writes it). Vectors are copied, nothing is embedded."""
        rows = read_rows(path, source, self.embedder.model_id)
        wanted = [r[0] for r in rows]
        with self._writer() as conn:
            have = dict(conn.execute(f"SELECT id, hash FROM {self.table} WHERE source = %s",
                                     (source,)).fetchall())
            clash = conn.execute(f"SELECT id FROM {self.table} WHERE source <> %s AND id = ANY(%s) LIMIT 5",
                                 (source, wanted)).fetchall()
            if clash:
                raise ValueError(f"chunk ids already used by another source: {[r[0] for r in clash]}")
            self._write(conn, [
                (chunk_id, source, _storable(title), _storable(text), entities, meta, text_hash,
                 vector_text(vector_of(blob)), True)
                for chunk_id, source, title, text, entities, text_hash, blob, meta in rows])
            gone = sorted(set(have) - set(wanted))
            conn.execute(f"DELETE FROM {self.table} WHERE id = ANY(%s)", (gone,))
        return {"source": source, "rows": len(rows), "deleted": len(gone),
                "added": sum(1 for r in rows if r[0] not in have),
                "changed": sum(1 for r in rows if r[0] in have and have[r[0]] != r[5])}

    def drop_source(self, source: str) -> int:
        """Remove every row of ``source``. Returns how many there were."""
        with self._writer() as conn:
            return conn.execute(f"DELETE FROM {self.table} WHERE source = %s", (source,)).rowcount

    # --- reading ------------------------------------------------------------------------------

    def chunks(self) -> list[Chunk]:
        with self._snapshot() as rows:
            return rows.chunks()

    def keyword(self, question: str) -> list[str]:
        """Keyword search over every row, with no reader filter: for tests and measurements."""
        with self._snapshot() as rows:
            return rows.keyword(question, rows.condition())

    def vector(self, qvec: list[float]) -> list[tuple[str, float]]:
        """Vector search over every row, with no reader filter: for tests and measurements."""
        with self._snapshot() as rows:
            return rows.vector(qvec, rows.condition())

    def retrieve(self, question: str, k: int = 5, scope: SearchScope | None = None,
                 extra_queries: list[str] | None = None) -> Retrieval:
        """The same call and the same rules as ``DocIndex.retrieve`` (``doc_search.retrieve``)."""
        with self._snapshot() as rows:
            return retrieve(rows, lambda queries: embed_queries(self.embedder, queries, self._lock),
                            all_queries(question, extra_queries), k, scope or SearchScope())


# --- one search ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Condition:
    """The rows a search may rank: SQL for the WHERE clause, its values, and how many rows it
    leaves (counted up to ``EXACT_ROWS`` + 1, enough to choose exact or HNSW)."""
    sql: str
    values: dict[str, Any]
    count: int


def _scope_sql(scope: SearchScope) -> tuple[str, dict[str, Any]]:
    """``scope`` as SQL: the same rules as ``doc_search.can_read`` and ``DocIndex._allowed``."""
    parts = ["(coalesce(meta->'readers', 'null') = 'null' OR meta->'readers' ?| %(readers)s)"]
    values: dict[str, Any] = {"readers": sorted({EVERYONE} | set(scope.readers or ()))}
    if scope.only is not None:
        parts.append("id = ANY(%(only)s)")
        values["only"] = sorted(scope.only)
    about = []
    for i, (column, wanted) in enumerate((scope.entities or {}).items()):
        about.append(f"entities->>%(column{i})s::text = ANY(%(wanted{i})s)"
                     f" OR meta->'mentions'->%(column{i})s::text ?| %(wanted{i})s")
        values |= {f"column{i}": column, f"wanted{i}": list(wanted)}
    if about:
        parts.append(f"({' OR '.join(about)})")
    return " AND ".join(parts), values


class _Rows:
    """One table in one read-only transaction: what ``doc_search.retrieve`` searches."""

    def __init__(self, conn: Any, table: str) -> None:
        self.conn, self.table = conn, table

    def condition(self, sql: str = "TRUE", values: dict[str, Any] | None = None) -> _Condition:
        count = self.conn.execute(
            f"SELECT count(*) FROM (SELECT 1 FROM {self.table} WHERE {sql} LIMIT {EXACT_ROWS + 1}) AS seen",
            values or {}).fetchone()[0]
        return _Condition(sql, values or {}, count)

    def allowed(self, scope: SearchScope) -> Allowed:
        rows = self.condition(*_scope_sql(scope))
        return Allowed(rows, nothing=rows.count == 0)

    def keyword(self, question: str, rows: _Condition) -> list[str]:
        words = query_words(question)
        if not words:
            return []
        found = self.conn.execute(
            f"SELECT id FROM {self.table} WHERE words @@ to_tsquery('english', %(words)s) AND ({rows.sql}) "
            f"ORDER BY {RANK}(words, to_tsquery('english', %(words)s)) DESC, id COLLATE \"C\" "
            f"LIMIT {CANDIDATES}", {**rows.values, "words": " | ".join(words)})
        return [r[0] for r in found]

    def vector(self, qvec: list[float], rows: _Condition) -> list[tuple[str, float]]:
        if rows.count > EXACT_ROWS and any(qvec):
            found = self._by_hnsw(qvec, rows)
            if len(found) == CANDIDATES:      # fewer: HNSW stopped at SCAN_ROWS before it had enough
                return found
        return self._exact(qvec, rows)

    def _by_hnsw(self, qvec: list[float], rows: _Condition) -> list[tuple[str, float]]:
        """The approximate index. ``enable_sort`` is off for this one query: Postgres guesses that
        the filter on ``meta`` leaves 1 row in 70, and would read and sort the whole table. The rows
        are already counted, so we know better; the index is the only plan that needs no sort."""
        self.conn.execute("SET LOCAL hnsw.iterative_scan = strict_order; SET LOCAL hnsw.ef_search = 100; "
                          f"SET LOCAL hnsw.max_scan_tuples = {SCAN_ROWS}; SET LOCAL enable_sort = off")
        found = self.conn.execute(
            f"SELECT id, 1 - (embedding <=> %(query)s::vector) FROM {self.table} WHERE {rows.sql} "
            f"ORDER BY embedding <=> %(query)s::vector LIMIT {CANDIDATES}",
            {**rows.values, "query": vector_text(qvec)}).fetchall()
        self.conn.execute("SET LOCAL enable_sort = on")
        return [(chunk_id, float(similarity)) for chunk_id, similarity in found]

    def _exact(self, qvec: list[float], rows: _Condition) -> list[tuple[str, float]]:
        """Every allowed row compared. A zero vector has no direction and its distance is NaN: it
        counts as not similar (1), as in ``embeddings.cosine``. Ordering by that expression, not by
        the bare distance, also keeps Postgres from using the approximate index here."""
        found = self.conn.execute(
            f"SELECT id, 1 - coalesce(nullif(embedding <=> %(query)s::vector, 'NaN'), 1) AS similarity "
            f"FROM {self.table} WHERE {rows.sql} ORDER BY similarity DESC, id COLLATE \"C\" "
            f"LIMIT {CANDIDATES}", {**rows.values, "query": vector_text(qvec)})
        return [(chunk_id, float(similarity)) for chunk_id, similarity in found]

    def load(self, ids: list[str]) -> dict[str, Chunk]:
        return {chunk.id: chunk for chunk in self.chunks("id = ANY(%s)", (ids,))}

    def chunks(self, sql: str = "TRUE", values: tuple[Any, ...] = ()) -> list[Chunk]:
        found = self.conn.execute(f"SELECT id, source, title, text, entities, meta FROM {self.table} "
                                  f"WHERE {sql} ORDER BY id COLLATE \"C\"", values)
        return [Chunk(*row) for row in found]
