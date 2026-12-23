"""Optional semantic layer over the memory entries (local Qdrant), the in-process indexing task and the fused recall.
the knowledge graph is gone; entries and their details are the evidence, FTS5 and the vectors only find them, topic pages
(memory_topics) only navigate. Detail and unfiled conditions filter both lanes and never change a score.

SQLite stays the primary format: everything here can be rebuilt from it. Models are API endpoints registered in the
gateway and are called through its in-process entry, so credentials, logging and switches stay the gateway's.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import threading
import time
from contextlib import nullcontext
from datetime import datetime, timezone

from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.sqlite import insert as upsert

from .errors import HubError, validation_error
from .mcp_manager import conflict
from .memory import RECALL_KEYS, SIMILAR, MemoryStore, capped, header, recall_arguments, typed
from .memory_topics import TopicStore
from .registry import _version
from .store import memory_entries, memory_index_state, memory_retrieval

LOG = logging.getLogger(__name__)
LAYERS = ("semantic",)
# defaults: min_similarity is Mem0's per-lane semantic floor (0.1, mem0/memory/main.py) until the user
# calibrates it on their own data; duplicate_threshold is memory-lancedb-pro's 0.7 on its score 1/(1 + cosine distance),
# i.e. cosine >= 2 - 1/0.7 = 0.57 (smart-extractor.ts SIMILARITY_THRESHOLD, store.ts score).
RANKING = {"keyword_weight": 1.0, "semantic_weight": 0.6, "min_similarity": 0.1, "duplicate_threshold": 0.57, "recency_weight": 0.3,
           "half_life_days": 90, "top_k": 5}
RANGES = {"keyword_weight": (0, 1), "semantic_weight": (0, 1), "min_similarity": (0, 0.9), "duplicate_threshold": (0.5, 0.99),
          "recency_weight": (0, 1), "half_life_days": (7, 3650), "top_k": (1, 20)}
INTEGERS = {"half_life_days", "top_k"}
BATCH, CANDIDATES, RERANK, RRF_K = 32, 50, 20, 60
TEST_TIMEOUT, QUERY_TIMEOUT, INDEX_TIMEOUT, PAUSE, ATTEMPTS = 30.0, 10.0, 60.0, 60.0, 3
RETRY_SECONDS = 3600.0  # entries that failed get another try this often, and at every start


def no_endpoint() -> HubError:
    return HubError("memory_no_endpoint", "Choose an enabled, tested API endpoint.", 422)


def bad_format(detail: str | None = None) -> HubError:
    return HubError("memory_endpoint_format", detail or "The endpoint's request or response format is not supported.", 422)


def layer_off() -> HubError:
    return HubError("memory_layer_off", "This layer is off.", 422)


class Upstream(HubError):
    def __init__(self, status: int | None):
        message = "The API did not answer in time." if status is None else f"The API returned HTTP {status}."
        super().__init__("memory_endpoint_failed", message, 502)
        self.pause = status is None or status == 429 or status >= 500
        self.content = status in (400, 413, 422)  # the endpoint works but refused these texts


def _pauses(exc: BaseException) -> bool:
    if isinstance(exc, Upstream):
        return exc.pause
    return isinstance(exc, HubError) and exc.status_code >= 500


# ----- endpoint formats: read from the shapes of the sample and the reply, no provider assumed -----

def embed_request(sample, texts: list[str]) -> dict:
    """The texts go under the key the sample uses: input (OpenAI-compatible: LM Studio, Ollama, llama.cpp, vLLM, SGLang,
    OpenRouter), text (Cloudflare), texts (vLLM /v2/embed)."""
    if isinstance(sample, dict):
        for key in ("input", "text", "texts"):
            if key in sample:
                return dict(sample, **{key: texts})
    raise bad_format()


def _vectors(body):
    """data (OpenAI-compatible), result.data (Cloudflare), embeddings (Ollama /api/embed; {"float": ...} from vLLM /v2/embed)
    or a bare list (llama.cpp /embeddings); items given as {index, embedding} are put in index order."""
    if isinstance(body, dict):
        result = body.get("result")
        body = (result["data"] if isinstance(result, dict) and "data" in result
                else body.get("data", body.get("embeddings")))
        if isinstance(body, dict):
            body = body.get("float")
    if isinstance(body, list) and body and all(isinstance(item, dict) for item in body):
        items = sorted(body, key=lambda item: item["index"] if type(item.get("index")) is int else 0)
        return [item.get("embedding") for item in items]
    return body


def read_vectors(body, count: int) -> list[list[float]]:
    data = _vectors(body)
    if (not isinstance(data, list) or len(data) != count
            or not all(isinstance(vector, list) and vector and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                                and math.isfinite(x) for x in vector) for vector in data)
            or len({len(vector) for vector in data}) != 1):
        raise bad_format()
    return [[float(x) for x in vector] for vector in data]


def rerank_request(sample, query: str, documents: list[str]) -> dict:
    """The documents go under the key the sample uses: documents (llama.cpp, vLLM, SGLang, OpenRouter), texts (llama.cpp),
    contexts (Cloudflare), as strings or as {"text": ...} like its items."""
    if isinstance(sample, dict) and "query" in sample:
        for key in ("documents", "texts", "contexts"):
            if isinstance(sample.get(key), list):
                objects = bool(sample[key]) and isinstance(sample[key][0], dict)
                return dict(sample, query=query, **{key: [{"text": document} if objects else document for document in documents]})
    raise bad_format()


def read_scores(body, count: int) -> dict[int, float]:
    """Score per document index from results / data (index, relevance_score), result.response (Cloudflare: id, score) or a bare
    list (SGLang, llama.cpp with texts: index, score), in any order; a reply may score only some documents (top_n). None readable is a format error."""
    items = body
    if isinstance(body, dict):
        result = body.get("result")
        items = next((body[key] for key in ("results", "data") if isinstance(body.get(key), list)),
                     result.get("response") if isinstance(result, dict) else None)
    if not isinstance(items, list):
        raise bad_format()
    scores = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        index = item.get("index", item.get("id"))
        score = item.get("relevance_score", item.get("score"))
        if (type(index) is int and 0 <= index < count and isinstance(score, (int, float)) and not isinstance(score, bool)
                and math.isfinite(score)):
            scores[index] = float(score)
    if not scores:
        raise bad_format()
    return dict(sorted(scores.items()))


def _json_or_text(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def entry_text(row: dict) -> str:
    return "\n".join((row["title"], row["scope"], row["approach"], row["outcome"], " ".join(row["tags"]))).strip()


def _default() -> dict:
    return {"semantic": {"enabled": False, "embedding": None, "rerank": None, "dimension": None, "key": None,
                         "last_error": None},
            "ranking": dict(RANKING)}


def _ref(value) -> dict:
    if not isinstance(value, dict) or value.keys() != {"resource_id", "endpoint"} \
            or not all(isinstance(item, str) and item for item in value.values()):
        raise validation_error()
    return dict(value)


def _parse_time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def recency(row: dict, ranking: dict, now: datetime) -> float:
    if row["pinned"] or ranking["recency_weight"] <= 0:
        return 1.0
    times = [stamp for stamp in (_parse_time(row["updated_at"]), _parse_time(row.get("last_used_at"))) if stamp]
    days = max(0.0, (now - max(times)).total_seconds() / 86400) if times else 0.0
    return 1 - ranking["recency_weight"] * (1 - 0.5 ** (days / ranking["half_life_days"]))


class MemoryRetrieval:
    def __init__(self, runtime, memory: MemoryStore, gateway):
        self.runtime, self.memory, self.gateway = runtime, memory, gateway
        self.topics = TopicStore(memory)
        self._lock = threading.Lock()  # the Qdrant client
        self._qdrant = None
        self._wake: asyncio.Event | None = None
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None

    @property
    def store(self):
        return self.memory.store

    # ----- lifecycle -----

    async def open(self) -> None:
        await asyncio.to_thread(self._load)
        self._wake, self._stop = asyncio.Event(), asyncio.Event()
        self._task = asyncio.create_task(self._run())
        self._wake.set()

    async def close(self) -> None:
        if self._task is not None:
            self._stop.set()
            self._wake.set()
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        await asyncio.to_thread(self._close_qdrant)

    def _close_qdrant(self) -> None:
        with self._lock:
            if self._qdrant is not None:
                try:
                    self._qdrant.close()
                finally:
                    self._qdrant = None

    def _log(self, layer: str, count: int, started: float, status: str) -> None:
        try:
            self.runtime.log("memory_index", layer=layer, count=count, status=status,
                             duration_ms=round((time.perf_counter() - started) * 1000, 3))
        except Exception:
            pass

    def changed(self) -> None:
        """Entries were added or edited: let the indexing task look for pending work."""
        if self._wake is not None:
            self._wake.set()

    def _load(self) -> None:
        with self.store.transaction(write=True) as connection:
            if connection.execute(select(memory_retrieval.c.id)).first() is None:
                connection.execute(insert(memory_retrieval).values(id=1, config=_default(), version=1))
            self._retry_failed(connection)
            if not (self.runtime.paths.data / "memory" / "qdrant").exists():
                # A restore or a deleted folder: every vector has to be made again.
                connection.execute(delete(memory_index_state).where(memory_index_state.c.layer == "semantic"))
                return
            semantic_on = self._config(connection)[0]["semantic"]["enabled"]
        if not semantic_on:
            return
        with self._lock:  # the entity vectors of older versions are gone; entry vectors stay
            try:
                client = self._client()
                for collection in client.get_collections().collections:
                    if collection.name.startswith("entities_"):
                        client.delete_collection(collection.name)
            except Exception:
                LOG.warning("old memory entity vectors were not removed")

    @staticmethod
    def _retry_failed(connection) -> None:
        connection.execute(update(memory_index_state).where(memory_index_state.c.status == "failed")
                           .values(status="retry", attempts=ATTEMPTS - 1))

    def _retry(self) -> None:
        with self.store.transaction(write=True) as connection:
            self._retry_failed(connection)

    # ----- configuration -----

    def _config(self, connection) -> tuple[dict, int]:
        row = connection.execute(select(memory_retrieval).where(memory_retrieval.c.id == 1)).mappings().first()
        if row is None:
            return _default(), 1
        config = _default()
        for part in config:
            config[part].update(row["config"].get(part, {}))
        return config, row["version"]

    def snapshot(self) -> dict:
        with self.store.transaction() as connection:
            return self._config(connection)[0]

    def _set_error(self, layer: str, message: str | None) -> None:
        """Status, not configuration: the version stays."""
        with self.store.transaction(write=True) as connection:
            config, _ = self._config(connection)
            if config[layer]["last_error"] != message:
                config[layer]["last_error"] = message
                connection.execute(update(memory_retrieval).where(memory_retrieval.c.id == 1).values(config=config))

    def endpoints(self) -> list[tuple[dict, dict]]:
        return self.gateway.exposed_endpoints()

    def _endpoint(self, ref: dict) -> tuple[dict, dict]:
        for connection, endpoint in self.endpoints():
            if connection["id"] == ref["resource_id"] and endpoint["name"] == ref["endpoint"]:
                return connection, endpoint
        raise no_endpoint()

    @staticmethod
    def _key(connection: dict, endpoint: dict, extra) -> str:
        identity = [connection["id"], connection["base_url"], endpoint["name"], endpoint["method"], endpoint["path"],
                    endpoint["sample"], extra]
        return hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]

    def describe(self) -> dict:
        endpoints = [{"resource_id": connection["id"], "connection": connection["name"], "endpoint": endpoint["name"],
                      "capability": endpoint["capability"], "label": f"{connection['name']} / {endpoint['name']}"}
                     for connection, endpoint in self.endpoints()]
        labels = {(item["resource_id"], item["endpoint"]): item["label"] for item in endpoints}

        def labelled(ref):
            if ref is None:
                return None
            return dict(ref, label=labels.get((ref["resource_id"], ref["endpoint"]), f"{ref['endpoint']} (unavailable)"))

        with self.store.transaction() as connection:
            config, version = self._config(connection)
            counts = {layer: self._counts(connection, layer) if config[layer]["key"] else {"indexed": 0, "pending": 0, "failed": 0}
                      for layer in LAYERS}
        semantic = config["semantic"]
        return {"version": version, "endpoints": endpoints, "keyword": {"enabled": True},
                "semantic": {"enabled": semantic["enabled"], "embedding": labelled(semantic["embedding"]),
                             "rerank": labelled(semantic["rerank"]), "dimension": semantic["dimension"],
                             **counts["semantic"], "last_error": semantic["last_error"]},
                "ranking": config["ranking"]}

    @staticmethod
    def _counts(connection, layer: str) -> dict:
        indexed, failed, total = connection.exec_driver_sql(
            "SELECT COALESCE(SUM(s.status = 'indexed' AND s.content_hash = e.content_hash), 0), "
            "COALESCE(SUM(s.status = 'failed' AND s.content_hash = e.content_hash), 0), COUNT(*) "
            "FROM memory_entries e LEFT JOIN memory_index_state s ON s.entry_id = e.id AND s.layer = ? "
            "WHERE e.suppressed = 0", (layer,)).one()
        return {"indexed": indexed, "pending": total - indexed - failed, "failed": failed}

    def _save(self, expected: int, change, clear: str | None = None) -> None:
        """Apply change(config) as the next version; clear names a layer whose data is dropped first."""
        _version(expected)
        # Clearing holds the lock across the state delete and the collection drop, so a batch being stored waits or sees it.
        with self._lock if clear is not None else nullcontext():
            self._save_locked(expected, change, clear)

    def _save_locked(self, expected: int, change, clear: str | None) -> None:
        with self.store.transaction(write=True) as connection:
            config, version = self._config(connection)
            if version != expected:
                raise conflict()
            old_semantic = config["semantic"]["key"]
            change(config)
            if clear == "semantic":
                connection.execute(delete(memory_index_state).where(memory_index_state.c.layer == "semantic"))
            connection.execute(update(memory_retrieval).where(memory_retrieval.c.id == 1)
                               .values(config=config, version=version + 1))
        if clear is not None and old_semantic:  # a new embedding drops the old collection
            self._drop_collection(old_semantic)

    async def _call(self, ref: dict, arguments: dict, timeout: float):
        try:
            async with asyncio.timeout(timeout):
                status, _, body = await self.gateway.invoke(ref["resource_id"], ref["endpoint"], arguments)
        except TimeoutError:
            raise Upstream(None) from None
        except HubError as exc:
            if exc.code == "endpoint_unavailable":
                raise no_endpoint() from None
            raise
        if not 200 <= status < 300:
            raise Upstream(status)
        if isinstance(body, str):  # the gateway leaves JSON over 1 MiB as text (e.g. 32 vectors of 1536 dimensions)
            body = await asyncio.to_thread(_json_or_text, body)
        return body

    async def set_semantic(self, payload) -> dict:
        if not isinstance(payload, dict) or not payload.keys() <= {"expected_version", "embedding", "rerank"}:
            raise validation_error()
        embedding = _ref(payload.get("embedding"))
        rerank = None if payload.get("rerank") is None else _ref(payload["rerank"])
        connection, endpoint = await asyncio.to_thread(self._endpoint, embedding)
        vectors = read_vectors(await self._call(embedding, embed_request(endpoint["sample"], ["Superme memory test"]),
                                                TEST_TIMEOUT), 1)
        if rerank is not None:
            _, rerank_endpoint = await asyncio.to_thread(self._endpoint, rerank)
            read_scores(await self._call(rerank, rerank_request(rerank_endpoint["sample"], "memory test",
                                                                ["memory test", "unrelated"]), TEST_TIMEOUT), 2)
        dimension = len(vectors[0])
        key = self._key(connection, endpoint, dimension)
        current = await asyncio.to_thread(self.snapshot)

        def change(config):
            config["semantic"].update(enabled=True, embedding=embedding, rerank=rerank, dimension=dimension, key=key,
                                      last_error=None)

        await asyncio.to_thread(self._save, payload.get("expected_version"), change,
                                "semantic" if current["semantic"]["key"] != key else None)
        self.changed()
        return await asyncio.to_thread(self.describe)

    def disable(self, layer: str, expected: int) -> dict:
        if layer not in LAYERS:
            raise HubError("not_found", "Resource not found.", 404)
        self._save(expected, lambda config: config[layer].update(enabled=False))
        return self.describe()

    def reindex(self, layer: str, expected: int) -> dict:
        if layer not in LAYERS:
            raise HubError("not_found", "Resource not found.", 404)
        if not self.snapshot()[layer]["enabled"]:
            raise layer_off()
        self._save(expected, lambda config: config[layer].update(last_error=None), layer)
        return self.describe()

    def set_ranking(self, payload) -> dict:
        if not isinstance(payload, dict) or payload.keys() != {"expected_version", *RANKING}:
            raise validation_error()
        ranking = {}
        for key, (low, high) in RANGES.items():
            value = payload[key]
            if isinstance(value, bool) or not isinstance(value, int if key in INTEGERS else (int, float)) \
                    or not low <= value <= high:
                raise validation_error()
            ranking[key] = value if key in INTEGERS else float(value)
        self._save(payload["expected_version"], lambda config: config.update(ranking=ranking))
        return self.describe()

    # ----- Qdrant (callers hold self._lock) -----

    def _client(self):
        if self._qdrant is None:
            from qdrant_client import QdrantClient  # imported on first use: it is heavy
            path = self.runtime.paths.data / "memory" / "qdrant"
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._qdrant = QdrantClient(path=str(path), force_disable_check_same_thread=True)
        return self._qdrant

    def _collection(self, kind: str, key: str, dimension: int | None = None) -> str | None:
        """The collection name; created when dimension is given, otherwise None when it does not exist."""
        from qdrant_client import models
        name, client = f"{kind}_{key}", self._client()
        if client.collection_exists(name):
            return name
        if dimension is None:
            return None
        client.create_collection(name, vectors_config=models.VectorParams(size=dimension, distance=models.Distance.COSINE))
        return name

    def _drop_collection(self, key: str) -> None:
        client = self._client()
        if client.collection_exists(f"entries_{key}"):
            client.delete_collection(f"entries_{key}")

    def _upsert(self, kind: str, key: str, ids: list[str], vectors: list[list[float]]) -> None:
        from qdrant_client import models
        name = self._collection(kind, key, len(vectors[0]))
        self._client().upsert(name, points=[models.PointStruct(id=item, vector=vector) for item, vector in zip(ids, vectors)])

    def _search(self, key: str, vector: list[float], limit: int, threshold: float, wanted: set[str]) -> list[tuple[str, float]]:
        """The closest entries among `wanted`; entries outside it never use up the limit."""
        name = self._collection("entries", key)
        if name is None or not wanted:
            return []
        count = limit
        while True:
            points = self._client().query_points(name, query=vector, limit=count, score_threshold=threshold).points
            found = [(str(point.id), point.score) for point in points if str(point.id) in wanted]
            if len(found) >= limit or len(points) < count:
                return found[:limit]
            count *= 4

    def forget(self, entry_id: str) -> None:
        """After the user deleted an entry: drop its vector."""
        key = self.snapshot()["semantic"]["key"]
        with self._lock:
            try:
                if key and self._collection("entries", key) is not None:
                    from qdrant_client import models
                    self._client().delete(f"entries_{key}", points_selector=models.PointIdsList(points=[entry_id]))
            except Exception:  # the entry is already gone; a leftover point is filtered out by every search
                LOG.warning("memory vector of a deleted entry was not removed")

    # ----- the indexing task -----

    async def _run(self) -> None:
        retry = time.monotonic() + RETRY_SECONDS
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._wake.wait(), max(0.0, retry - time.monotonic()))
            except TimeoutError:
                retry = time.monotonic() + RETRY_SECONDS
                try:
                    await asyncio.to_thread(self._retry)
                except Exception:
                    LOG.exception("memory indexing retry failed")
            self._wake.clear()
            while not self._stop.is_set():
                try:
                    worked = await self._step()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    LOG.exception("memory indexing step failed")
                    worked = False
                if not worked:
                    break

    def _pending(self, layer: str, limit: int) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.exec_driver_sql(
                "SELECT e.* FROM memory_entries e LEFT JOIN memory_index_state s ON s.entry_id = e.id AND s.layer = ? "
                "WHERE e.suppressed = 0 AND (s.entry_id IS NULL OR s.content_hash != e.content_hash OR s.status = 'retry') "
                "ORDER BY e.updated_at DESC LIMIT ?", (layer, limit)).mappings().all()
        return [typed(row) for row in rows]

    def _mark(self, layer: str, rows: list[dict], error: str | None = None, key: str | None = None) -> None:
        """key: the layer configuration the work was done for; when it changed meanwhile, nothing is marked."""
        with self.store.transaction(write=True) as connection:
            if key is not None and self._config(connection)[0][layer]["key"] != key:
                return
            self._mark_rows(connection, layer, rows, error)

    @staticmethod
    def _mark_rows(connection, layer: str, rows: list[dict], error: str | None) -> None:
        present = set(connection.execute(select(memory_entries.c.id).where(
            memory_entries.c.id.in_([row["id"] for row in rows]))).scalars())
        for row in rows:
            if row["id"] not in present:
                continue
            state = {"status": "indexed", "attempts": 0, "error": None}
            if error is not None:
                old = connection.execute(select(memory_index_state).where(
                    memory_index_state.c.entry_id == row["id"], memory_index_state.c.layer == layer)).mappings().first()
                attempts = (old["attempts"] if old and old["content_hash"] == row["content_hash"] else 0) + 1
                state = {"status": "failed" if attempts >= ATTEMPTS else "retry", "attempts": attempts, "error": error[:200]}
            statement = upsert(memory_index_state).values(entry_id=row["id"], layer=layer,
                                                          content_hash=row["content_hash"], **state)
            connection.execute(statement.on_conflict_do_update(index_elements=["entry_id", "layer"],
                                                               set_=dict(content_hash=row["content_hash"], **state)))

    async def _failed(self, layer: str, rows: list[dict], exc: BaseException, started: float) -> None:
        message = exc.message if isinstance(exc, HubError) else "Indexing failed."
        await asyncio.to_thread(self._log, layer, len(rows), started, "failed")
        if not isinstance(exc, HubError):
            LOG.warning("memory %s indexing failed: %s", layer, type(exc).__name__)
        if rows:
            await asyncio.to_thread(self._mark, layer, rows, message)
        await asyncio.to_thread(self._set_error, layer, message)
        if _pauses(exc) or isinstance(exc, TimeoutError):
            try:
                await asyncio.wait_for(self._stop.wait(), PAUSE)
            except TimeoutError:
                pass

    async def _step(self) -> bool:
        semantic = (await asyncio.to_thread(self.snapshot))["semantic"]
        if semantic["enabled"]:
            rows = await asyncio.to_thread(self._pending, "semantic", BATCH)
            if rows:
                await self._embed_entries(semantic, rows)
                return True
        return False

    async def _embed(self, semantic: dict, texts: list[str], timeout: float) -> list[list[float]]:
        connection, endpoint = await asyncio.to_thread(self._endpoint, semantic["embedding"])
        if self._key(connection, endpoint, semantic["dimension"]) != semantic["key"]:
            raise HubError("memory_endpoint_changed", "The embedding endpoint changed; turn Semantic search off and on again.", 409)
        vectors = read_vectors(await self._call(semantic["embedding"], embed_request(endpoint["sample"], texts), timeout),
                               len(texts))
        if len(vectors[0]) != semantic["dimension"]:
            raise bad_format()
        return vectors

    async def _embed_entries(self, semantic: dict, rows: list[dict]) -> None:
        started = time.perf_counter()
        try:
            vectors = await self._embed(semantic, [entry_text(row) for row in rows], INDEX_TIMEOUT)
        except Exception as exc:
            if len(rows) > 1 and (getattr(exc, "content", False) or getattr(exc, "code", None) == "memory_endpoint_format"):
                half = len(rows) // 2  # one text it does not take must not keep the others out of the index
                await self._embed_entries(semantic, rows[:half])
                await self._embed_entries(semantic, rows[half:])
                return
            await self._failed("semantic", rows, exc, started)
            return
        try:
            await asyncio.to_thread(self._store_vectors, semantic["key"], rows, vectors, started)
        except Exception as exc:
            await self._failed("semantic", rows, exc, started)

    def _store_vectors(self, key: str, rows: list[dict], vectors: list[list[float]], started: float | None = None) -> None:
        with self._lock:  # Reindex and model switches clear under the same lock
            if self.snapshot()["semantic"]["key"] != key:
                return
            self._upsert("entries", key, [row["id"] for row in rows], vectors)
            self._mark("semantic", rows, key=key)
        self._set_error("semantic", None)
        if started is not None:
            self._log("semantic", len(rows), started, "indexed")

    # ----- agent tools -----

    async def _query_vector(self, semantic: dict, text: str) -> list[float] | None:
        try:
            return (await self._embed(semantic, [text], QUERY_TIMEOUT))[0]
        except Exception:
            return None

    def _closest(self, key: str, vector: list[float], limit: int, threshold: float, wanted: set[str]) -> list[tuple[str, float]] | None:
        """None when the index cannot be read: recall goes on with keywords."""
        try:
            with self._lock:
                return self._search(key, vector, limit, threshold, wanted)
        except Exception as exc:
            LOG.warning("memory semantic search failed: %s", type(exc).__name__)
            return None

    def _near(self, key: str, vector: list[float], threshold: float) -> list[tuple[str, float]]:
        return self._closest(key, vector, SIMILAR, threshold, self.memory.matching_ids()) or []

    async def remember(self, arguments, client: str | None) -> dict:
        fields, allow_similar, early = await asyncio.to_thread(self.memory.remember_check, arguments)
        if early is not None:
            return early
        config = await asyncio.to_thread(self.snapshot)
        semantic = config["semantic"]
        vector, near = None, []
        if semantic["enabled"]:
            vector = await self._query_vector(semantic, entry_text(fields))
            if vector is not None:  # meaning candidates are shown even when the agent already decided to create
                near = await asyncio.to_thread(self._near, semantic["key"], vector, config["ranking"]["duplicate_threshold"])
        result = await asyncio.to_thread(self.memory.remember, fields, allow_similar, client, near)
        if result["status"] == "created":
            if vector is not None:
                row = await asyncio.to_thread(self.memory.get, result["entry"]["id"])
                try:
                    await asyncio.to_thread(self._store_vectors, semantic["key"], [row], [vector])
                except Exception as exc:  # the entry is saved; the indexing task makes its vector
                    LOG.warning("memory vector was not stored: %s", type(exc).__name__)
            self.changed()
        return result

    async def update(self, arguments, client: str | None) -> dict:
        result, content_changed = await asyncio.to_thread(self.memory.update_tool, arguments, client)
        if content_changed:
            self.changed()
        return result

    async def recall(self, arguments) -> dict:
        """id: one full entry; topic: one topic page; no condition: the topic index; otherwise the fused search."""
        if isinstance(arguments, dict) and arguments.get("id") is not None:
            if not arguments.keys() <= RECALL_KEYS:
                raise validation_error()
            return await asyncio.to_thread(self.memory.read_tool, arguments["id"])
        if isinstance(arguments, dict) and arguments.get("topic") is not None:
            if arguments.keys() - {"topic"}:
                raise validation_error()
            return await asyncio.to_thread(self.topics.page, arguments["topic"])
        args = recall_arguments(arguments)
        if not args["searching"]:
            return await asyncio.to_thread(self.topics.index)
        found = await self._search_entries(args)
        headers = []
        for item in found["ordered"][:found["limit"]]:
            head = dict(header(found["rows"][item]), matched=[lane for lane in ("keyword", "partial", "semantic") if lane in found["lanes"].get(item, {})])
            if args["detail"] is not None:  # the evidence of the match: only the details that satisfy the filter
                head["details"] = found["details"].get(item, [])
            headers.append(head)
        entries, more = capped(headers)
        return {"entries": entries, "semantic": found["semantic"], **({"more": more} if more else {})}

    async def explain(self, payload) -> dict:
        """Debugging only (scripts/memory-explain.sh): how recall ranks entries for a question."""
        if not isinstance(payload, dict) or not payload.get("query"):
            raise validation_error()
        found = await self._search_entries(recall_arguments({key: value for key, value in payload.items() if value is not None}))
        items = []
        for item in found["ordered"][:found["limit"]]:
            lanes = found["lanes"].get(item, {})
            items.append({"id": item, "title": found["rows"][item]["title"], "scope": found["rows"][item]["scope"],
                          "final": found["final"].get(item), "fused": found["fused"].get(item),
                          "recency": found["recency"].get(item), "keyword": lanes.get("keyword") or lanes.get("partial"),
                          "semantic": lanes.get("semantic"), "rerank": found["rerank"].get(item) if found["rerank"] else None})
        return {"semantic": found["semantic"], "rerank": bool(found["rerank"]), "items": items}

    def _allowed(self, args: dict) -> tuple[set[str] | None, dict[str, list[dict]]]:
        """The ids the detail and unfiled conditions leave (None: no such condition) and each entry's matching details."""
        allowed, details = None, {}
        if args["detail"] is not None:
            details = self.memory.matching_details(args["detail"])
            allowed = set(details)
        if args["unfiled"]:
            unfiled = self.memory.unfiled_ids()
            allowed = unfiled if allowed is None else allowed & unfiled
        return allowed, details

    async def _search_entries(self, args: dict) -> dict:
        config = await asyncio.to_thread(self.snapshot)
        semantic, ranking = config["semantic"], config["ranking"]
        query = args["query"]
        vector = await self._query_vector(semantic, query) if query and semantic["enabled"] else None
        allowed, details = await asyncio.to_thread(self._allowed, args)
        found = await asyncio.to_thread(self._candidates, args, config, vector, args["limit"] or ranking["top_k"], allowed)
        found.update(limit=args["limit"] or ranking["top_k"], rerank={}, details=details)
        if query and semantic["enabled"] and semantic["rerank"] and len(found["ordered"]) > 1:
            head, scores = await self._rerank(semantic["rerank"], query, found["ordered"][:RERANK], found["rows"])
            found["ordered"] = head + found["ordered"][RERANK:]
            found["rerank"] = scores
        return found

    async def _rerank(self, ref: dict, query: str, ids: list[str], rows: dict) -> tuple[list[str], dict[str, float]]:
        documents = [f"{rows[item]['title']}\n{rows[item]['approach']}\n{rows[item]['outcome']}"[:2000] for item in ids]
        try:
            _, endpoint = await asyncio.to_thread(self._endpoint, ref)
            scores = read_scores(await self._call(ref, rerank_request(endpoint["sample"], query, documents), QUERY_TIMEOUT),
                                 len(ids))
        except Exception:
            return ids, {}
        scored = {ids[index]: score for index, score in scores.items()}  # documents the reply left out keep their fused order after these
        return sorted(scored, key=lambda item: -scored[item]) + [item for item in ids if item not in scored], scored

    def _candidates(self, args: dict, config: dict, vector, limit: int, allowed: set[str] | None) -> dict:
        """Weighted reciprocal rank fusion of the keyword and semantic lanes, times the recency factor; `allowed` filters both."""
        query, ranking = args["query"], config["ranking"]
        keyword = self.memory.recall(query=query, scope=args["scope"], tags=args["tags"],
                                     limit=CANDIDATES if query else limit, allowed=allowed)
        rows = {row["id"]: row for row in keyword}
        found = {"rows": rows, "lanes": {}, "fused": {}, "recency": {}, "final": {}, "semantic": False}
        if not query:  # filters only: newest first
            found["ordered"] = [row["id"] for row in keyword]
            return found
        lanes: dict[str, list[tuple[str, float | None]]] = {"keyword": [(row["id"], None) for row in keyword]}
        if vector is not None:
            wanted = self.memory.matching_ids(args["scope"], args["tags"], allowed)
            close = self._closest(config["semantic"]["key"], vector, CANDIDATES, ranking["min_similarity"], wanted)
            if close is not None:
                found["semantic"], lanes["semantic"] = True, close
        rows.update(self.memory.rows([item for item, _ in lanes.get("semantic", []) if item not in rows]))
        if not rows:  # no entry has every word and none is close in meaning: entries with some of the words
            partial = self.memory.recall(query=query, scope=args["scope"], tags=args["tags"], limit=CANDIDATES, allowed=allowed,
                                         operator="OR")
            rows.update({row["id"]: row for row in partial})
            lanes = {"partial": [(row["id"], None) for row in partial]}
        weights = {"keyword": ranking["keyword_weight"], "partial": ranking["keyword_weight"], "semantic": ranking["semantic_weight"]}
        now = datetime.now(timezone.utc)
        for lane, pairs in lanes.items():
            for rank, (item, value) in enumerate(pair for pair in pairs if pair[0] in rows):
                found["fused"][item] = found["fused"].get(item, 0.0) + weights[lane] / (RRF_K + rank + 1)
                detail = {"rank": rank + 1}
                if lane == "semantic":
                    detail["similarity"] = value
                found["lanes"].setdefault(item, {})[lane] = detail
        for item, score in found["fused"].items():
            found["recency"][item] = recency(rows[item], ranking, now)
            found["final"][item] = score * found["recency"][item]
        found["ordered"] = sorted(found["final"], key=lambda item: -found["final"][item])
        return found
