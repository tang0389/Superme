"""P11 optional retrieval layers over the memory entries: semantic search (local Qdrant) and a knowledge graph
(entities and relationships extracted by an LLM, held in NetworkX); the in-process indexing task; the fused recall.

SQLite stays the primary format: everything here can be rebuilt from it. Models are API endpoints registered in the
gateway and are called through its in-process entry, so credentials, logging and switches stay the gateway's.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time
import unicodedata
from contextlib import nullcontext
from datetime import datetime, timezone
from uuid import uuid4

import networkx as nx
from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.sqlite import insert as upsert

from .errors import HubError, validation_error
from .mcp_manager import conflict
from .memory import _CJK, SIMILAR, MemoryStore, capped, header, recall_arguments, same_scope, typed
from .memory_rules import fuzzy_matches, generic, shingle_index
from .registry import _version
from .store import (memory_entities, memory_entries, memory_index_state, memory_mentions, memory_relationships,
                    memory_retrieval)

LOG = logging.getLogger(__name__)
LAYERS = ("semantic", "graph")
# P12 defaults (user 2026-11-06): min_similarity is Mem0's per-lane semantic floor (0.1, mem0/memory/main.py) until the user
# calibrates it on their own data; duplicate_threshold is memory-lancedb-pro's 0.7 on its score 1/(1 + cosine distance),
# i.e. cosine >= 2 - 1/0.7 = 0.57 (smart-extractor.ts SIMILARITY_THRESHOLD, store.ts score).
RANKING = {"keyword_weight": 1.0, "semantic_weight": 0.6, "graph_weight": 0.3, "min_similarity": 0.1, "max_depth": 2,
           "entity_threshold": 0.75, "duplicate_threshold": 0.57, "recency_weight": 0.3, "half_life_days": 90, "top_k": 5}
RANGES = {"keyword_weight": (0, 1), "semantic_weight": (0, 1), "graph_weight": (0, 1), "min_similarity": (0, 0.9), "max_depth": (1, 2),
          "entity_threshold": (0.5, 0.99), "duplicate_threshold": (0.5, 0.99), "recency_weight": (0, 1),
          "half_life_days": (7, 3650), "top_k": (1, 20)}
INTEGERS = {"max_depth", "half_life_days", "top_k"}
BATCH, CANDIDATES, RERANK, RRF_K, SEEDS = 32, 50, 20, 60, 5
TEST_TIMEOUT, QUERY_TIMEOUT, KEYWORDS_TIMEOUT, INDEX_TIMEOUT, PAUSE, ATTEMPTS = 30.0, 10.0, 5.0, 60.0, 60.0, 3
ENTITY_TYPES = ("tool", "library", "language", "project", "concept", "error", "method", "data", "other")
NAMED_TYPES = frozenset({"tool", "library", "language", "project"})
RELATIONSHIP_TYPES = ("uses", "fixes", "causes", "depends_on", "part_of", "alternative_to", "conflicts_with", "related_to")
MAX_ENTITIES, MAX_ALIASES, MAX_RELATIONSHIPS, MAX_NAME, ALIASES_KEPT = 20, 5, 30, 80, 20
KNOWN, KNOWN_SIMILARITY = 15, 0.6  # P12: Graphiti nominates at most 15 existing entities with cosine >= 0.6

EXTRACT_PROMPT = (
    "You build a knowledge graph from one research or software-development experience note. Return only a JSON object: "
    '{"entities": [{"name": str, "type": str, "aliases": [str]}], "relationships": [{"source": str, "type": str, '
    '"target": str}]}. Entities are the specific tools, libraries, languages, projects, concepts, errors, methods or '
    f"data sets the note explicitly names; at most {MAX_ENTITIES}. type is one of: {', '.join(ENTITY_TYPES)}. "
    "Do not extract pronouns, abstract concepts, generic nouns or dates; when in doubt, do not extract. "
    f"aliases are other spellings of the same thing or its name in another language; at most {MAX_ALIASES}. When an "
    "entity is the same thing as one in KNOWN ENTITIES, use exactly that name. Relationships connect two of your "
    f"entity names; type is one of: {', '.join(RELATIONSHIP_TYPES)}; at most {MAX_RELATIONSHIPS}. No other text.")
KEYWORDS_PROMPT = (
    "List the specific tools, libraries, languages, projects, concepts, errors or methods named in the question. "
    'Return only a JSON object: {"entities": [str]} with at most 10 names. No other text.')
TEST_NOTE = ("Title: Format Python with Ruff\nScope: general\nTags: python\n"
             "Approach: Ran ruff format through pre-commit instead of Black.\nOutcome: Same style, much faster.")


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


def _pauses(exc: BaseException) -> bool:
    if isinstance(exc, Upstream):
        return exc.pause
    return isinstance(exc, HubError) and exc.status_code >= 500


# ----- endpoint formats (Cloudflare Workers AI and OpenAI-compatible) -----

def embed_request(sample, texts: list[str]) -> dict:
    if isinstance(sample, dict):
        for key in ("text", "input"):
            if key in sample:
                return dict(sample, **{key: texts})
    raise bad_format()


def read_vectors(body, count: int) -> list[list[float]]:
    data = None
    if isinstance(body, dict):
        result = body.get("result")
        if isinstance(result, dict) and isinstance(result.get("data"), list):
            data = result["data"]
        elif isinstance(body.get("data"), list) and all(isinstance(item, dict) for item in body["data"]):
            items = sorted(body["data"], key=lambda item: item["index"] if type(item.get("index")) is int else 0)
            data = [item.get("embedding") for item in items]
    if (not isinstance(data, list) or len(data) != count
            or not all(isinstance(vector, list) and vector and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                                for x in vector) for vector in data)
            or len({len(vector) for vector in data}) != 1):
        raise bad_format()
    return [[float(x) for x in vector] for vector in data]


def rerank_request(sample, query: str, documents: list[str]) -> dict:
    if isinstance(sample, dict) and "query" in sample and "contexts" in sample:
        return dict(sample, query=query, contexts=[{"text": document} for document in documents])
    raise bad_format()


def read_scores(body, count: int) -> list[float]:
    result = body.get("result") if isinstance(body, dict) else None
    items = result.get("response") if isinstance(result, dict) else None
    if not isinstance(items, list):
        raise bad_format()
    scores = [float("-inf")] * count
    for item in items:
        if (isinstance(item, dict) and type(item.get("id")) is int and 0 <= item["id"] < count
                and isinstance(item.get("score"), (int, float)) and not isinstance(item["score"], bool)):
            scores[item["id"]] = float(item["score"])
    return scores


def generate_request(sample, system: str, user: str) -> dict:
    if isinstance(sample, dict) and isinstance(sample.get("messages"), list):
        request = {key: value for key, value in sample.items() if key not in ("messages", "response_format")}
        request["messages"] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return request
    raise bad_format()


def read_generated(body) -> str | dict:
    if isinstance(body, dict):
        result = body.get("result")
        if isinstance(result, dict) and isinstance(result.get("response"), (str, dict)):
            return result["response"]
        # OpenAI-compatible, also inside Cloudflare's result envelope (chat.completion models)
        choices = result.get("choices") if isinstance(result, dict) and "choices" in result else body.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message")
            if isinstance(message, dict) and isinstance(message.get("content"), str) and message["content"].strip():
                return message["content"]
            if isinstance(message, dict):  # e.g. a reasoning model spent max_tokens before answering
                raise bad_format("The model's reply had no text; raise max_tokens in the sample request.")
    raise bad_format()


def json_object(value, key: str = "entities") -> dict:
    """The last JSON object in a reply that has a `key` list: a model that thinks aloud may write drafts or other JSON
    first, and its final answer comes last."""
    if isinstance(value, dict) and isinstance(value.get(key), list):
        return value
    decoder = json.JSONDecoder()
    text = value[:20000] if isinstance(value, str) else ""
    answer = None
    for index, char in enumerate(text):
        if char == "{":
            try:
                found, _ = decoder.raw_decode(text, index)
            except ValueError:
                continue
            if isinstance(found, dict) and isinstance(found.get(key), list):
                answer = found
    if answer is None:
        raise bad_format(f'The model\'s reply had no JSON object with an "{key}" list.')
    return answer


def _json_or_text(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def norm(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _name(value) -> str | None:
    if isinstance(value, str) and norm(value) and len(value.strip()) <= MAX_NAME:
        try:
            value.encode("utf-8")  # a lone surrogate cannot be stored
        except UnicodeEncodeError:
            return None
        return value.strip()
    return None


def parse_graph(value) -> tuple[list[dict], list[tuple[str, str, str]]]:
    data = json_object(value)
    entities: list[dict] = []
    for item in data["entities"]:
        name = _name(item.get("name")) if isinstance(item, dict) else None
        if name is None:  # not an object with a usable name: skip it, keep the rest of the reply
            continue
        kind = item.get("type") if item.get("type") in ENTITY_TYPES else "other"
        if generic(name) and kind not in NAMED_TYPES:  # P12: stop words (spaCy, GraphRAG), short numbers
            continue  # (LightRAG); a typed tool / library / language / project such as Go or make is kept (user 2026-11-06)
        aliases = [alias for alias in map(_name, item.get("aliases") if isinstance(item.get("aliases"), list) else [])
                   if alias is not None and not generic(alias)][:MAX_ALIASES]
        entities.append({"name": name, "type": kind, "aliases": aliases})
        if len(entities) == MAX_ENTITIES:
            break
    known = {norm(name) for entity in entities for name in (entity["name"], *entity["aliases"])}
    relationships: list[tuple[str, str, str]] = []
    for item in data.get("relationships") if isinstance(data.get("relationships"), list) else []:
        if not isinstance(item, dict):
            continue
        source, target = _name(item.get("source")), _name(item.get("target"))
        if source and target and norm(source) in known and norm(target) in known and norm(source) != norm(target):
            kind = item.get("type") if item.get("type") in RELATIONSHIP_TYPES else "related_to"
            relationships.append((source, kind, target))
            if len(relationships) == MAX_RELATIONSHIPS:
                break
    return entities, relationships


def mentioned(name: str, text: str) -> bool:
    """Whether a normalized entity name occurs in normalized text (whole words for non-CJK names)."""
    if len(name) < 2:
        return False
    if re.search(_CJK, name):
        return name in text
    return re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text) is not None


def entry_text(row: dict) -> str:
    return "\n".join((row["title"], row["scope"], row["approach"], row["outcome"], " ".join(row["tags"]))).strip()


def _note(row: dict, known: list[str]) -> str:
    return (f"KNOWN ENTITIES: {', '.join(known) or '(none)'}\n\nNOTE:\nTitle: {row['title']}\nScope: {row['scope']}\n"
            f"Tags: {', '.join(row['tags'])}\nApproach: {row['approach']}\nOutcome: {row['outcome']}")


def _default() -> dict:
    return {"semantic": {"enabled": False, "embedding": None, "rerank": None, "dimension": None, "key": None,
                         "last_error": None},
            "graph": {"enabled": False, "model": None, "query_keywords": False, "key": None, "last_error": None},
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
        self._lock = threading.Lock()  # the Qdrant client and the in-memory graph
        self._qdrant = None
        self._graph = nx.MultiDiGraph()  # nodes "entity:<id>" and "entry:<id>"
        self._links = nx.Graph()  # entity ids joined by any relationship, for hop distances
        self._names: dict[str, str] = {}  # normalized name or alias -> entity id
        self._entities: dict[str, dict] = {}
        self._entity_failures: dict[str, int] = {}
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
            if not (self.runtime.paths.data / "memory" / "qdrant").exists():
                # A restore or a deleted folder: every vector has to be made again.
                connection.execute(delete(memory_index_state).where(memory_index_state.c.layer == "semantic"))
                connection.execute(update(memory_entities).values(embedded=False))
        with self._lock:
            self._reload_graph()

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
            entities = connection.exec_driver_sql("SELECT COUNT(*) FROM memory_entities").scalar_one()
            relationships = connection.exec_driver_sql("SELECT COUNT(*) FROM memory_relationships").scalar_one()
        semantic, graph = config["semantic"], config["graph"]
        return {"version": version, "endpoints": endpoints, "keyword": {"enabled": True},
                "semantic": {"enabled": semantic["enabled"], "embedding": labelled(semantic["embedding"]),
                             "rerank": labelled(semantic["rerank"]), "dimension": semantic["dimension"],
                             **counts["semantic"], "last_error": semantic["last_error"]},
                "graph": {"enabled": graph["enabled"], "model": labelled(graph["model"]),
                          "query_keywords": graph["query_keywords"], **counts["graph"], "entities": entities,
                          "relationships": relationships, "last_error": graph["last_error"]},
                "ranking": config["ranking"]}

    @staticmethod
    def _counts(connection, layer: str) -> dict:
        indexed, failed, total = connection.exec_driver_sql(
            "SELECT COALESCE(SUM(s.status = 'indexed' AND s.content_hash = e.content_hash), 0), "
            "COALESCE(SUM(s.status = 'failed' AND s.content_hash = e.content_hash), 0), COUNT(*) "
            "FROM memory_entries e LEFT JOIN memory_index_state s ON s.entry_id = e.id AND s.layer = ?", (layer,)).one()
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
                connection.execute(update(memory_entities).values(embedded=False))
            elif clear == "graph":
                connection.execute(delete(memory_index_state).where(memory_index_state.c.layer == "graph"))
                for table in (memory_relationships, memory_mentions, memory_entities):
                    connection.execute(delete(table))
            connection.execute(update(memory_retrieval).where(memory_retrieval.c.id == 1)
                               .values(config=config, version=version + 1))
        if clear is not None:
            if old_semantic:  # a new embedding drops both collections; a new graph drops the entity vectors
                self._drop_collections(old_semantic if clear == "semantic" else None, old_semantic)
            if clear == "graph":
                self._reload_graph()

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
        self._entity_failures.clear()
        self.changed()
        return await asyncio.to_thread(self.describe)

    async def set_graph(self, payload) -> dict:
        if not isinstance(payload, dict) or not payload.keys() <= {"expected_version", "model", "query_keywords"}:
            raise validation_error()
        model = _ref(payload.get("model"))
        query_keywords = payload.get("query_keywords", False)
        if type(query_keywords) is not bool:
            raise validation_error()
        connection, endpoint = await asyncio.to_thread(self._endpoint, model)
        body = await self._call(model, generate_request(endpoint["sample"], EXTRACT_PROMPT, _note_text_test()), TEST_TIMEOUT)
        await asyncio.to_thread(lambda: parse_graph(read_generated(body)))
        key = self._key(connection, endpoint, "graph")
        current = await asyncio.to_thread(self.snapshot)

        def change(config):
            config["graph"].update(enabled=True, model=model, query_keywords=query_keywords, key=key, last_error=None)

        await asyncio.to_thread(self._save, payload.get("expected_version"), change,
                                "graph" if current["graph"]["key"] != key else None)
        self._entity_failures.clear()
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
        self._entity_failures.clear()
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

    def _drop_collections(self, entries_of: str | None, entities_of: str | None) -> None:
        client = self._client()
        for name in ([f"entries_{entries_of}"] if entries_of else []) + ([f"entities_{entities_of}"] if entities_of else []):
            if client.collection_exists(name):
                client.delete_collection(name)

    def _upsert(self, kind: str, key: str, ids: list[str], vectors: list[list[float]]) -> None:
        from qdrant_client import models
        name = self._collection(kind, key, len(vectors[0]))
        self._client().upsert(name, points=[models.PointStruct(id=item, vector=vector) for item, vector in zip(ids, vectors)])

    def _search(self, kind: str, key: str, vector: list[float], limit: int, threshold: float | None = None) -> list[tuple[str, float]]:
        name = self._collection(kind, key)
        if name is None:
            return []
        points = self._client().query_points(name, query=vector, limit=limit, score_threshold=threshold).points
        return [(str(point.id), point.score) for point in points]

    def forget(self, entry_id: str) -> None:
        """After the user deleted an entry: drop its vector and its place in the graph."""
        key = self.snapshot()["semantic"]["key"]
        with self._lock:
            self._reload_graph()
            try:
                if key and self._collection("entries", key) is not None:
                    from qdrant_client import models
                    self._client().delete(f"entries_{key}", points_selector=models.PointIdsList(points=[entry_id]))
            except Exception:  # the entry is already gone; a leftover point is filtered out by every search
                LOG.warning("memory vector of a deleted entry was not removed")

    # ----- the graph (callers hold self._lock) -----

    def _reload_graph(self) -> None:
        graph = nx.MultiDiGraph()
        names: dict[str, str] = {}
        entities: dict[str, dict] = {}
        with self.store.transaction() as connection:
            rows = list(connection.execute(select(memory_entities)).mappings())
            for row in rows:
                entities[row["id"]] = {"name": row["name"], "type": row["type"], "aliases": list(row["aliases"])}
                graph.add_node("entity:" + row["id"])
                if not generic(row["name"]):  # P12: generic words never seed a search
                    names.setdefault(norm(row["name"]), row["id"])
            for row in rows:  # P12: an alias never takes over another entity's name as a search start
                for alias in row["aliases"]:
                    if not generic(alias):
                        names.setdefault(norm(alias), row["id"])
            for entry_id, entity_id in connection.execute(select(memory_mentions.c.entry_id, memory_mentions.c.entity_id)):
                graph.add_edge("entry:" + entry_id, "entity:" + entity_id, key="mentions")
            for row in connection.execute(select(memory_relationships)).mappings():
                graph.add_edge("entity:" + row["source_id"], "entity:" + row["target_id"], key=f"{row['type']}:{row['entry_id']}")
        self._graph, self._names, self._entities = graph, names, entities
        self._links = nx.Graph(graph.subgraph(node for node in graph if node.startswith("entity:")))

    def _seeds(self, query: str, keywords: list[str]) -> set[str]:
        text = norm(query)
        seeds = {entity_id for name, entity_id in self._names.items() if mentioned(name, text)}
        seeds.update(self._names[norm(word)] for word in keywords if not generic(word) and norm(word) in self._names)
        return seeds

    def _graph_ranked(self, seeds: set[str], depth: int) -> list[tuple[str, float]]:
        """Entries mentioning the seeds or entities within depth hops of them, nearest first, with their hops."""
        distance: dict[str, int] = {}
        for seed in seeds:
            node = "entity:" + seed
            if node not in self._links:
                self._links.add_node(node)
            for found, hops in nx.single_source_shortest_path_length(self._links, node, cutoff=depth).items():
                distance[found] = min(hops, distance.get(found, hops))
        entries: dict[str, list[int]] = {}
        for node, hops in distance.items():
            for source in self._graph.predecessors(node) if node in self._graph else ():
                if source.startswith("entry:"):
                    best = entries.setdefault(source[6:], [hops, 0])
                    best[0] = min(best[0], hops)
                    best[1] += 1
        return [(item, float(entries[item][0])) for item in sorted(entries, key=lambda item: (entries[item][0], -entries[item][1]))]

    def entry_graph(self, entry_id: str) -> dict:
        with self.store.transaction() as connection:
            entities = [dict(row, aliases=list(row["aliases"])) for row in connection.execute(
                select(memory_entities.c.id, memory_entities.c.name, memory_entities.c.type, memory_entities.c.aliases)
                .join(memory_mentions, memory_mentions.c.entity_id == memory_entities.c.id)
                .where(memory_mentions.c.entry_id == entry_id).order_by(memory_entities.c.name)).mappings()]
            names = {row["id"]: row["name"] for row in connection.execute(select(memory_entities.c.id, memory_entities.c.name)).mappings()}
            relationships = [{"source": names.get(row["source_id"]), "type": row["type"], "target": names.get(row["target_id"])}
                             for row in connection.execute(select(memory_relationships)
                                                           .where(memory_relationships.c.entry_id == entry_id)
                                                           .order_by(memory_relationships.c.seq)).mappings()]
        return {"entities": entities, "relationships": relationships}

    # ----- the indexing task -----

    async def _run(self) -> None:
        while not self._stop.is_set():
            await self._wake.wait()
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
                "WHERE s.entry_id IS NULL OR s.content_hash != e.content_hash OR s.status = 'retry' "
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
        await asyncio.to_thread(self._set_error, "semantic" if layer == "entities" else layer, message)
        if _pauses(exc) or isinstance(exc, TimeoutError):
            try:
                await asyncio.wait_for(self._stop.wait(), PAUSE)
            except TimeoutError:
                pass

    async def _step(self) -> bool:
        config = await asyncio.to_thread(self.snapshot)
        semantic, graph = config["semantic"], config["graph"]
        if semantic["enabled"]:
            rows = await asyncio.to_thread(self._pending, "semantic", BATCH)
            if rows:
                await self._embed_entries(semantic, rows)
                return True
            entities = await asyncio.to_thread(self._pending_entities)
            if entities:
                await self._embed_entities(semantic, entities)
                return True
        if graph["enabled"]:
            rows = await asyncio.to_thread(self._pending, "graph", 1)
            if rows:
                await self._extract(config, rows[0])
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

    def _pending_entities(self) -> list[dict]:
        failed = [item for item, count in self._entity_failures.items() if count >= ATTEMPTS]
        with self.store.transaction() as connection:
            rows = connection.execute(select(memory_entities).where(memory_entities.c.embedded.is_(False),
                                                                    memory_entities.c.id.not_in(failed))
                                      .order_by(memory_entities.c.id).limit(BATCH)).mappings().all()
        return [dict(row) for row in rows]

    async def _embed_entities(self, semantic: dict, rows: list[dict]) -> None:
        texts = [f"{row['name']} ({row['type']}): {', '.join(row['aliases'])}" for row in rows]
        started = time.perf_counter()
        try:
            vectors = await self._embed(semantic, texts, INDEX_TIMEOUT)
        except Exception as exc:
            for row in rows:
                self._entity_failures[row["id"]] = self._entity_failures.get(row["id"], 0) + 1
            await self._failed("entities", [], exc, started)
            return

        def store():
            with self._lock:
                if self.snapshot()["semantic"]["key"] != semantic["key"]:  # another model meanwhile
                    return
                self._upsert("entities", semantic["key"], [row["id"] for row in rows], vectors)
                with self.store.transaction(write=True) as connection:
                    connection.execute(update(memory_entities).where(memory_entities.c.id.in_([row["id"] for row in rows]))
                                       .values(embedded=True))
            self._log("entities", len(rows), started, "indexed")

        try:
            await asyncio.to_thread(store)
        except Exception as exc:
            for row in rows:
                self._entity_failures[row["id"]] = self._entity_failures.get(row["id"], 0) + 1
            await self._failed("entities", [], exc, started)

    def _known(self, row: dict, semantic: dict) -> list[str]:
        """Existing entity names to offer the extraction model (Graphiti: candidates are only nominated, the LLM decides):
        names found in the text, then vector neighbours with cosine >= 0.6, at most 15."""
        with self._lock:
            text = norm(entry_text(row))
            names = [self._entities[item]["name"] for name, item in self._names.items() if mentioned(name, text)]
            if semantic["enabled"] and semantic["key"]:
                entries = self._collection("entries", semantic["key"])
                found = self._client().retrieve(entries, ids=[row["id"]], with_vectors=True) if entries else []
                if found and found[0].vector:
                    names += [self._entities[item]["name"] for item, _ in self._search(
                        "entities", semantic["key"], found[0].vector, KNOWN, KNOWN_SIMILARITY) if item in self._entities]
        return list(dict.fromkeys(names))[:KNOWN]

    async def _extract(self, config: dict, row: dict) -> None:
        graph = config["graph"]
        started = time.perf_counter()
        try:
            _, endpoint = await asyncio.to_thread(self._endpoint, graph["model"])
            known = await asyncio.to_thread(self._known, row, config["semantic"])
            body = await self._call(graph["model"], generate_request(endpoint["sample"], EXTRACT_PROMPT, _note(row, known)),
                                    INDEX_TIMEOUT)
            entities, relationships = await asyncio.to_thread(lambda: parse_graph(read_generated(body)))
        except Exception as exc:
            await self._failed("graph", [row], exc, started)
            return
        try:
            stored = await asyncio.to_thread(self._store_graph, row, entities, relationships, graph["key"])
        except Exception as exc:  # counts toward Failed like any other extraction error
            await self._failed("graph", [row], exc, started)
            return
        if stored:
            await asyncio.to_thread(self._log, "graph", 1, started, "indexed")

    def _store_graph(self, row: dict, entities: list[dict], relationships: list[tuple[str, str, str]], key: str) -> bool:
        with self.store.transaction(write=True) as connection:
            if self._config(connection)[0]["graph"]["key"] != key:  # Reindex or another model meanwhile
                return False
            if connection.execute(select(memory_entries.c.id).where(memory_entries.c.id == row["id"])).first() is None:
                return False
            connection.execute(delete(memory_relationships).where(memory_relationships.c.entry_id == row["id"]))
            connection.execute(delete(memory_mentions).where(memory_mentions.c.entry_id == row["id"]))
            # P12: an entity is kept only when its name or an alias occurs in the text (LangExtract's exact alignment);
            # it merges by its exact name (LightRAG) or Graphiti's fuzzy name rule; aliases are search labels, not merge keys.
            text = norm(entry_text(row))
            exact: dict[str, str] = {}
            stored: dict[str, dict] = {}
            for item in connection.execute(select(memory_entities)).mappings():
                stored[item["id"]] = dict(item, aliases=list(item["aliases"]))
                exact.setdefault(norm(item["name"]), item["id"])
            index = shingle_index({item_id: item["name"] for item_id, item in stored.items()})
            local: dict[str, str] = {}
            for entity in entities:
                names = [entity["name"], *entity["aliases"]]
                if not any(mentioned(norm(name), text) for name in names):
                    continue
                entity_id = exact.get(norm(entity["name"]))
                if entity_id is None:
                    matches = fuzzy_matches(entity["name"], index)
                    entity_id = max(matches, key=matches.get) if matches else None
                if entity_id is None:
                    entity_id = str(uuid4())
                    aliases = list({norm(alias): alias for alias in entity["aliases"] if norm(alias) != norm(entity["name"])}.values())
                    connection.execute(insert(memory_entities).values(id=entity_id, name=entity["name"], type=entity["type"],
                                                                      aliases=aliases, embedded=False))
                    stored[entity_id] = {"name": entity["name"], "aliases": aliases}
                    exact[norm(entity["name"])] = entity_id
                    index.update(shingle_index({entity_id: entity["name"]}))
                else:
                    current = stored[entity_id]
                    seen = {norm(name) for name in (current["name"], *current["aliases"])}
                    added = [name for name in names if norm(name) not in seen]
                    if added and len(current["aliases"]) < ALIASES_KEPT:
                        current["aliases"] = (current["aliases"] + list({norm(name): name for name in added}.values()))[:ALIASES_KEPT]
                        connection.execute(update(memory_entities).where(memory_entities.c.id == entity_id)
                                           .values(aliases=current["aliases"], embedded=False))
                local[norm(entity["name"])] = entity_id  # a name wins over another entity's alias for relationships
                for alias in entity["aliases"]:
                    local.setdefault(norm(alias), entity_id)
                connection.execute(upsert(memory_mentions).values(entry_id=row["id"], entity_id=entity_id)
                                   .on_conflict_do_nothing())
            for source, kind, target in relationships:
                source_id, target_id = local.get(norm(source)), local.get(norm(target))
                if source_id and target_id and source_id != target_id:
                    connection.execute(insert(memory_relationships).values(entry_id=row["id"], source_id=source_id,
                                                                           target_id=target_id, type=kind))
            connection.exec_driver_sql("DELETE FROM memory_entities WHERE id NOT IN (SELECT entity_id FROM memory_mentions)")
            self._mark_rows(connection, "graph", [row], None)  # same transaction as the key check
        self._set_error("graph", None)
        with self._lock:
            self._reload_graph()
        return True

    # ----- agent tools -----

    async def _query_vector(self, semantic: dict, text: str) -> list[float] | None:
        try:
            return (await self._embed(semantic, [text], QUERY_TIMEOUT))[0]
        except Exception:
            return None

    def _near(self, key: str, vector: list[float], threshold: float) -> list[tuple[str, float]]:
        with self._lock:
            return self._search("entries", key, vector, SIMILAR, threshold)

    async def remember(self, arguments, client: str | None) -> dict:
        fields, allow_similar, early = await asyncio.to_thread(self.memory.remember_check, arguments)
        if early is not None:
            return early
        config = await asyncio.to_thread(self.snapshot)
        semantic = config["semantic"]
        vector, near = None, []
        if semantic["enabled"]:
            vector = await self._query_vector(semantic, entry_text(fields))
            if vector is not None:  # P12: meaning candidates are shown even when the agent already decided to create
                near = await asyncio.to_thread(self._near, semantic["key"], vector, config["ranking"]["duplicate_threshold"])
        result = await asyncio.to_thread(self.memory.remember, fields, allow_similar, client, near)
        if result["status"] == "created":
            if vector is not None:
                row = await asyncio.to_thread(self.memory.get, result["entry"]["id"])
                await asyncio.to_thread(self._store_vectors, semantic["key"], [row], [vector])
            self.changed()
        return result

    async def update(self, arguments, client: str | None) -> dict:
        result, content_changed = await asyncio.to_thread(self.memory.update_tool, arguments, client)
        if content_changed:
            self.changed()
        return result

    async def recall(self, arguments) -> dict:
        if isinstance(arguments, dict) and arguments.get("id") is not None:
            if not arguments.keys() <= {"id", "query", "scope", "tags", "limit", "include_superseded"}:
                raise validation_error()
            entry = await asyncio.to_thread(self.memory.read_tool, arguments["id"])
            entry.update(await asyncio.to_thread(self.entry_graph, entry["id"]))
            return entry
        found = await self._search_entries(recall_arguments(arguments))
        lanes = ("keyword", "semantic", "graph")
        return {"entries": capped([dict(header(found["rows"][item]), matched=[lane for lane in lanes
                                                                              if lane in found["lanes"].get(item, {})])
                                   for item in found["ordered"][:found["limit"]]]),
                "semantic": found["semantic"]}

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
                          "recency": found["recency"].get(item), "keyword": lanes.get("keyword"),
                          "semantic": lanes.get("semantic"), "graph": lanes.get("graph"),
                          "rerank": found["rerank"].get(item) if found["rerank"] else None})
        return {"semantic": found["semantic"], "rerank": bool(found["rerank"]), "items": items}

    async def _search_entries(self, args: dict) -> dict:
        config = await asyncio.to_thread(self.snapshot)
        semantic, graph, ranking = config["semantic"], config["graph"], config["ranking"]
        query = args["query"]
        vector, keywords = None, []
        if query and semantic["enabled"]:
            vector = await self._query_vector(semantic, query)
        if query and graph["enabled"] and graph["query_keywords"]:
            keywords = await self._query_keywords(graph, query)
        found = await asyncio.to_thread(self._candidates, args, config, vector, keywords, args["limit"] or ranking["top_k"])
        found.update(limit=args["limit"] or ranking["top_k"], semantic=vector is not None, rerank={})
        if query and semantic["enabled"] and semantic["rerank"] and len(found["ordered"]) > 1:
            head, scores = await self._rerank(semantic["rerank"], query, found["ordered"][:RERANK], found["rows"])
            found["ordered"] = head + found["ordered"][RERANK:]
            found["rerank"] = scores
        return found

    async def _query_keywords(self, graph: dict, query: str) -> list[str]:
        try:
            _, endpoint = await asyncio.to_thread(self._endpoint, graph["model"])
            body = await self._call(graph["model"], generate_request(endpoint["sample"], KEYWORDS_PROMPT, query),
                                    KEYWORDS_TIMEOUT)
            names = (await asyncio.to_thread(lambda: json_object(read_generated(body)))).get("entities")
            return [name for name in names if isinstance(name, str)][:10] if isinstance(names, list) else []
        except Exception:
            return []

    async def _rerank(self, ref: dict, query: str, ids: list[str], rows: dict) -> tuple[list[str], dict[str, float]]:
        documents = [f"{rows[item]['title']}\n{rows[item]['approach']}\n{rows[item]['outcome']}"[:2000] for item in ids]
        try:
            _, endpoint = await asyncio.to_thread(self._endpoint, ref)
            scores = read_scores(await self._call(ref, rerank_request(endpoint["sample"], query, documents), QUERY_TIMEOUT),
                                 len(ids))
        except Exception:
            return ids, {}
        ordered = [item for _, item in sorted(zip(scores, ids), key=lambda pair: -pair[0])]
        return ordered, dict(zip(ids, scores))

    def _candidates(self, args: dict, config: dict, vector, keywords: list[str], limit: int) -> dict:
        """Weighted reciprocal rank fusion of the keyword, semantic and graph lanes, times the recency factor."""
        superseded = None if args["include_superseded"] else False
        query, ranking = args["query"], config["ranking"]
        keyword = self.memory.recall(query=query, scope=args["scope"], tags=args["tags"],
                                     limit=CANDIDATES if query else limit, superseded=superseded)
        rows = {row["id"]: row for row in keyword}
        found = {"rows": rows, "lanes": {}, "fused": {}, "recency": {}, "final": {}}
        if not query:  # filters only: newest first, as before P11
            found["ordered"] = [row["id"] for row in keyword]
            return found
        lanes: dict[str, list[tuple[str, float | None]]] = {"keyword": [(row["id"], None) for row in keyword]}
        semantic, graph = config["semantic"], config["graph"]
        with self._lock:
            if vector is not None:
                lanes["semantic"] = self._search("entries", semantic["key"], vector, CANDIDATES, ranking["min_similarity"])
            if graph["enabled"]:
                seeds = self._seeds(query, keywords)
                if vector is not None and semantic["key"]:
                    seeds.update(item for item, _ in self._search("entities", semantic["key"], vector, SEEDS,
                                                                  ranking["entity_threshold"])
                                 if item in self._entities and not generic(self._entities[item]["name"]))  # P12: no generic starts
                if seeds:
                    lanes["graph"] = self._graph_ranked(seeds, ranking["max_depth"])[:CANDIDATES]
        missing = [item for lane, pairs in lanes.items() if lane != "keyword" for item, _ in pairs if item not in rows]
        for item, row in self.memory.rows(list(dict.fromkeys(missing))).items():
            if (not row["suppressed"] and (superseded is None or not row["superseded"])
                    and (args["scope"] is None or same_scope(row["scope"], args["scope"]))
                    and set(args["tags"]) <= set(row["tags"])):
                rows[item] = row
        weights = {"keyword": ranking["keyword_weight"], "semantic": ranking["semantic_weight"], "graph": ranking["graph_weight"]}
        now = datetime.now(timezone.utc)
        for lane, pairs in lanes.items():
            for rank, (item, value) in enumerate(pair for pair in pairs if pair[0] in rows):
                found["fused"][item] = found["fused"].get(item, 0.0) + weights[lane] / (RRF_K + rank + 1)
                detail = {"rank": rank + 1}
                if lane == "semantic":
                    detail["similarity"] = value
                elif lane == "graph":
                    detail["hops"] = int(value)
                found["lanes"].setdefault(item, {})[lane] = detail
        for item, score in found["fused"].items():
            found["recency"][item] = recency(rows[item], ranking, now)
            found["final"][item] = score * found["recency"][item]
        found["ordered"] = sorted(found["final"], key=lambda item: -found["final"][item])
        return found


def _note_text_test() -> str:
    return "KNOWN ENTITIES: (none)\n\nNOTE:\n" + TEST_NOTE
