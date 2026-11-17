"""P19: the Library knowledge graph. Concepts are nodes (direction, problem, technique, finding); papers attach to nodes with a
role; relations are checked by the node types at both ends; a quote given as evidence must be found in the cited Library text.
AI writes take effect at once and every write leaves a log row in the same transaction (user 2026-11-12/13).

External rules (read 2026-11-13): arXiv identifiers (info.arxiv.org/help/arxiv_identifier.html, /help/doi.html), DOI suffixes are
case-insensitive (Crossref), Zotero duplicate detection (zotero.org/support/duplicate_detection), near names by P12's Graphiti rule."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata
from contextlib import suppress
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import delete, insert, select, update

from . import memory_rules
from .errors import HubError
from .library import hidden_from_agents, resolve
from .store import graph_attachments as A, graph_identifiers as I, graph_log as L, graph_nodes as N, graph_papers as P
from .store import graph_record_links as K, graph_records as C, graph_relations as R, graph_results as S

TYPES = ("direction", "problem", "technique", "finding")
KINDS = ("method", "model", "system")
STAGES = ("data", "architecture", "objective", "training", "post_training", "serving", "evaluation", "application")
RELATIONS = {"belongs_to": (TYPES, ("direction",)), "solves": (("technique",), ("problem",)), "causes": (("technique",), ("problem",)),
             "based_on": (("technique",), ("technique",)), "uses": (("technique",), ("technique",)),
             "outperforms": (("technique",), ("technique",)), "inspires": (("finding",), ("technique",)),
             "reveals": (("finding",), ("problem",))}
ROLES, FINDING_ROLES = ("proposes", "improves", "surveys", "evaluates", "applies"), ("supports", "refutes")
LIMIT, SEARCH_LIMIT, LOG_PAGE, MAP_LIMIT = 50, 20, 50, 100
# P21 (user 2026-11-17): training data and evaluations are records attached to nodes, like papers.
RECORD_KINDS = {"training_data": ("dataset", "feedback_loop"), "evaluation": ("benchmark", "suite", "metric", "protocol")}
RECORD_ROLES = {("training_data", "technique"): ("pretraining", "continued_pretraining", "sft", "preference", "rl", "builds"),
                ("evaluation", "technique"): ("evaluated_on",), ("evaluation", "direction"): ("measures",)}
LISTS = {"derived_from": ("training_data", "training_data"), "overlaps": ("training_data", "evaluation"), "adopts": ("evaluation", "evaluation")}
SETTING = {"model": 120, "hardware": 120, "scale": 120, "budget": 120, "note": 300}  # and seeds, 1-10000
_SQUASH = re.compile(r"[\s\-‐­]+")  # whitespace and hyphens, both sides of a quote check (pypdf breaks both)
_THOUSANDS = re.compile(r"((?<![\w.])[-\u2013]|\u2212)?(?<![\d.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?)(?!,?\d)")  # 1,234.5
_NUMBER = re.compile(r"((?<![\w.])[-\u2013]|\u2212)?(?<![\d.])(\d+(?:\.\d+)?|\.\d+)(?![\d.]?\d)")  # 50, 50.0, .85
_ARXIV = re.compile(r"(\d{4}\.\d{4,5}|[a-z][a-z\-]*(\.[A-Z]{2})?/\d{7})")


def invalid(message: str = "Invalid graph fields.") -> HubError:
    return HubError("validation_error", message, 422)


def numbers(text: str) -> set[float]:
    """P21 (user 2026-11-16): the numbers a text writes, read as values (thousands commas, decimals, a minus sign; no unit change)."""
    read = lambda match: (-1 if match[1] else 1) * float(match[2].replace(",", ""))  # noqa: E731
    found = {read(match) for match in _THOUSANDS.finditer(text)}
    return found | {read(match) for match in _NUMBER.finditer(_THOUSANDS.sub(" ", text))}  # a 1,234.5 is not also a 234.5


def stated(passage: str, quote: str) -> list[str]:
    """User 2026-11-16: the cited text itself where a quote was found (whitespace and hyphens ignored, as P19 finds it), widened to whole
    numbers and their sign at both ends, so a quote cut out of "150" or missing a minus sign does not state another number."""
    text, squashed, at = unicodedata.normalize("NFKC", passage), [], []
    for index, char in enumerate(text):
        if not _SQUASH.match(char):
            pieces = char.casefold()
            squashed.append(pieces)
            at += [index] * len(pieces)
    squashed, needle, found = "".join(squashed), squash(quote), []
    start = squashed.find(needle) if needle else -1
    while start >= 0:
        left, right = at[start], at[start + len(needle) - 1] + 1
        while left and (text[left - 1].isdigit() or (text[left - 1] in ".," and left > 1 and text[left - 2].isdigit())
                        or (text[left - 1] == "." and text[left].isdigit())):  # ".85" cut as "85"
            left -= 1
        if left and (text[left - 1] == "\u2212" or (text[left - 1] in "-\u2013" and (left == 1 or not text[left - 2].isalnum()))):
            left -= 1  # U+2212 is always a minus; a hyphen or en dash only where it cannot join two words or numbers
        while right < len(text) and (text[right].isdigit() or (text[right] in ".," and right + 1 < len(text) and text[right + 1].isdigit())):
            right += 1
        found.append(text[left:right])
        start = squashed.find(needle, start + 1)
    return found


def _spot(location: dict) -> str:
    return json.dumps({key: location[key] for key in ("folder", "path", "anchor", "pages") if location.get(key) is not None}, sort_keys=True)


def unsourced() -> HubError:
    return invalid("evidence with a paper or a quote is required.")


def missing(what: str = "Graph item") -> HubError:
    return HubError("not_found", f"{what} was not found.", 404)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip().casefold()


def squash(text: str) -> str:
    return _SQUASH.sub("", unicodedata.normalize("NFKC", text)).casefold()


def _text(value, low: int, high: int, field: str) -> str:
    if not isinstance(value, str) or not low <= len(value.strip()) <= high:
        raise invalid(f"{field} must be {low}-{high} characters.")
    return value.strip()


def _optional(value, high: int, field: str) -> str | None:
    return None if value is None else _text(value, 0, high, field)


def _location(value, *, pages: bool = True) -> dict:
    allowed = {"folder", "path", "anchor", *(("pages",) if pages else ())}
    if not isinstance(value, dict) or not {"folder", "path"} <= value.keys() <= allowed:
        raise invalid("A location is {folder, path, anchor?" + (", pages?" if pages else "") + "}.")
    out = {"folder": _text(value["folder"], 1, 64, "folder"), "path": _text(value["path"], 1, 1024, "path")}
    if "\x00" in out["path"]:
        raise invalid("path cannot hold a null character.")
    for key in ("anchor", "pages"):
        if value.get(key) is not None:
            out[key] = _text(value[key], 1, 200, key)
    return out


def identifier(kind, value) -> tuple[str, str]:
    """arXiv: no 'arXiv:' prefix, no version; an arXiv DOI becomes arxiv; DOI: no resolver prefix, lower case; url: http(s)."""
    if kind not in ("arxiv", "doi", "url") or not isinstance(value, str) or not 1 <= len(value.strip()) <= 300:
        raise invalid("An identifier is {type: arxiv | doi | url, value}.")
    text = value.strip()
    if kind == "doi":
        text = re.sub(r"(?i)^(https?://(dx\.)?doi\.org/|doi:\s*)", "", text).lower()
        if text.startswith("10.48550/arxiv."):
            kind, text = "arxiv", text[len("10.48550/arxiv."):]
        elif not re.fullmatch(r"10\.\d{4,9}/\S+", text):
            raise invalid("A DOI starts with 10.")
    if kind == "arxiv":
        text = re.sub(r"v\d+$", "", re.sub(r"(?i)^(arxiv:|https?://arxiv\.org/abs/)", "", text))
        if not _ARXIV.fullmatch(text):
            raise invalid("An arXiv id is YYMM.NNNNN or archive/YYMMNNN.")
    if kind == "url" and not re.fullmatch(r"https?://\S+", text):
        raise invalid("A url starts with http:// or https://.")
    return kind, text


def _person(name: str) -> tuple[str, str]:
    """Zotero's author test: last name plus first initial."""
    name = _key(name)
    if "," in name:
        last, first = (part.strip() for part in name.split(",", 1))
    else:
        parts = name.split()
        last, first = (parts[-1], parts[0]) if len(parts) > 1 else (name, "")
    return last, first[:1]


def find_folder(folders: list[dict], location: dict) -> dict | None:
    """By the id stored at write time, so a renamed folder keeps its hidden paths; else by name (a folder removed and
    registered again gets a new id, and its rules must still apply)."""
    return next((f for f in folders if f["id"] == location.get("folder_id")), None) or \
        next((f for f in folders if f["name"] == location["folder"]), None)


def status(evidence: dict | None) -> str:
    return "quote" if evidence and evidence.get("quote") else "paper" if evidence and evidence.get("paper") else "none"


PRINT = ("folder_id", "sha256", "size", "mtime")  # kept with a location, never shown


def fingerprint(path: str) -> dict:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
        stat = os.fstat(handle.fileno())
    return {"sha256": digest.hexdigest(), "size": stat.st_size, "mtime": stat.st_mtime_ns}


def _places_in(value, quote=None) -> list[tuple[dict, str | None]]:
    """Every location inside a JSON value, with the quote of the evidence it belongs to."""
    if isinstance(value, dict):
        if {"folder", "path"} <= value.keys():
            return [(value, quote)]
        return [found for key, item in value.items()
                for found in _places_in(item, value.get("quote") if key == "location" else None)]
    if isinstance(value, list):
        return [found for item in value for found in _places_in(item)]
    return []


def _swap(value, fixes: dict, quote=None):
    if isinstance(value, dict):
        if {"folder", "path"} <= value.keys():
            return fixes.get((json.dumps(value, sort_keys=True), quote), value)
        return {key: _swap(item, fixes, value.get("quote") if key == "location" else None) for key, item in value.items()}
    if isinstance(value, list):
        return [_swap(item, fixes) for item in value]
    return value


class View:
    """One read of the whole graph (personal scale), filtered for Agents or marked for the user."""

    def __init__(self, connection, folders: list[dict], agents: bool, passage=None):
        self.agents, self.folders, self.client, self.passage = agents, folders, "unknown", passage
        self.resolved, self.fixes, self.texts, self.hashes, self.sizes = {}, {}, {}, {}, None
        self.nodes = {row["id"]: dict(row) for row in connection.execute(select(N)).mappings()}
        self.papers = {row["id"]: dict(row, identifiers=[]) for row in connection.execute(select(P)).mappings()}
        for row in connection.execute(select(I).order_by(I.c.scheme, I.c.value)).mappings():
            self.papers[row["paper_id"]]["identifiers"].append({"type": row["scheme"], "value": row["value"]})
        self.relations = {row["id"]: dict(row) for row in connection.execute(select(R).order_by(R.c.created_at)).mappings()}
        self.attachments = {row["id"]: dict(row) for row in connection.execute(select(A).order_by(A.c.created_at)).mappings()}
        self.records = {row["id"]: dict(row) for row in connection.execute(select(C).order_by(C.c.name_key, C.c.id)).mappings()}
        self.links = {row["id"]: dict(row) for row in connection.execute(select(K).order_by(K.c.created_at)).mappings()}
        self.results = {row["id"]: dict(row) for row in connection.execute(select(S).order_by(S.c.created_at)).mappings()}
        self.secret_records: dict[str, bool] = {}
        self.record_uses: dict[str, list] = {}  # record id -> evidence of its attachments and results; and the records naming it
        self.named_by: dict[str, list] = {}
        for item in [*self.links.values(), *self.results.values()]:
            self.record_uses.setdefault(item.get("record_id") or item["evaluation"], []).append(item["evidence"])
        for record in self.records.values():
            for key in {k for name in LISTS for k in record[name]}:
                self.named_by.setdefault(key, []).append(record["id"])

    def adopt(self, other: View) -> None:
        self.resolved, self.fixes, self.texts, self.hashes, self.sizes = other.resolved, other.fixes, other.texts, other.hashes, other.sizes

    def resolve(self, location: dict, quote: str | None = None) -> dict | None:
        """§5 (user 2026-11-15): the location as the file reads now, found by its fingerprint after a move, or None."""
        key = (json.dumps(location, sort_keys=True), quote)
        if key not in self.resolved:
            self.resolved[key] = self._resolve(location, quote, key)
        return self.resolved[key]

    def _resolve(self, location: dict, quote, key) -> dict | None:
        folder, stat = find_folder(self.folders, location), None
        try:
            at = resolve(folder, location["path"], agents=False) if folder else None
            stat = os.stat(at) if at and os.path.isfile(at) else None
        except (HubError, OSError):
            pass
        if stat and "sha256" in location and (stat.st_size, stat.st_mtime_ns) == (location["size"], location["mtime"]):
            return dict(location, folder=folder["name"])
        if "sha256" in location:
            here = (location.get("folder_id"), os.path.normpath(location["path"].strip().lstrip("/")))
            copies = sorted(self._copies(location["size"], location["sha256"]), key=lambda c: (
                (c[0]["id"], c[1]) != here, hidden_from_agents(c[0], c[1]), c[1]))
            if copies:
                found, path, mtime = copies[0]
                self.fixes[key] = dict(location, folder=found["name"], folder_id=found["id"], path=path, mtime=mtime)
                return self.fixes[key]
        if stat is None or folder["id"] != location.get("folder_id"):  # a folder found only by name is trusted by content alone
            return None
        found = dict(location, folder=folder["name"])  # edited in place (or written before fingerprints)
        if quote is not None and not self._quoted(found, quote):
            return None
        try:
            self.fixes[key] = dict(found, folder_id=folder["id"], **fingerprint(at))
        except OSError:
            return None
        return self.fixes[key]

    def _copies(self, size: int, sha256: str) -> list[tuple[dict, str, int]]:
        """Files of that content in any registered folder, hidden ones too; one stat-only walk per read."""
        if self.sizes is None:
            self.sizes = {}
            for folder in self.folders:
                for directory, _, names in os.walk(folder["path"]):
                    for name in names:
                        path = os.path.join(directory, name)
                        try:
                            stat = os.stat(path)
                        except OSError:
                            continue
                        self.sizes.setdefault(stat.st_size, []).append((folder, path, stat.st_mtime_ns))
        found = []
        for folder, path, mtime in self.sizes.get(size, []):
            if path not in self.hashes:
                try:
                    self.hashes[path] = fingerprint(path)["sha256"]
                except OSError:
                    self.hashes[path] = None
            if self.hashes[path] == sha256:
                found.append((folder, os.path.relpath(path, folder["path"]), mtime))
        return found

    def _quoted(self, location: dict, quote: str) -> bool:
        key = json.dumps([location["folder"], location["path"], location.get("anchor"), location.get("pages")])
        if key not in self.texts:
            try:
                self.texts[key] = squash(self.passage(location))
            except (HubError, OSError, ValueError):
                self.texts[key] = ""
        return squash(quote) in self.texts[key]

    def hidden_at(self, location: dict, quote: str | None = None) -> bool:
        """Fails closed: Agents see a location only while library_read reads it where it resolves (a removed folder, a
        deleted file, a dangling link, a hidden path or link target, or a quote no longer in the edited file all hide it)."""
        found = self.resolve(location, quote)
        folder = find_folder(self.folders, found) if found else None
        return folder is None or hidden_from_agents(folder, found["path"])

    def place(self, location: dict | None, quote: str | None = None) -> dict | None:
        if location is None:
            return None
        found = self.resolve(location, quote)
        folder = find_folder(self.folders, found or location)
        out = {key: value for key, value in (found or location).items() if key not in PRINT}
        if folder is not None:
            out["folder"] = folder["name"]  # the current name after a rename
        try:
            gone = folder is None or (found is None and not os.path.isfile(resolve(folder, location["path"], agents=False)))
        except HubError:
            gone = True
        if gone:
            out["missing"] = True
        if self.hidden_at(location, quote):
            out["hidden"] = True
        return out

    def evidence_hidden(self, evidence: dict | None) -> bool:
        return bool(evidence) and evidence.get("location") is not None and self.hidden_at(evidence["location"], evidence.get("quote"))

    def node_hidden(self, node: dict) -> bool:
        return node["type"] in ("problem", "finding") and self.evidence_hidden(node.get("evidence"))

    def relation_hidden(self, relation: dict) -> bool:
        return self.evidence_hidden(relation.get("evidence")) or any(
            self.node_hidden(self.nodes[relation[end]]) for end in ("source", "target", "problem") if relation.get(end))

    def paper_hidden(self, paper: dict) -> bool:
        return bool(paper["locations"]) and all([self.hidden_at(place) for place in paper["locations"]])

    def record_hidden(self, record: dict) -> bool:
        """P21 §5: a record has no place of its own; Agents miss it when all its attachments and results are hidden from them. One only
        named in other records' lists (an upstream dataset) follows them: hidden when every record naming it is."""
        key = record["id"]
        if key not in self.secret_records:
            self.secret_records[key] = False  # the record lists are acyclic; this only guards a damaged database
            uses = [self.evidence_hidden(evidence) for evidence in self.record_uses.get(key, [])]
            if not uses:
                uses = [self.record_hidden(self.records[other]) for other in self.named_by.get(key, []) if other in self.records]
            self.secret_records[key] = bool(uses) and all(uses)
        return self.secret_records[key]

    def warm(self) -> None:
        """Resolves every location once (before a write takes the lock)."""
        for node in self.nodes.values():
            self.node_hidden(node), [self.place(page) for page in node["pages"]]
        for item in [*self.relations.values(), *self.papers.values()]:
            self.relation_hidden(item) if "source" in item else self.paper_hidden(item)
        for record in self.records.values():
            self.record_hidden(record)

    def _keep(self, hidden: bool, item: dict) -> dict | None:
        if hidden and self.agents:
            return None
        return dict(item, hidden=True) if hidden else item

    def head(self, node_id: str) -> dict | None:
        node = self.nodes[node_id]
        item = {"id": node["id"], "type": node["type"], "name": node["name"], "aliases": node["aliases"]}
        if node["type"] in ("problem", "finding"):
            item["source"] = status(node["evidence"])
        return self._keep(self.node_hidden(node), item)

    def paper_head(self, paper_id: str) -> dict | None:
        paper = self.papers[paper_id]
        return self._keep(self.paper_hidden(paper), {"id": paper["id"], "title": paper["title"], "year": paper["year"],
                                                     "identifiers": paper["identifiers"]})

    def evidence(self, evidence: dict | None) -> dict | None:
        if not evidence:
            return None
        paper = evidence.get("paper")
        return {"paper": self.paper_head(paper) if paper in self.papers else None,
                "location": self.place(evidence.get("location"), evidence.get("quote")),
                "quote": evidence.get("quote")}

    def relation(self, relation_id: str) -> dict | None:
        relation = self.relations[relation_id]
        if self.agents and self.relation_hidden(relation):
            return None
        heads = {end: self.head(relation[end]) if relation.get(end) else None for end in ("source", "target", "problem")}
        item = {"id": relation["id"], "type": relation["type"], **heads, "condition": relation["condition"],
                "evidence": self.evidence(relation["evidence"]), "source_status": status(relation["evidence"]),
                **{name: relation[name] for name in ("created_by", "updated_by", "created_at", "updated_at")}}
        return dict(item, hidden=True) if self.relation_hidden(relation) else item

    def record_head(self, record_id: str) -> dict | None:
        record = self.records[record_id]
        return self._keep(self.record_hidden(record), {"id": record["id"], "type": record["type"], "kind": record["kind"],
                                                       "name": record["name"], "aliases": record["aliases"]})

    def link(self, link_id: str, end: str) -> dict | None:
        """A record attached to a node, seen from the node (end "record") or from the record (end "node")."""
        link = self.links[link_id]
        head = self.record_head(link["record_id"]) if end == "record" else self.head(link["node_id"])
        if head is None or (self.agents and self.evidence_hidden(link["evidence"])):
            return None
        item = {"attachment": link["id"], "role": link["role"], end: head, "evidence": self.evidence(link["evidence"]),
                "source_status": status(link["evidence"])}
        return dict(item, hidden=True) if self.evidence_hidden(link["evidence"]) else item

    def result(self, result_id: str) -> dict | None:
        result = self.results[result_id]
        hidden = self.evidence_hidden(result["evidence"])
        if hidden and self.agents:
            return None
        item = {"id": result["id"], "technique": self.head(result["technique"]), "evaluation": self.record_head(result["evaluation"]),
                **{name: result[name] for name in ("metric", "value", "unit", "lower_is_better", "setting")},
                "evidence": self.evidence(result["evidence"]), "source_status": status(result["evidence"]),
                **{name: result[name] for name in ("created_by", "updated_by", "created_at", "updated_at")}}
        return dict(item, hidden=True) if hidden else item

    def record_walk(self, start: str, upward: bool, depth: int) -> list[str]:
        """derived_from upstream (sources) or downstream (data made from it), breadth first to depth."""
        found, frontier = [], [start]
        for _ in range(depth):
            frontier = [key for item in frontier for key in (self.records[item]["derived_from"] if upward else
                        [k for k, r in self.records.items() if item in r["derived_from"]]) if key in self.records]
            frontier = [key for key in dict.fromkeys(frontier) if key != start and key not in found]
            if not frontier:
                break
            found += frontier
        return found

    def spawned(self, node_id: str, depth: int) -> list[tuple[str, int]]:
        """P21: directions its follow-ups belong to and it does not, with how many follow-ups each, most first."""
        out_of = lambda key: {r["target"] for r in self.edges("belongs_to") if r["source"] == key}  # noqa: E731
        own, counts = out_of(node_id), {}
        for key in self.walk(node_id, "based_on", False, depth):
            for direction in out_of(key) - own:
                counts[direction] = counts.get(direction, 0) + 1
        return sorted(counts.items(), key=lambda item: (-item[1], self.nodes[item[0]]["name"].lower(), item[0]))

    def node(self, node_id: str) -> dict:
        node, item = self.nodes[node_id], self.head(node_id)
        pages = [place for place in (self.place(page) for page in node["pages"]) if not (self.agents and place.get("hidden"))]
        return dict(item, description=node["description"], kind=node["kind"], stage=node["stage"], condition=node["condition"],
                    pages=pages, evidence=self.evidence(node["evidence"]),
                    **{name: node[name] for name in ("created_by", "updated_by", "created_at", "updated_at")})

    # ----- derived lists -----

    def edges(self, kind: str) -> list[dict]:
        return [r for r in self.relations.values() if r["type"] == kind and not (self.agents and self.relation_hidden(r))]

    def visible_nodes(self) -> list[str]:
        return [key for key, node in self.nodes.items() if not (self.agents and self.node_hidden(node))]

    def walk(self, start: str, kind: str, upward: bool, depth: int) -> list[str]:
        """based_on upstream (foundations) or downstream (follow-ups), breadth first to depth."""
        found, frontier, links = [], [start], self.edges(kind)
        for _ in range(depth):
            frontier = [r["target" if upward else "source"] for r in links if r["source" if upward else "target"] in frontier]
            frontier = [key for key in dict.fromkeys(frontier) if key != start and key not in found]
            if not frontier:
                break
            found += frontier
        return found

    def authors(self, node_id: str) -> set[tuple[str, str]]:
        return {_person(name) for a in self.attachments.values() if a["node_id"] == node_id and a["role"] == "proposes"
                and self.paper_head(a["paper_id"]) is not None for name in self.papers[a["paper_id"]]["authors"]}

    def members(self, direction: str, kind: str | None = None) -> list[str]:
        return [r["source"] for r in self.edges("belongs_to") if r["target"] == direction
                and (kind is None or self.nodes[r["source"]]["type"] == kind)]

    def derived(self, node_id: str, depth: int) -> dict[str, list]:
        node_type = self.nodes[node_id]["type"]
        into = lambda kind: [r["source"] for r in self.edges(kind) if r["target"] == node_id]  # noqa: E731
        if node_type == "technique":
            problems = {r["target"] for r in self.edges("solves") if r["source"] == node_id}
            followups = self.walk(node_id, "based_on", False, depth)
            mine = self.authors(node_id)
            return {"alternatives": [r["source"] for r in self.edges("solves") if r["target"] in problems and r["source"] != node_id],
                    "foundations": self.walk(node_id, "based_on", True, depth), "followups": followups,
                    "team_followups": [key for key in followups if mine & self.authors(key)]}
        if node_type == "direction":
            techniques = set(self.members(node_id, "technique"))
            inner = [r for r in self.edges("based_on") if r["source"] in techniques and r["target"] in techniques]
            return {"children": self.members(node_id, "direction"), "problems": self.members(node_id, "problem"),
                    "techniques": sorted(techniques, key=lambda key: self.nodes[key]["name"].lower()),
                    "findings": self.members(node_id, "finding"),
                    "foundations": [key for key in dict.fromkeys(r["target"] for r in inner)
                                    if not any(r["source"] == key for r in inner)]}
        if node_type == "problem":
            return {"solved_by": into("solves"), "caused_by": into("causes"), "revealed_by": into("reveals")}
        papers = lambda role: [a["paper_id"] for a in self.attachments.values() if a["node_id"] == node_id and a["role"] == role]  # noqa: E731
        return {"inspires": [r["target"] for r in self.edges("inspires") if r["source"] == node_id],
                "supported_by": papers("supports"), "refuted_by": papers("refutes")}


def _unhidden(value):
    """A write answers an Agent: anything marked hidden (or holding a hidden location) is left out (contract §5)."""
    if isinstance(value, dict):
        return None if value.get("hidden") else {key: _unhidden(item) for key, item in value.items()}
    if isinstance(value, list):
        return [item for item in (_unhidden(entry) for entry in value) if item is not None]
    return value


def _bare(value):
    if isinstance(value, dict):
        own = {"folder", "path"} <= value.keys()
        return {key: _bare(item) for key, item in value.items() if not (own and key in PRINT)}
    if isinstance(value, list):
        return [_bare(item) for item in value]
    return value


def _new_places(fields: dict) -> list[dict]:
    """The locations a write names (direction pages, paper locations, evidence), to be hashed before the lock."""
    pages, places, evidence = fields.get("pages"), fields.get("locations"), fields.get("evidence")
    found = [_location(page, pages=False) for page in pages] if isinstance(pages, list) else []
    found += [_location(place) for place in places] if isinstance(places, list) else []
    return found + ([_location(evidence["location"])] if isinstance(evidence, dict) and isinstance(evidence.get("location"), dict) else [])


def _depth(value) -> int:
    if type(value) is not int or not 1 <= value <= 4:
        raise invalid("depth is 1-4.")
    return value


def capped(items: list) -> dict:
    kept = [item for item in items if item is not None]
    return {"items": kept[:LIMIT], "more": max(0, len(kept) - LIMIT)}


class Graph:
    def __init__(self, runtime, library):
        self.runtime, self.library = runtime, library

    @property
    def store(self):
        return self.runtime.registry.store

    def _view(self, connection, agents: bool) -> View:
        return View(connection, self.library.list(), agents, self._passage)

    def _settle(self, view: View) -> None:
        """Writes back what a read resolved (§5): a moved file's new path, an edited file's new fingerprint. Not an edit, not logged."""
        if not view.fixes:
            return
        with self.store.transaction(write=True) as connection:
            for table, columns in ((N, ("pages", "evidence")), (P, ("locations",)), (R, ("evidence",)), (K, ("evidence",)), (S, ("evidence",))):
                for row in connection.execute(select(table.c.id, *(table.c[name] for name in columns))).mappings():
                    changed = {name: _swap(row[name], view.fixes) for name in columns}
                    if any(changed[name] != row[name] for name in columns):
                        connection.execute(update(table).where(table.c.id == row["id"]).values(**changed))
        view.fixes.clear()

    # ----- queries (library_graph_read and the HTTP reads) -----

    def query(self, arguments: dict, *, agents: bool) -> dict:
        allowed = {"search", "node", "paper", "record", "log", "item", "before", "depth"}
        if not isinstance(arguments, dict) or not arguments.keys() <= allowed:
            raise invalid("library_graph_read takes one of search, node, paper, record or log (with item, before, depth).")
        depth = _depth(arguments.get("depth", 2))
        if arguments.get("log"):
            return self.log(arguments.get("item"), arguments.get("before"), agents=agents)
        with self.store.transaction() as connection:
            view = self._view(connection, agents)
        if arguments.get("search") is not None:
            result = self._search(view, _text(arguments["search"], 1, 200, "search"))
        elif arguments.get("node") is not None:
            result = self._node_page(view, arguments["node"], depth)
        elif arguments.get("paper") is not None:
            result = self._paper_page(view, arguments["paper"])
        elif arguments.get("record") is not None:
            result = self._record_page(view, arguments["record"], depth)
        else:
            result = self._overview(view, depth)
        self._settle(view)
        return result

    def listing(self, kind: str | None) -> dict:
        """P20: the user's lists by type (hidden items marked), names in order; every node is listed (P20b, user 2026-11-16)."""
        if kind is not None and kind not in TYPES:
            raise invalid("type is direction, problem, technique or finding.")
        with self.store.transaction() as connection:
            view = self._view(connection, False)
        result = {}
        for name in (kind,) if kind else TYPES:
            keys = sorted((key for key, n in view.nodes.items() if n["type"] == name), key=lambda key: (view.nodes[key]["name"].lower(), key))
            up: dict[str, list[str]] = {}  # the same-type relations that nest: subdirections (belongs_to) and lineage (based_on), both acyclic
            for r in view.relations.values():
                if r["type"] == {"direction": "belongs_to", "technique": "based_on"}.get(name) and view.nodes[r["target"]]["type"] == name:
                    up.setdefault(r["source"], []).append(r["target"])
            result[name] = {"items": [dict(view.head(key), parents=sorted(up.get(key, []))) for key in keys], "more": 0}
        self._settle(view)
        return result

    def papers_at(self, folder_id, path) -> dict:
        """P20c (user 2026-11-16): the papers whose locations resolve to this file, each with the nodes whose details show it
        (attached with a role, or cited as the source of the node or of one of its relations). The user's view, hidden marked."""
        if not isinstance(folder_id, str) or not folder_id or not isinstance(path, str) or not path.strip():
            raise invalid("folder and path are required.")
        target = os.path.normpath(path.strip().lstrip("/"))
        with self.store.transaction() as connection:
            view = self._view(connection, False)
        items = []
        for key, paper in sorted(view.papers.items(), key=lambda item: (item[1]["title"].lower(), item[0])):
            found = [view.resolve(place) for place in paper["locations"]]
            if not any(place and (find_folder(view.folders, place) or {}).get("id") == folder_id
                       and os.path.normpath(place["path"].strip().lstrip("/")) == target for place in found):
                continue
            uses = [{"node": view.head(a["node_id"]), "role": a["role"]} for a in view.attachments.values() if a["paper_id"] == key]
            uses += [{"node": view.head(n), "role": None} for n, node in view.nodes.items() if (node["evidence"] or {}).get("paper") == key]
            for r in view.relations.values():
                if (r["evidence"] or {}).get("paper") == key:
                    uses += [{"node": view.head(r[end]), "role": None, "relation": view.relation(r["id"])} for end in ("source", "target", "problem") if r[end]]
            uses += [{"node": view.head(link["node_id"]), "role": None, "record": view.record_head(link["record_id"])}  # P21: records and results
                     for link in view.links.values() if link["evidence"].get("paper") == key]
            uses += [{"node": view.head(r["technique"]), "role": None, "result": view.result(r["id"])}
                     for r in view.results.values() if r["evidence"].get("paper") == key]
            items.append({"paper": view.paper_head(key), "uses": uses})
        self._settle(view)
        return {"items": items}

    def map(self, node_id: str | None, depth: int) -> dict:
        """P20: the user's map, hidden items marked. Nodes within depth of node_id, or the whole graph layered out from the
        top-level directions (unconnected nodes last); directions then names order each layer (user 2026-11-15: top first);
        at most MAP_LIMIT nodes, the rest counted in more."""
        depth = _depth(depth)
        with self.store.transaction() as connection:
            view = self._view(connection, False)
        if node_id is not None and node_id not in view.nodes:
            raise missing("Node")
        near: dict[str, set[str]] = {}
        for r in view.relations.values():
            near.setdefault(r["source"], set()).add(r["target"])
            near.setdefault(r["target"], set()).add(r["source"])
        name = lambda key: (view.nodes[key]["type"] != "direction", view.nodes[key]["name"].lower(), key)  # noqa: E731
        parents = {r["source"] for r in view.edges("belongs_to") if view.nodes[r["source"]]["type"] == view.nodes[r["target"]]["type"] == "direction"}
        layer = [node_id] if node_id is not None else sorted((key for key, n in view.nodes.items() if n["type"] == "direction"
                                                              and key not in parents), key=name)
        order, seen = [], set(layer)
        for _ in range(depth + 1 if node_id is not None else len(view.nodes)):
            if not layer:
                break
            order += layer
            layer = sorted({key for item in layer for key in near.get(item, ()) if key not in seen}, key=name)
            seen.update(layer)
        if node_id is None:
            order += sorted((key for key in view.nodes if key not in seen), key=name)
        kept = set(order[:MAP_LIMIT])
        relations = [view._keep(view.relation_hidden(r), {"id": r["id"], "type": r["type"], "source": r["source"], "target": r["target"]})
                     for r in view.relations.values() if r["source"] in kept and r["target"] in kept]
        result = {"nodes": [view.head(key) for key in order[:MAP_LIMIT]], "relations": relations, "more": max(0, len(order) - MAP_LIMIT)}
        self._settle(view)
        return result

    def _overview(self, view: View, depth: int) -> dict:
        visible = view.visible_nodes()
        parents = {r["source"] for r in view.edges("belongs_to") if view.nodes[r["target"]]["type"] == "direction"
                   and view.nodes[r["source"]]["type"] == "direction"}

        def tree(key: str, level: int) -> dict:
            children = view.members(key, "direction") if level < depth else []
            return dict(view.head(key), children=[tree(child, level + 1) for child in children if child in visible])

        tops = sorted((key for key in visible if view.nodes[key]["type"] == "direction" and key not in parents),
                      key=lambda key: view.nodes[key]["name"].lower())
        counts = {kind: sum(1 for key in visible if view.nodes[key]["type"] == kind) for kind in TYPES}
        counts["paper"] = sum(1 for key in view.papers if view.paper_head(key) is not None)
        for kind in RECORD_KINDS:  # P21: records and results are counted, not listed
            counts[kind] = sum(1 for key, r in view.records.items() if r["type"] == kind and view.record_head(key) is not None)
        counts["result"] = sum(1 for key in view.results if view.result(key) is not None)
        return {"directions": [tree(key, 1) for key in tops], "counts": counts}

    def _search(self, view: View, text: str) -> dict:
        needle = _key(text)
        nodes = [view.head(key) for key in view.visible_nodes()
                 if any(needle in _key(part) for part in (view.nodes[key]["name"], view.nodes[key]["description"], *view.nodes[key]["aliases"]))]
        papers = [view.paper_head(key) for key, paper in view.papers.items()
                  if needle in _key(paper["title"]) or any(needle in _key(i["value"]) for i in paper["identifiers"])]
        records = [view.record_head(key) for key, record in view.records.items()
                   if any(needle in _key(part) for part in (record["name"], record["description"], *record["aliases"]))]
        return {"nodes": nodes[:SEARCH_LIMIT], "papers": [p for p in papers if p is not None][:SEARCH_LIMIT],
                "records": [r for r in records if r is not None][:SEARCH_LIMIT]}

    def _node_page(self, view: View, node_id, depth: int) -> dict:
        if not isinstance(node_id, str) or node_id not in view.nodes or view.head(node_id) is None:
            raise missing("Node")
        def placed(paper_id: str) -> dict | None:  # §5: an attached paper shows its role, identifiers and locations
            head, paper = view.paper_head(paper_id), view.papers[paper_id]
            places = [place for place in map(view.place, paper["locations"]) if not (view.agents and place.get("hidden"))]
            more = {} if view.agents else {name: paper[name] for name in ("authors", "venue", "updated_by", "updated_at")}  # P20c: no paper page
            return None if head is None else dict(head, locations=places, **more)

        papers = [{"attachment": a["id"], "role": a["role"], "paper": placed(a["paper_id"])}
                  for a in view.attachments.values() if a["node_id"] == node_id]
        derived = {}
        for name, keys in view.derived(node_id, depth).items():
            paper_list = name in ("supported_by", "refuted_by")
            derived[name] = capped([view.paper_head(key) if paper_list else view.head(key) for key in dict.fromkeys(keys)])
        technique = view.nodes[node_id]["type"] == "technique"
        if technique:  # P21: the directions its follow-ups opened
            derived["spawned_directions"] = capped([dict(head, count=count) for key, count in view.spawned(node_id, depth)
                                                    if (head := view.head(key)) is not None])
        page = {"node": view.node(node_id), "papers": capped([p for p in papers if p["paper"] is not None]),
                "records": capped([view.link(key, "record") for key, link in sorted(view.links.items(), key=lambda item:  # training data first
                                   view.records[item[1]["record_id"]]["type"] != "training_data") if link["node_id"] == node_id]),
                "outgoing": capped([view.relation(key) for key, r in view.relations.items() if r["source"] == node_id]),
                "incoming": capped([view.relation(key) for key, r in view.relations.items() if node_id in (r["target"], r["problem"])]),
                "derived": derived}
        if technique:
            page["results"] = [item for key, r in view.results.items() if r["technique"] == node_id and (item := view.result(key))]
        if not view.agents:  # P20c (user 2026-11-16): a paper lives in node details, so the user's details also list the cited ones
            cites = [(view.nodes[node_id]["evidence"] or {}).get("paper"), *((r["evidence"] or {}).get("paper") for r in view.relations.values()
                                                                             if node_id in (r["source"], r["target"], r["problem"])),
                     *(link["evidence"].get("paper") for link in view.links.values() if link["node_id"] == node_id),
                     *(r["evidence"].get("paper") for r in view.results.values() if r["technique"] == node_id)]
            page["cited"] = [{"paper": placed(key)} for key in dict.fromkeys(cites) if key in view.papers]
        return page

    def _record_page(self, view: View, record_id, depth: int) -> dict:
        """P21: where a record is attached, its lineage, overlaps and adoptions, and an evaluation's results by metric (best first)."""
        if not isinstance(record_id, str) or record_id not in view.records or view.record_head(record_id) is None:
            raise missing("Record")
        record, heads = view.records[record_id], lambda keys: [h for key in keys if key in view.records and (h := view.record_head(key))]  # noqa: E731
        users = lambda name: [key for key, r in view.records.items() if record_id in r[name]]  # noqa: E731
        page = {"record": dict(view.record_head(record_id), description=record["description"],
                               **{name: heads(record[name]) for name in LISTS if LISTS[name][0] == record["type"]},
                               **{name: record[name] for name in ("created_by", "updated_by", "created_at", "updated_at")}),
                "attachments": capped([view.link(key, "node") for key, link in view.links.items() if link["record_id"] == record_id])}
        if record["type"] == "training_data":
            page["upstream"], page["downstream"] = (heads(view.record_walk(record_id, up, depth)) for up in (True, False))
            return page
        page["adopted_by"], page["overlapped_by"] = heads(users("adopts")), heads(users("overlaps"))
        groups: dict[str, list[dict]] = {}
        for key, r in view.results.items():
            if r["evaluation"] == record_id and (item := view.result(key)) is not None:
                groups.setdefault(_key(item["metric"]), []).append(item)
        page["comparison"] = []
        for key in sorted(groups):
            low = any(item["lower_is_better"] for item in groups[key])
            rows = sorted(groups[key], key=lambda item: (item["value"] if low else -item["value"], item["technique"]["name"].lower()))
            kept = rows[:LIMIT] if view.agents else rows  # user 2026-11-17: Agents get at most 50 per metric
            page["comparison"].append({"metric": rows[0]["metric"], "lower_is_better": low, "results": kept, "more": len(rows) - len(kept)})
        return page

    def _paper_page(self, view: View, paper_id) -> dict:
        if not isinstance(paper_id, str) or paper_id not in view.papers or view.paper_head(paper_id) is None:
            raise missing("Paper")
        paper = view.papers[paper_id]
        places = [place for place in (view.place(p) for p in paper["locations"]) if not (view.agents and place.get("hidden"))]
        attached = [{"attachment": a["id"], "role": a["role"], "node": view.head(a["node_id"])}
                    for a in view.attachments.values() if a["paper_id"] == paper_id]
        return {"paper": dict(view.paper_head(paper_id), authors=paper["authors"], venue=paper["venue"], locations=places,
                              **{name: paper[name] for name in ("created_by", "updated_by", "created_at", "updated_at")}),
                "attachments": capped([a for a in attached if a["node"] is not None])}

    def log(self, item=None, before=None, *, agents: bool) -> dict:
        if (item is not None and not isinstance(item, str)) or (before is not None and type(before) is not int):
            raise invalid("log takes item (an id) and before (a log id).")
        found, cursor = [], before
        with self.store.transaction() as connection:  # files are read outside the transaction (a writer must not wait on them)
            view = self._view(connection, False)  # an entry about a hidden item is hidden, not only one naming a hidden place
        secret = {key for key, node in view.nodes.items() if view.node_hidden(node)}
        secret |= {key for key, paper in view.papers.items() if view.paper_hidden(paper)}
        secret |= {key for key, relation in view.relations.items() if view.relation_hidden(relation)}
        secret |= {key for key, a in view.attachments.items() if a["paper_id"] in secret or a["node_id"] in secret}
        secret |= {key for key, link in view.links.items() if view.evidence_hidden(link["evidence"])}  # P21
        secret |= {key for key, r in view.results.items() if view.evidence_hidden(r["evidence"])}
        secret |= {key for key, record in view.records.items() if view.record_hidden(record)}
        with self.store.transaction() as connection:  # P21: a record has no place of its own; one deleted in an entry hidden from Agents
            deletes = connection.execute(select(L.c.kind, L.c.item, L.c.before, L.c.cascade).where(L.c.op == "delete")).mappings().all()
        for row in deletes:  # (its last use was) stays hidden in every entry about it, as P19 hides every entry about a hidden item
            gone = [row["item"]] * (row["kind"] == "record") + [c["id"] for c in row["cascade"] or [] if isinstance(c, dict) and c.get("kind") == "record"]
            if gone and (row["item"] in secret or any(view.hidden_at(place, quote) for place, quote in _places_in([row["before"], row["cascade"]]))):
                secret |= set(gone)

        def hidden(row: dict) -> bool:
            text = json.dumps([row["before"], row["after"], row["cascade"]])
            return row["item"] in secret or any(key in text for key in secret) or any(
                view.hidden_at(place, quote) for place, quote in _places_in([row["before"], row["after"], row["cascade"]]))

        while len(found) <= LOG_PAGE:
            query = select(L).order_by(L.c.id.desc()).limit(200)
            if cursor is not None:
                query = query.where(L.c.id < cursor)
            with self.store.transaction() as connection:
                rows = [dict(row) for row in connection.execute(query).mappings()]
            if not rows:
                break
            cursor = rows[-1]["id"]
            for row in rows:
                if item is not None and row["item"] != item and item not in json.dumps([row["before"], row["after"], row["cascade"]]):
                    continue
                if hidden(row):
                    if agents:
                        continue
                    row["hidden"] = True
                found.append({key: _bare(value) for key, value in row.items()})  # fingerprints are never shown (§5)
        self._settle(view)
        page = found[:LOG_PAGE]
        return {"items": page, "next": page[-1]["id"] if len(found) > LOG_PAGE else None}

    # ----- writes (library_graph_write and the user's deletes) -----

    def write(self, arguments: dict, client: str | None, *, agents: bool = True) -> dict:
        if not isinstance(arguments, dict) or arguments.get("op") not in ("node", "relation", "paper", "record", "attach", "result", "delete"):
            raise invalid("op is node, relation, paper, record, attach, result or delete.")
        fields = {key: value for key, value in arguments.items() if key != "op"}
        if any(fields.get(key) is not None and not isinstance(fields[key], str)
               for key in ("id", "source", "target", "problem", "paper", "node", "record", "technique", "evaluation")):
            raise invalid("Ids are strings from library_graph_read.")
        evidence = fields.get("evidence")
        passages, prints = {}, {}  # files are read and hashed before the write lock is taken (PDF extraction can take seconds)
        if isinstance(evidence, dict) and isinstance(evidence.get("location"), dict) and evidence.get("quote") is not None:
            location = _location(evidence["location"])
            passages[json.dumps(location, sort_keys=True)] = self._passage(location)
        for location in _new_places(fields):
            prints[json.dumps(location, sort_keys=True)] = self._fingerprinted(location)
        with self.store.transaction() as connection:
            ready = self._view(connection, False)
        ready.warm()
        kept = ready.results.get(fields.get("id")) if arguments["op"] == "result" and "evidence" not in fields and "value" in fields else None
        if kept and kept["evidence"].get("location") and (found := ready.resolve(kept["evidence"]["location"], kept["evidence"]["quote"])):
            with suppress(HubError, OSError, ValueError):  # P21: a new value is checked against the kept quote's text, read here too
                passages[_spot(kept["evidence"]["location"])] = passages[_spot(found)] = self._passage(found)  # _settle may move it
        self._settle(ready)
        handler = {"node": self._node, "relation": self._relation, "paper": self._paper, "record": self._record, "attach": self._attach,
                   "result": self._result,
                   "delete": lambda f, c, v: self._delete(f.get("kind"), f.get("id"), c, v)}[arguments["op"]]
        with self.store.transaction(write=True) as connection:
            view = self._view(connection, False)  # integrity checks see every row, hidden or not
            view.adopt(ready)
            view.client, view.passages, view.prints, view.by_agent = client or "unknown", passages, prints, agents
            if agents:
                self._reachable(fields, arguments["op"], view)
            result, entry = handler(fields, connection, view)
            for item in entry if isinstance(entry, list) else [] if entry is None else [entry]:
                connection.execute(insert(L).values(time=_now(), client=client or "unknown", **item))
        return _unhidden(result)

    def tidy(self) -> int:
        """P20c (user 2026-11-16): papers from before P20c that no node or relation uses are deleted at start, each logged as a delete
        by superme (the write rules keep new ones from appearing, so later starts find none). Library files are never touched."""
        with self.store.transaction(write=True) as connection:
            view = self._view(connection, False)
            gone = self._drop_records(connection, view, set(view.records))  # P21: records first, then the papers they freed
            gone += self._drop_unused(connection, view, set(view.papers))
            for item in gone:
                before = {key: value for key, value in item.items() if key not in ("kind", "record_kind")}
                if "record_kind" in item:
                    before["kind"] = item["record_kind"]
                connection.execute(insert(L).values(time=_now(), client="superme", op="delete", kind=item["kind"], item=item["id"], before=before))
        return len(gone)

    def remove(self, kind: str, item_id: str) -> None:
        """The user's delete in the Graph view (contract §6), logged like any write; the user also reaches hidden items."""
        self.write({"op": "delete", "kind": kind, "id": item_id}, "user", agents=False)

    @staticmethod
    def _reachable(fields: dict, op: str, view: View) -> None:
        """An Agent can only change what library_graph_read shows it (contract §5)."""
        hidden = {"node": lambda key: key in view.nodes and view.node_hidden(view.nodes[key]),
                  "paper": lambda key: key in view.papers and view.paper_hidden(view.papers[key]),
                  "relation": lambda key: key in view.relations and view.relation_hidden(view.relations[key]),
                  "attachment": lambda key: (key in view.attachments and (view.paper_hidden(view.papers[view.attachments[key]["paper_id"]])
                                                                        or view.node_hidden(view.nodes[view.attachments[key]["node_id"]])))
                  or (key in view.links and view.evidence_hidden(view.links[key]["evidence"])),
                  "record": lambda key: key in view.records and view.record_hidden(view.records[key]),
                  "result": lambda key: key in view.results and view.evidence_hidden(view.results[key]["evidence"])}
        targets = {"node": [("node", fields.get("id"))], "paper": [("paper", fields.get("id")), ("node", fields.get("node"))],
                   "relation": [("node", fields.get(end)) for end in ("source", "target", "problem")],
                   "attach": [("node", fields.get("node")), ("paper", fields.get("paper")), ("record", fields.get("record"))],
                   "record": [("record", fields.get("id")), ("node", fields.get("node"))],
                   "result": [("result", fields.get("id")), ("node", fields.get("technique")), ("record", fields.get("evaluation"))],
                   "delete": [(fields.get("kind"), fields.get("id"))]}[op]
        for kind, key in targets:
            if key is not None and kind in hidden and hidden[kind](key):
                raise missing(kind.capitalize())

    @staticmethod
    def _stamped(client: str, fields: dict, creating: bool) -> dict:
        now = _now()
        return dict(fields, updated_by=client, updated_at=now, **({"created_by": client, "created_at": now} if creating else {}))

    def _fingerprinted(self, location: dict) -> dict:
        """A new location names a file Agents can read; its folder id (a rename keeps the link and its hidden paths) and the
        file's fingerprint (a move is followed, §5) are kept."""
        folder = self.library.by_name(location["folder"])
        target = resolve(folder, location["path"])
        if not os.path.isfile(target):
            raise invalid("A location names a file.")
        return dict(location, folder_id=folder["id"], **fingerprint(target))

    def _placed(self, location: dict, view: View) -> dict:
        return getattr(view, "prints", {}).get(json.dumps(location, sort_keys=True)) or self._fingerprinted(location)

    def _evidence(self, value, view: View) -> dict | None:
        """{paper?, location? + quote?}; a quote must be found in the text the location reads (as library_read would read it)."""
        if value is None:
            return None
        if not isinstance(value, dict) or not value.keys() <= {"paper", "location", "quote"} or not value:
            raise invalid("evidence is {paper?, location?, quote?}.")
        paper = value.get("paper")
        if paper is not None and paper not in view.papers:
            raise missing("Paper")
        location = _location(value["location"]) if value.get("location") is not None else None
        quote = value.get("quote")
        if (quote is None) != (location is None):
            raise invalid("A quote and its location come together.")
        if quote is not None:
            quote = _text(quote, 10, 500, "quote")
            if len(squash(quote)) < 10:
                raise invalid("quote must keep at least 10 characters.")
            passage = getattr(view, "passages", {}).get(json.dumps(location, sort_keys=True))
            if squash(quote) not in squash(passage if passage is not None else self._passage(location)):
                raise HubError("evidence_quote", "The quote is not in the cited text; copy it word for word.", 422)
        if location is not None:
            location = self._placed(location, view)
        return {"paper": paper, "location": location, "quote": quote}

    def _passage(self, location: dict) -> str:
        folder = self.library.by_name(location["folder"])
        parts, pages, start = [], location.get("pages"), None
        bounds = [int(n) for n in pages.split("-")] if pages and re.fullmatch(r"\d+(-\d+)?", pages) else None
        last = min(bounds[-1], bounds[0] + 19) if bounds else None  # at most 20 PDF pages, as library_read reads them
        while True:
            try:
                result, _ = self.library.read(folder, location["path"], anchor=location.get("anchor"), start_line=start,
                                              pages=pages if last is None else f"{pages.split('-')[0]}-{last}", agents=True)
            except HubError as exc:  # §2: a place that cannot be read (anchor, PDF text) is not found
                raise exc if exc.code == "validation_error" else missing("Location") from None
            if result.get("text") is None:
                raise invalid("That location has no text.")
            parts.append(re.sub(r"--- page \d+ ---", "", result["text"]))  # pypdf page markers are not the author's words
            if result.get("next_page") and last and result["next_page"] <= last:
                pages = f"{result['next_page']}-{last}"
            elif result.get("next_start_line") and location.get("anchor") is None and not location.get("pages"):
                start = result["next_start_line"]
            else:
                return "\n".join(parts)

    def _similar_nodes(self, names: list[str], view: View, skip: str | None = None) -> list[dict]:
        keys = {_key(name) for name in names}
        index = memory_rules.shingle_index({key: node["name"] for key, node in view.nodes.items() if key != skip})
        fuzzy = {}
        for name in names:
            fuzzy.update(memory_rules.fuzzy_matches(name, index))
        found = []
        for key, node in view.nodes.items():
            if key == skip:
                continue
            reason = "same name" if keys & {_key(part) for part in (node["name"], *node["aliases"])} else "similar name" if key in fuzzy else None
            if reason:
                found.append(dict(view.head(key) or {}, reason=reason))
        return [item for item in found if "id" in item][:5]

    def _node(self, fields: dict, connection, view: View):
        allowed = {"id", "type", "name", "aliases", "description", "kind", "stage", "condition", "pages", "evidence", "allow_similar"}
        if not fields.keys() <= allowed:
            raise invalid("node takes id, type, name, aliases, description, kind, stage, condition, pages, evidence, allow_similar.")
        current = view.nodes.get(fields["id"]) if fields.get("id") is not None else None
        if fields.get("id") is not None and current is None:
            raise missing("Node")
        node_type = current["type"] if current else fields.get("type")
        if node_type not in TYPES or (current and fields.get("type") not in (None, node_type)):
            raise invalid("type is direction, problem, technique or finding, and cannot change.")
        merged = dict(current or {"aliases": [], "description": "", "kind": None, "stage": None, "condition": None,
                                  "pages": [], "evidence": None}, **{k: v for k, v in fields.items() if k in allowed - {"id", "allow_similar"}})
        if "pages" in fields and not isinstance(fields["pages"], list):
            raise invalid("pages is a list of {folder, path, anchor?}.")
        name = _text(merged.get("name"), 1, 120, "name")
        aliases = merged["aliases"]
        if not isinstance(aliases, list) or len(aliases) > 10:
            raise invalid("aliases is a list of up to 10 names.")
        aliases = list(dict.fromkeys(_text(alias, 1, 120, "alias") for alias in aliases))
        row = {"type": node_type, "name": name, "name_key": _key(name), "aliases": aliases,
               "description": _optional(merged["description"], 1000, "description") or "",
               "kind": merged["kind"] if node_type == "technique" else None, "stage": merged["stage"] if node_type == "technique" else None,
               "condition": _optional(merged["condition"], 300, "condition") if node_type == "finding" else None,
               "pages": ([self._placed(_location(page, pages=False), view) for page in fields["pages"]] if "pages" in fields
                         else (current or {}).get("pages", [])) if node_type == "direction" else [],
               "evidence": merged["evidence"] if node_type in ("problem", "finding") else None}
        if row["kind"] not in (None, *KINDS) or row["stage"] not in (None, *STAGES):
            raise invalid("kind is method, model or system; stage is " + ", ".join(STAGES) + ".")
        if node_type == "finding" and not row["condition"]:
            raise invalid("A finding needs its condition (1-300 characters).")
        if "evidence" in fields:
            row["evidence"] = self._evidence(fields["evidence"], view) if node_type in ("problem", "finding") else None
        if node_type in ("problem", "finding") and status(row["evidence"]) == "none":
            raise unsourced()  # P20b (user 2026-11-16): a source is required when written, a paper or a quote
        similar = [] if current else self._similar_nodes([name, *aliases], view)
        if similar and fields.get("allow_similar") is not True:
            return {"status": "similar", "similar": similar}, None
        if current:
            row = self._stamped(view.client, row, False)
            connection.execute(update(N).where(N.c.id == current["id"]).values(**row))
            after = dict(current, **row)
            dropped = self._drop_unused(connection, view, {(current["evidence"] or {}).get("paper")}) if "evidence" in fields else []
            return {"status": "updated", "node": self._fresh_head(after)}, {"op": "update", "kind": "node", "item": current["id"],
                                                                           "before": current, "after": after, "cascade": dropped or None}
        row = dict(self._stamped(view.client, row, True), id=str(uuid4()))
        connection.execute(insert(N).values(**row))
        result = {"status": "created", "node": self._fresh_head(row)}
        if similar:
            result["similar"] = similar
        return result, {"op": "create", "kind": "node", "item": row["id"], "before": None, "after": row}

    @staticmethod
    def _fresh_head(row: dict) -> dict:
        item = {"id": row["id"], "type": row["type"], "name": row["name"], "aliases": row["aliases"]}
        return dict(item, source=status(row["evidence"])) if row["type"] in ("problem", "finding") else item

    def _relation(self, fields: dict, connection, view: View):
        if not fields.keys() <= {"source", "type", "target", "condition", "problem", "evidence"}:
            raise invalid("relation takes source, type, target, condition, problem, evidence.")
        kind, source, target = fields.get("type"), fields.get("source"), fields.get("target")
        if kind not in RELATIONS:
            raise invalid("type is " + ", ".join(RELATIONS) + ".")
        for end in (source, target):
            if end not in view.nodes:
                raise missing("Node")
        sources, targets = RELATIONS[kind]
        if view.nodes[source]["type"] not in sources or view.nodes[target]["type"] not in targets or source == target:
            raise invalid(f"{kind} goes from {' / '.join(sources)} to {' / '.join(targets)}.")
        condition, problem = fields.get("condition"), fields.get("problem")
        if kind == "outperforms":
            condition = _text(condition, 1, 300, "condition")
            if problem not in view.nodes or view.nodes[problem]["type"] != "problem":
                raise invalid("outperforms needs condition and the problem node it is about.")
        elif condition is not None or problem is not None:
            raise invalid("Only outperforms takes condition and problem.")
        if kind in ("belongs_to", "based_on") and view.nodes[source]["type"] == view.nodes[target]["type"]:
            if source in [target, *view.walk(target, kind, True, len(view.nodes))]:
                raise invalid(f"That {kind} would form a cycle.")
        for key, r in view.relations.items():
            if (r["source"], r["type"], r["target"], r["problem_key"]) == (source, kind, target, problem or ""):
                return {"status": "exists", "relation": view.relation(key)}, None
        evidence = self._evidence(fields.get("evidence"), view)
        if kind != "belongs_to" and status(evidence) == "none":
            raise unsourced()  # P20b: every relation but membership has a source
        row = dict(self._stamped(view.client, {"source": source, "type": kind, "target": target, "problem": problem, "problem_key": problem or "",
                                        "condition": condition, "evidence": evidence}, True),
                   id=str(uuid4()))
        connection.execute(insert(R).values(**row))
        view.relations[row["id"]] = row
        return {"status": "created", "relation": view.relation(row["id"])}, {"op": "create", "kind": "relation", "item": row["id"],
                                                                            "before": None, "after": row}

    def _paper(self, fields: dict, connection, view: View):
        allowed = {"id", "title", "authors", "year", "venue", "identifiers", "locations", "allow_similar", "node", "role"}
        if not fields.keys() <= allowed:
            raise invalid("paper takes id, title, authors, year, venue, identifiers, locations, allow_similar, node, role.")
        current = view.papers.get(fields["id"]) if fields.get("id") is not None else None
        if fields.get("id") is not None and current is None:
            raise missing("Paper")
        attach = {key: fields[key] for key in ("node", "role") if fields.get(key) is not None}
        if (attach or not current) and len(attach) != 2:  # P20c (user 2026-11-16): a paper exists only as material of a node
            raise invalid("a paper needs a node: give node and role.")
        merged = dict(current or {"authors": [], "year": None, "venue": None, "identifiers": [], "locations": []},
                      **{k: v for k, v in fields.items() if k in allowed - {"id", "allow_similar", "node", "role"}})
        title = _text(merged.get("title"), 1, 300, "title")
        authors, year, places = merged["authors"], merged["year"], merged["locations"]
        if not isinstance(authors, list) or len(authors) > 50 or (year is not None and (type(year) is not int or not 1000 <= year <= 2999)):
            raise invalid("authors is a list of up to 50 names; year is a number.")
        if not isinstance(merged["identifiers"], list) or not isinstance(fields.get("locations", []), list):
            raise invalid("identifiers and locations are lists.")
        authors = [_text(person, 1, 200, "author") for person in authors]
        ids = list(dict.fromkeys(identifier(i.get("type"), i.get("value")) if isinstance(i, dict) else identifier(None, None)
                                 for i in merged["identifiers"]))
        row = {"title": title, "title_key": _key(title), "authors": authors, "year": year,
               "venue": _optional(merged["venue"], 300, "venue"),
               "locations": [self._placed(_location(place), view) for place in fields["locations"]] if "locations" in fields
               else (current or {}).get("locations", [])}  # stored ones keep their folder, even one removed since
        taken = {(i["type"], i["value"]): key for key, paper in view.papers.items() for i in paper["identifiers"]}
        for scheme_value in ids:
            if taken.get(scheme_value) not in (None, current and current["id"]):
                found = {"status": "exists", "paper": view.paper_head(taken[scheme_value])}
                if not attach or current or (getattr(view, "by_agent", False) and view.paper_hidden(view.papers[taken[scheme_value]])):
                    return found, None  # only a new paper's write attaches the one it turns out to be, and never one hidden from the Agent
                attached, entry = self._attach({"paper": taken[scheme_value], **attach}, connection, view)  # the node still gets the paper
                return dict(found, attachment=attached["attachment"]), entry
        if not current and not ids and fields.get("allow_similar") is not True:
            people = {_person(person) for person in authors}
            similar = [view.paper_head(key) for key, paper in view.papers.items() if paper["title_key"] == row["title_key"]
                       and (year is None or paper["year"] is None or abs(paper["year"] - year) <= 1)
                       and (not people or not paper["authors"] or people & {_person(person) for person in paper["authors"]})]
            if similar:
                return {"status": "similar", "similar": similar[:5]}, None
        paper_id = current["id"] if current else str(uuid4())
        if current:
            connection.execute(update(P).where(P.c.id == paper_id).values(**self._stamped(view.client, row, False)))
            connection.execute(delete(I).where(I.c.paper_id == paper_id))
        else:
            connection.execute(insert(P).values(id=paper_id, **self._stamped(view.client, row, True)))
        for scheme, value in ids:
            connection.execute(insert(I).values(scheme=scheme, value=value, paper_id=paper_id))
        after = dict(row, id=paper_id, identifiers=[{"type": s, "value": v} for s, v in ids])
        head = {"id": paper_id, "title": title, "year": year, "identifiers": after["identifiers"]}
        result = {"status": "updated" if current else "created", "paper": head}
        entries = [{"op": "update" if current else "create", "kind": "paper", "item": paper_id, "before": current, "after": after}]
        if attach:
            view.papers.setdefault(paper_id, after)
            attached, entry = self._attach({"paper": paper_id, **attach}, connection, view)
            result["attachment"] = attached["attachment"]
            entries += [entry] if entry else []
        return result, entries

    def _attach(self, fields: dict, connection, view: View):
        if "record" in fields:
            return self._link(fields, connection, view)
        if fields.keys() != {"paper", "node", "role"}:
            raise invalid("attach takes paper, node and role.")
        if fields["paper"] not in view.papers:
            raise missing("Paper")
        if fields["node"] not in view.nodes:
            raise missing("Node")
        roles = FINDING_ROLES if view.nodes[fields["node"]]["type"] == "finding" else ROLES
        if fields["role"] not in roles:
            raise invalid("role is " + ", ".join(roles) + " for this node.")
        for a in view.attachments.values():
            if (a["paper_id"], a["node_id"], a["role"]) == (fields["paper"], fields["node"], fields["role"]):
                return {"status": "exists", "attachment": a["id"]}, None
        row = dict(self._stamped(view.client, {"paper_id": fields["paper"], "node_id": fields["node"], "role": fields["role"]}, True),
                   id=str(uuid4()))
        connection.execute(insert(A).values(**row))
        return {"status": "created", "attachment": row["id"]}, {"op": "create", "kind": "attachment", "item": row["id"],
                                                                 "before": None, "after": row}

    def _record(self, fields: dict, connection, view: View):
        """P21 (user 2026-11-17): a training data or evaluation record, material of nodes like a paper; a new one comes attached."""
        allowed = {"id", "type", "kind", "name", "aliases", "description", *LISTS, "allow_similar", "node", "role", "evidence"}
        if not fields.keys() <= allowed:
            raise invalid("record takes id, type, kind, name, aliases, description, derived_from, overlaps, adopts, allow_similar, node, role, "
                          "evidence.")
        current = view.records.get(fields["id"]) if fields.get("id") is not None else None
        if fields.get("id") is not None and current is None:
            raise missing("Record")
        kind_of = current["type"] if current else fields.get("type")
        if kind_of not in RECORD_KINDS or (current and fields.get("type") not in (None, kind_of)):
            raise invalid("type is training_data or evaluation, and cannot change.")
        attach = {key: fields[key] for key in ("node", "role", "evidence") if fields.get(key) is not None}
        if (attach or not current) and len(attach) != 3:  # as a paper (P20c): a record exists only as material of a node
            raise invalid("a record needs a node: give node, role and evidence.")
        merged = dict(current or {"aliases": [], "description": "", **{name: [] for name in LISTS}},
                      **{k: v for k, v in fields.items() if k in allowed - {"id", "type", "allow_similar", "node", "role", "evidence"}})
        if merged.get("kind") not in RECORD_KINDS[kind_of]:
            raise invalid(f"kind of {kind_of} is " + ", ".join(RECORD_KINDS[kind_of]) + ".")
        name, aliases = _text(merged.get("name"), 1, 120, "name"), merged["aliases"]
        if not isinstance(aliases, list) or len(aliases) > 10:
            raise invalid("aliases is a list of up to 10 names.")
        aliases = list(dict.fromkeys(_text(alias, 1, 120, "alias") for alias in aliases))
        me = current["id"] if current else str(uuid4())
        row = {"type": kind_of, "kind": merged["kind"], "name": name, "name_key": _key(name), "aliases": aliases,
               "description": _optional(merged["description"], 1000, "description") or ""}
        for list_name, (owner, target) in LISTS.items():
            value = merged[list_name]
            if value and kind_of != owner:
                raise invalid(f"{list_name} belongs to {owner} records.")
            if not isinstance(value, list) or any(not isinstance(key, str) or key == me or view.records.get(key, {}).get("type") != target
                                                  for key in value):
                raise invalid(f"{list_name} is a list of other {target} record ids.")
            row[list_name] = list(dict.fromkeys(value))
            if current and getattr(view, "by_agent", False):  # an Agent never drops a reference it cannot see (P19 §5)
                row[list_name] += [key for key in current[list_name] if key not in row[list_name] and view.record_hidden(view.records[key])]
            if owner == target:  # derived_from and adopts never loop back
                seen, frontier = set(), list(row[list_name])
                while frontier:
                    key = frontier.pop()
                    if key == me:
                        raise invalid(f"That {list_name} would form a cycle.")
                    if key not in seen:
                        seen.add(key)
                        frontier += view.records[key][list_name]
        if not current and fields.get("allow_similar") is not True:
            keys, similar = {_key(part) for part in (name, *aliases)}, []
            for rows, head, kind in ((view.records, view.record_head, kind_of),  # and a technique node: a dataset or benchmark once
                                     (view.nodes, view.head, "technique")):     # recorded as a technique (user 2026-11-17)
                pool = {k: r["name"] for k, r in rows.items() if r["type"] == kind}
                index, fuzzy = memory_rules.shingle_index(pool), {}
                for part in (name, *aliases):
                    fuzzy.update(memory_rules.fuzzy_matches(part, index))
                similar += [dict(found, reason="same name" if same else "similar name") for k in pool
                            if ((same := bool(keys & {_key(x) for x in (rows[k]["name"], *rows[k]["aliases"])})) or k in fuzzy)
                            and (found := head(k)) is not None]
            if similar:
                return {"status": "similar", "similar": similar[:5]}, None
        before = current
        row = self._stamped(view.client, row, not current)
        if current:
            connection.execute(update(C).where(C.c.id == me).values(**row))
        else:
            connection.execute(insert(C).values(id=me, **row))
        view.records[me] = after = dict(current or {}, **row, id=me)
        entries = [{"op": "update" if current else "create", "kind": "record", "item": me, "before": before, "after": after}]
        result = {"status": "updated" if current else "created", "record": {key: after[key] for key in ("id", "type", "kind", "name", "aliases")}}
        if attach:
            linked, entry = self._link({"record": me, **attach}, connection, view)
            result["attachment"] = linked["attachment"]
            entries += [entry] if entry else []
        freed = {key for name in LISTS for key in (current or {}).get(name, [])} - {key for name in LISTS for key in after[name]}
        entries[0]["cascade"] = self._drop_records(connection, view, freed) or None
        return result, entries

    def _link(self, fields: dict, connection, view: View):
        """P21: a record attached to a technique or direction with a role checked by both types; it needs a paper or a quote (P20b)."""
        if fields.keys() != {"record", "node", "role", "evidence"}:
            raise invalid("attach takes record, node, role and evidence.")
        if fields["record"] not in view.records:
            raise missing("Record")
        if fields["node"] not in view.nodes:
            raise missing("Node")
        record_type, node_type = view.records[fields["record"]]["type"], view.nodes[fields["node"]]["type"]
        roles = RECORD_ROLES.get((record_type, node_type), ())
        if fields["role"] not in roles:
            raise invalid(f"role is {', '.join(roles)} here." if roles else
                          f"{record_type} attaches to {' or '.join(sorted({n for t, n in RECORD_ROLES if t == record_type}))} nodes.")
        for link in view.links.values():
            if (link["record_id"], link["node_id"], link["role"]) == (fields["record"], fields["node"], fields["role"]):
                return {"status": "exists", "attachment": link["id"]}, None
        evidence = self._evidence(fields["evidence"], view)
        if status(evidence) == "none":
            raise unsourced()
        row = dict(self._stamped(view.client, {"record_id": fields["record"], "node_id": fields["node"], "role": fields["role"],
                                               "evidence": evidence}, True), id=str(uuid4()))
        connection.execute(insert(K).values(**row))
        view.links[row["id"]] = row
        return {"status": "created", "attachment": row["id"]}, {"op": "create", "kind": "attachment", "item": row["id"], "before": None,
                                                                 "after": row}

    def _result(self, fields: dict, connection, view: View):
        """P21: technique x evaluation record x setting -> value, with a quote stating it, in the file as well (user 2026-11-16)."""
        allowed = {"id", "technique", "evaluation", "metric", "value", "unit", "lower_is_better", "setting", "evidence"}
        if not fields.keys() <= allowed:
            raise invalid("result takes id, technique, evaluation, metric, value, unit, lower_is_better, setting, evidence.")
        current = view.results.get(fields["id"]) if fields.get("id") is not None else None
        if fields.get("id") is not None and current is None:
            raise missing("Result")
        merged = dict(current or {"unit": None, "lower_is_better": False, "setting": {}}, **{k: v for k, v in fields.items() if k != "id"})
        if merged.get("technique") not in view.nodes:
            raise missing("Node")
        if view.nodes[merged["technique"]]["type"] != "technique":
            raise invalid("technique is the id of a technique node.")
        if merged.get("evaluation") not in view.records:
            raise missing("Record")
        if view.records[merged["evaluation"]]["type"] != "evaluation":
            raise invalid("evaluation is the id of an evaluation record.")
        value, setting = merged.get("value"), merged["setting"]
        try:
            if type(value) not in (int, float) or not math.isfinite(float(value)):
                raise OverflowError
        except OverflowError:
            raise invalid("value is a number.") from None
        if type(merged["lower_is_better"]) is not bool:
            raise invalid("lower_is_better is true or false.")
        if not isinstance(setting, dict) or not setting.keys() <= {*SETTING, "seeds"}:
            raise invalid("setting is {model?, hardware?, scale?, budget?, seeds?, note?}.")
        seeds, setting = setting.get("seeds"), {key: _text(setting[key], 1, high, key) for key, high in SETTING.items() if setting.get(key) is not None}
        if seeds is not None:
            if type(seeds) is not int or not 1 <= seeds <= 10000:
                raise invalid("seeds is 1-10000.")
            setting["seeds"] = seeds
        row = {"technique": merged["technique"], "evaluation": merged["evaluation"], "metric": _text(merged.get("metric"), 1, 80, "metric"),
               "value": float(value), "unit": _optional(merged["unit"], 16, "unit") or None, "lower_is_better": merged["lower_is_better"],
               "setting": setting, "evidence": self._evidence(fields["evidence"], view) if "evidence" in fields else (current or {}).get("evidence")}
        if not (row["evidence"] or {}).get("quote"):
            raise invalid("A result needs evidence with a quote.")
        if not current or "value" in fields or "evidence" in fields:  # a new value or quote is checked; other edits keep the checked pair
            passage = getattr(view, "passages", {}).get(_spot(row["evidence"]["location"]))
            if passage is None:
                raise invalid("The quoted text cannot be read.")
            if row["value"] not in numbers(row["evidence"]["quote"]) or row["value"] not in {n for part in stated(passage, row["evidence"]["quote"])
                                                                                          for n in numbers(part)}:
                raise invalid("The value is not in the quote.")  # user 2026-11-16: as the file states it
        same = (row["technique"], row["evaluation"], _key(row["metric"]), json.dumps(setting, sort_keys=True))
        for key, r in view.results.items():
            if key != (current or {}).get("id") and (r["technique"], r["evaluation"], _key(r["metric"]), json.dumps(r["setting"], sort_keys=True)) == same:
                return {"status": "exists", "result": view.result(key)}, None
        row = self._stamped(view.client, row, not current)
        me = current["id"] if current else str(uuid4())
        if current:
            connection.execute(update(S).where(S.c.id == me).values(**row))
        else:
            connection.execute(insert(S).values(id=me, **row))
        view.results[me] = after = dict(current or {}, **row, id=me)
        cascade = []
        if current:  # an update can free the evaluation it left or the paper its old quote cited
            cascade = self._drop_records(connection, view, {current["evaluation"]} - {after["evaluation"]})
            cascade += self._drop_unused(connection, view, {current["evidence"].get("paper")} - {after["evidence"].get("paper")})
        return {"status": "updated" if current else "created", "result": view.result(me)}, {
            "op": "update" if current else "create", "kind": "result", "item": me, "before": current, "after": after, "cascade": cascade or None}

    @staticmethod
    def _drop_records(connection, view: View, candidates: set) -> list[dict]:
        """P21: records nothing uses any more (no attachment, result or other record's list) go, layer by layer, since one that goes frees
        those its lists named. An Agent's write that would take one hidden from it is refused whole (user 2026-11-16)."""
        gone, candidates = [], {key for key in candidates if key in view.records}
        while candidates:
            rows = connection.execute(select(C.c.id, *(C.c[name] for name in LISTS))).mappings().all()
            used = set(connection.execute(select(K.c.record_id)).scalars()) | set(connection.execute(select(S.c.evaluation)).scalars())
            used |= {key for row in rows for name in LISTS for key in row[name]}
            present = {row["id"] for row in rows}
            layer = sorted(key for key in candidates if key not in used and key in present)
            if not layer:
                break
            if getattr(view, "by_agent", False) and any(view.record_hidden(view.records[key]) for key in layer):
                raise invalid("Only the user can delete this.")
            connection.execute(delete(C).where(C.c.id.in_(layer)))
            gone += [dict(view.records[key], kind="record", record_kind=view.records[key]["kind"]) for key in layer]  # the log keeps its kind
            dropped = set(layer)
            candidates = {key for row in rows if row["id"] in dropped for name in LISTS for key in row[name]} - dropped
        return gone

    def _delete(self, kind, item_id, connection, view: View):
        tables = {"node": (N, view.nodes), "relation": (R, view.relations), "paper": (P, view.papers), "attachment": (A, view.attachments),
                  "record": (C, view.records), "result": (S, view.results)}
        if kind not in tables:
            raise invalid("delete takes kind (node, relation, paper, attachment, record or result) and id.")
        table, rows = (K, view.links) if kind == "attachment" and item_id in view.links else tables[kind]
        if item_id not in rows:
            raise missing(kind.capitalize())
        cascade, used, records = [], set(), set()  # papers and records the deleted rows used; any left unused afterwards go too
        if kind == "relation":
            used.add((rows[item_id]["evidence"] or {}).get("paper"))
        if kind == "attachment" and table is A:
            used.add(rows[item_id]["paper_id"])
        if table is K or kind == "result":  # P21
            used.add(rows[item_id]["evidence"].get("paper"))
            records.add(rows[item_id]["record_id" if table is K else "evaluation"])
        if kind in ("node", "record"):  # P21: a node's or a record's attachments and results go with it
            end = "node_id" if kind == "node" else "record_id"
            links = [link for link in view.links.values() if link[end] == item_id]
            results = [r for r in view.results.values() if r["technique" if kind == "node" else "evaluation"] == item_id]
            if getattr(view, "by_agent", False) and any(view.evidence_hidden(item["evidence"]) for item in links + results):
                raise invalid("Only the user can delete this.")  # user 2026-11-16: never one hidden from the Agent
            used |= {item["evidence"].get("paper") for item in links + results}
            records |= {link["record_id"] for link in links} | {r["evaluation"] for r in results}
            cascade += [dict(link, kind="attachment") for link in links] + [dict(r, kind="result") for r in results]
            connection.execute(delete(K).where(K.c[end] == item_id))
            connection.execute(delete(S).where((S.c.technique if kind == "node" else S.c.evaluation) == item_id))
        if kind == "record":  # the records it named may be freed; the ones naming it lose the reference
            records |= {key for name in LISTS for key in rows[item_id][name]}
            for key, other in view.records.items():
                for name in LISTS:
                    if item_id in other[name]:
                        kept = [k for k in other[name] if k != item_id]
                        connection.execute(update(C).where(C.c.id == key).values(**{name: kept}))
                        other[name] = kept
                        cascade.append({"kind": "reference", "id": key, "list": name})
        if kind == "node":
            used |= {(r["evidence"] or {}).get("paper") for r in view.relations.values() if item_id in (r["source"], r["target"], r["problem"])}
            used |= {a["paper_id"] for a in view.attachments.values() if a["node_id"] == item_id} | {(rows[item_id]["evidence"] or {}).get("paper")}
            cascade += [dict(r, kind="relation") for r in view.relations.values() if item_id in (r["source"], r["target"], r["problem"])]
            cascade += [dict(a, kind="attachment") for a in view.attachments.values() if a["node_id"] == item_id]
            connection.execute(delete(R).where((R.c.source == item_id) | (R.c.target == item_id) | (R.c.problem == item_id)))
            connection.execute(delete(A).where(A.c.node_id == item_id))
        if kind == "paper":
            cascade += [dict(a, kind="attachment") for a in view.attachments.values() if a["paper_id"] == item_id]
            connection.execute(delete(A).where(A.c.paper_id == item_id))
            connection.execute(delete(I).where(I.c.paper_id == item_id))
            # P20b: an item this paper was the only source of goes with it; one that keeps a quote, is membership, or is hidden from the
            # Agent deleting the paper only loses the paper reference, and so does a node still linked by another relation or paper
            # (user 2026-11-16). A node that goes takes its remaining memberships.
            cites = lambda item: (item.get("evidence") or {}).get("paper") == item_id  # noqa: E731
            sole = lambda item, hidden: (status(dict(item["evidence"], paper=None)) == "none" and item["type"] != "belongs_to"  # noqa: E731
                                         and not (getattr(view, "by_agent", False) and hidden))
            gone = {key for key, r in view.relations.items() if cites(r) and sole(r, view.relation_hidden(r))}
            linked = {end for key, r in view.relations.items() if r["type"] != "belongs_to" and key not in gone
                      for end in (r["source"], r["target"], r["problem"])} | {a["node_id"] for a in view.attachments.values() if a["paper_id"] != item_id}
            nodes = {key for key, node in view.nodes.items() if cites(node) and key not in linked and sole(node, view.node_hidden(node))}
            gone |= {key for key, r in view.relations.items() if nodes & {r["source"], r["target"], r["problem"]}}
            for table_, items, dropped in ((R, view.relations, gone), (N, view.nodes, nodes)):
                for key, item in items.items():
                    if cites(item) and key not in dropped:
                        connection.execute(update(table_).where(table_.c.id == key).values(evidence=dict(item["evidence"], paper=None)))
                        cascade.append({"kind": "source", "id": key, "evidence": item["evidence"]})
            for key, link in view.links.items():  # P21: an attachment only this paper sourced goes; one with a quote, and every result, keeps it
                if link["evidence"].get("paper") == item_id:
                    if status(dict(link["evidence"], paper=None)) == "none":
                        cascade.append(dict(link, kind="attachment"))
                        records.add(link["record_id"])
                        connection.execute(delete(K).where(K.c.id == key))
                    else:
                        connection.execute(update(K).where(K.c.id == key).values(evidence=dict(link["evidence"], paper=None)))
                        cascade.append({"kind": "source", "id": key, "evidence": link["evidence"]})
            for key, r in view.results.items():
                if r["evidence"].get("paper") == item_id:
                    connection.execute(update(S).where(S.c.id == key).values(evidence=dict(r["evidence"], paper=None)))
                    cascade.append({"kind": "source", "id": key, "evidence": r["evidence"]})
            cascade += [dict(view.nodes[key], kind="node") for key in nodes]
            cascade += [dict(r, kind="relation") for key, r in view.relations.items() if key in gone]
            cascade += [dict(a, kind="attachment") for a in view.attachments.values() if a["node_id"] in nodes and a["paper_id"] != item_id]
            used |= {(r["evidence"] or {}).get("paper") for key, r in view.relations.items() if key in gone}
            used |= {a["paper_id"] for a in view.attachments.values() if a["node_id"] in nodes}
            connection.execute(delete(R).where(R.c.id.in_(gone)))
            connection.execute(delete(A).where(A.c.node_id.in_(nodes)))
            connection.execute(delete(N).where(N.c.id.in_(nodes)))
        connection.execute(delete(table).where(table.c.id == item_id))
        cascade += self._drop_records(connection, view, records - {item_id})
        cascade += self._drop_unused(connection, view, used - {item_id} if kind == "paper" else used)
        return {"status": "deleted", kind: item_id}, {"op": "delete", "kind": kind, "item": item_id, "before": rows[item_id],
                                                       "after": None, "cascade": cascade or None}

    @staticmethod
    def _drop_unused(connection, view: View, candidates: set) -> list[dict]:
        """P20c (user 2026-11-16): a paper exists only as material of nodes. One that a write left unattached and uncited goes
        with it, its Library file untouched. An Agent's write that would take a paper hidden from it is refused whole (user's choice B):
        an Agent never removes what it cannot see, and no record is left that nobody sees; the user's delete takes it."""
        candidates = {key for key in candidates if key in view.papers}
        if not candidates:
            return []
        used = set(connection.execute(select(A.c.paper_id).where(A.c.paper_id.in_(candidates))).scalars())
        for table in (N, R, K, S):  # P21: record attachments and results cite papers too
            used |= {(evidence or {}).get("paper") for evidence in connection.execute(select(table.c.evidence)).scalars()}
        gone = sorted(candidates - used)
        if getattr(view, "by_agent", False) and any(view.paper_hidden(view.papers[key]) for key in gone):
            raise invalid("Only the user can delete this.")
        connection.execute(delete(I).where(I.c.paper_id.in_(gone)))
        connection.execute(delete(P).where(P.c.id.in_(gone)))
        return [dict(view.papers[key], kind="paper") for key in gone]
