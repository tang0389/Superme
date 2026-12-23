"""The Library wiki. Markdown pages Agents maintain inside Superme, next to the knowledge graph and
independent of it: both link only files in registered folders, and the graph never cites a wiki page. Superme guards the
boundaries (paths hidden from Agents, links that exist, versions), never the content. Pages link pages with [[name]] and files
with library:<folder>/<path>; a moved file is found again by content and its path rewritten in place (not an edit: the
version stays and no history is written). Every version is kept: the newest in full, older ones as line deltas."""

from __future__ import annotations

import difflib
import html
import os
import posixpath
import re
import unicodedata
from collections import Counter
from urllib.parse import quote, unquote
from uuid import uuid4

from sqlalchemy import delete, insert, select, update

from .errors import HubError
from .graph import _now, find_folder
from .library import Finder, _lines, _section, fingerprint, hidden_from_agents, resolve
from .store import wiki_history as H, wiki_pages as W

NAME_MAX, TEXT_MAX, SEARCH_MAX, HISTORY_MAX, SNIPPET, INDEX = 120, 1 << 20, 100, 50, 200, "INDEX"
_BAD_NAME = re.compile(r"[/#\[\]|\x00-\x1f\x7f]")
# A Markdown link destination, [text](dest) or ![alt](dest), bare (one level of balanced parentheses) or in <...>, in a link that
# closes (an optional title, then ")"): the only place a file link or its placeholder stands. Whitespace is ASCII, as in CommonMark.
_GAP = r"[ \t]*\n?[ \t]*"
_DEST = re.compile(rf"(\]\({_GAP})(<[^<>\n]*>|[^\s()<>]*(?:\([^\s()<>]*\)[^\s()<>]*)*)(?=(?:[ \t\n]{_GAP}(?:\"[^\"]*\"|'[^']*'|\([^()]*\)){_GAP})?{_GAP}\))", re.ASCII)
# Anything else that reads as library: or unavailable: (any case, escapes and character references decoded): refused in Agent writes.
_STRAY = re.compile(r"(?i)(?:library|unavailable):\S{0,80}")
_WIKI = re.compile(r"\[\[([^\[\]\n|#]+)(?:#([^\[\]\n|]+))?(?:\|([^\[\]\n]+))?\]\]")
_PLACEHOLDER = re.compile(r"unavailable:(\d+)\.(\d+)")
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.I)
# What Markdown would decode inside a destination (backslash escapes, character references): written percent-encoded instead.
_ESCAPED = re.compile(r"\\[!-/:-@\[-`{-~]|&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")
_UNSAFE = re.compile(r"[\s()<>%#?&:\"'`\\\[\]]")


def invalid(message: str) -> HubError:
    return HubError("validation_error", message, 422)


def refused(reasons: list[str]) -> HubError:
    return HubError("wiki_refused", "The write was refused:\n" + "\n".join(f"- {reason}" for reason in reasons), 422)


def no_page(name) -> HubError:
    return HubError("not_found", f"No page named {name}.", 404)


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name.strip()).casefold()  # stored as name_key


def _unusable(name: str) -> bool:
    return not name or len(name) > NAME_MAX or bool(_BAD_NAME.search(name)) or set(name) == {"."}


def _name(value, field: str = "page") -> str:
    name = value.strip() if isinstance(value, str) else ""
    if _unusable(name):
        raise invalid(f"{field} is 1-{NAME_MAX} characters without / # [ ] | or line breaks.")
    return name


def _body(value) -> str:
    if not isinstance(value, str) or "\x00" in value or len(value.encode("utf-8")) > TEXT_MAX:
        raise invalid("text is UTF-8 Markdown of at most 1 MiB.")
    return value


# ----- links: one tokenizer for masking, write-back, checks and the user's link states -----

def _bare(dest: str) -> str:
    return dest[1:-1] if dest.startswith("<") and dest.endswith(">") else dest


def _slots(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(2), m.end(2), m.group(2)) for m in _DEST.finditer(text)]


def _strays(text: str) -> Counter:
    """library: and unavailable: outside file-link destinations, as Markdown would read them (prose, autolinks, reference
    definitions, code, escaped forms). Agents may not add any: only links in the forms are masked."""
    out, last = [], 0
    for start, end, dest in _slots(text):
        if _raw(dest) is not None or _PLACEHOLDER.fullmatch(_bare(dest)):
            out += [text[last:start], " "]
            last = end
    read = html.unescape(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", "".join(out) + text[last:]))
    return Counter(match.group() for match in _STRAY.finditer(read))


def _raw(dest: str) -> tuple[str, str, str] | None:
    """library:<folder>/<path>[#fragment] as (folder, path, fragment), decoded; None for any other destination."""
    bare = _bare(dest)
    if not bare.startswith("library:"):
        return None
    target, _, fragment = bare[8:].partition("#")
    folder, _, path = target.partition("/")
    path = posixpath.normpath(unquote(path).lstrip("/")) if path.strip("/") else ""
    return unquote(folder), "" if path == "." else path, unquote(fragment)


def _raws(text: str) -> list[tuple[int, int, str, tuple[str, str, str]]]:
    return [(start, end, dest, found) for start, end, dest in _slots(text) if (found := _raw(dest)) is not None]


def _encode(text: str) -> str:
    return _UNSAFE.sub(lambda match: quote(match.group(), safe=""), text)


def _dest(folder: str, path: str, fragment: str, angle: bool = False) -> str:
    """The one stored encoding of a file link (in <...> when written so): nothing in it that Markdown reads as structure, so it
    and its placeholder read alike wherever they stand."""
    bare = f"library:{_encode(folder).replace('/', '%2F')}/{_encode(path)}" + (f"#{_encode(fragment)}" if fragment else "")
    return f"<{bare}>" if angle else bare


def _settled(text: str, links: list, strays: Counter) -> bool:
    """By construction, for every text Superme stores: it reads back as exactly these file links in order and adds no other
    library: or unavailable: text, and so does the same text with every file link masked."""
    found = _raws(text)
    if [f[:2] for *_, f in found] != [link[:2] for link in links] or _strays(text) - strays:
        return False
    out, last = [], 0
    for number, (start, end, _, _) in enumerate(found, 1):
        out += [text[last:start], f"unavailable:{number}.{number}"]
        last = end
    masked = "".join(out) + text[last:]
    holes = [_bare(dest) for *_, dest in _slots(masked) if _PLACEHOLDER.fullmatch(_bare(dest))]
    return holes == [f"unavailable:{n}.{n}" for n in range(1, len(found) + 1)] and not _raws(masked) and not _strays(masked) - strays


def _page_dest(dest: str) -> tuple[str | None, str | None] | None:
    """[t](name.md#anchor) as (name, anchor), [t](#anchor) as (None, anchor); None for any other destination."""
    bare = _bare(dest)
    if not bare or _SCHEME.match(bare):
        return None
    target, _, anchor = bare.partition("#")
    target, anchor = unquote(target), unquote(anchor) or None
    if not target:
        return (None, anchor) if anchor else None
    return (target[:-3], anchor) if "/" not in target and target.lower().endswith(".md") and len(target) > 3 else None


def _page_links(text: str) -> set[tuple[str | None, str | None]]:
    found = {(match.group(1).strip(), (match.group(2) or "").strip() or None) for match in _WIKI.finditer(text)}
    return found | {link for _, _, dest in _slots(text) if (link := _page_dest(dest)) is not None}


def _links_to(text: str, key: str) -> bool:
    return any(target is not None and _key(target) == key for target, _ in _page_links(text))


def _relink(text: str, key: str, new: str) -> str:
    """Links to the page renamed to `new`, rewritten; anchors and link texts stay."""
    text = _WIKI.sub(lambda m: m.group(0) if _key(m.group(1)) != key else
                     f"[[{new}{'#' + m.group(2) if m.group(2) else ''}{'|' + m.group(3) if m.group(3) else ''}]]", text)
    out, last = [], 0
    for start, end, dest in _slots(text):
        link = _page_dest(dest)
        if link and link[0] is not None and _key(link[0]) == key:
            anchor = _bare(dest).partition("#")[2]
            fresh = _encode(new) + ".md" + (f"#{anchor}" if anchor else "")
            out += [text[last:start], f"<{fresh}>" if dest.startswith("<") else fresh]
            last = end
    return "".join(out) + text[last:]


def _rewrite(text: str, moves: dict) -> str:
    out, last = [], 0
    for start, end, dest, (folder, path, fragment) in _raws(text):
        if (moved := moves.get((folder, path))) and moved[:2] != (folder, path):
            out += [text[last:start], _dest(moved[0], moved[1], fragment, dest.startswith("<"))]
            last = end
    return "".join(out) + text[last:]


def _split(text: str) -> tuple[list[str], bool]:
    """Lines as library_read counts them: a final newline ends the last line and does not start another."""
    lines = text.split("\n")
    trailing = len(lines) > 1 and lines[-1] == ""
    return (lines[:-1] if trailing else lines), trailing


# ----- history: the newest version whole, each older one as a delta from the version after it -----

def _delta(base: str, target: str) -> list:
    """How to rebuild target from base by lines: [start, end] copies base lines, a string inserts its lines."""
    a, b = base.split("\n"), target.split("\n")
    return [[i1, i2] if tag == "equal" else "\n".join(b[j1:j2])
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes() if tag == "equal" or j2 > j1]


def _apply(base: str, delta: list) -> str:
    lines, out = base.split("\n"), []
    for item in delta:
        out.extend(item.split("\n") if isinstance(item, str) else lines[item[0]:item[1]])
    return "\n".join(out)


def _record(connection, page: dict, op: str, client: str) -> None:
    """A new version in the history; the one before it becomes a delta from it."""
    last = connection.execute(select(H.c.id, H.c.text).where(H.c.page_id == page["id"]).order_by(H.c.version.desc()).limit(1)).first()
    if last is not None and last.text is not None:
        connection.execute(update(H).where(H.c.id == last.id).values(text=None, delta=_delta(page["text"], last.text)))
    connection.execute(insert(H).values(page_id=page["id"], version=page["version"], op=op, name=page["name"], name_key=_key(page["name"]),
                                        text=page["text"], delta=None, client=client, time=_now()))


class _Look:
    """One call's view of the registered folders: each link target's state (ok, hidden from Agents, missing) and moved files."""

    def __init__(self, folders: list[dict]):
        self.folders, self.by_name, self.states, self.finder = folders, {f["name"]: f for f in folders}, {}, Finder(folders)

    def state(self, folder: str, path: str) -> str:
        if (folder, path) not in self.states:
            found, state = self.by_name.get(folder), "missing"
            try:
                if found is not None and resolve(found, path, agents=False):
                    state = "hidden" if hidden_from_agents(found, path) else "ok"
            except HubError:
                pass
            self.states[(folder, path)] = state
        return self.states[(folder, path)]

    def masked(self, text: str, version: int) -> str:
        """A file link Agents cannot read (hidden, missing, dangling) keeps its text; its address becomes unavailable:V.N."""
        out, last = [], 0
        for number, (start, end, dest, (folder, path, _)) in enumerate(_raws(text), 1):
            if self.state(folder, path) != "ok":  # <...> stays <...>: a bare placeholder would take in what follows it
                out += [text[last:start], f"<unavailable:{version}.{number}>" if dest.startswith("<") else f"unavailable:{version}.{number}"]
                last = end
        return "".join(out) + text[last:]

    def track(self, folder: str, path: str, mark: dict) -> tuple[str, str, dict] | None:
        """As the graph follows its locations: the file as it reads now (moved, its folder renamed, or edited in place); a
        directory only follows its folder's new name."""
        if "sha256" not in mark:
            home = next((f for f in self.folders if f["id"] == mark["folder_id"]), None)
            return (home["name"], path, mark) if home and home["name"] != folder else None
        home, stat, at = find_folder(self.folders, {"folder_id": mark["folder_id"], "folder": folder}), None, None
        try:
            at = resolve(home, path, agents=False) if home else None
            stat = os.stat(at) if at and os.path.isfile(at) else None
        except (HubError, OSError):
            pass
        if stat and (stat.st_size, stat.st_mtime_ns) == (mark["size"], mark["mtime"]):
            return None if home["name"] == folder else (home["name"], path, dict(mark, folder_id=home["id"]))
        here = (mark["folder_id"], path)
        copies = sorted(self.finder.copies(mark["size"], mark["sha256"]), key=lambda c: ((c[0]["id"], c[1]) != here, hidden_from_agents(c[0], c[1]), c[1]))
        if copies:
            found, moved, mtime = copies[0]
            return found["name"], moved.replace(os.sep, "/"), dict(mark, folder_id=found["id"], mtime=mtime)
        if stat is None or home["id"] != mark["folder_id"]:
            return None
        try:
            return home["name"], path, dict(fingerprint(at), folder_id=home["id"])
        except OSError:
            return None


class Wiki:
    def __init__(self, runtime, library):
        self.runtime, self.library = runtime, library

    @property
    def store(self):
        return self.runtime.registry.store

    # ----- reading -----

    def _tracked(self, rows: list[dict], look: _Look) -> list[dict]:
        """The pages with moved files found again; each new path is written into the current text in place."""
        fixes, out = {}, []
        for row in rows:
            moves = {}
            for _, _, _, (folder, path, _) in _raws(row["text"]):
                mark = row["prints"].get(f"{folder}/{path}")
                if mark and (folder, path) not in moves and (moved := look.track(folder, path, mark)):
                    moves[(folder, path)] = moved
            moved = [moves.get(found[:2], found)[:2] for *_, found in _raws(row["text"])]
            if moves and _settled(_rewrite(row["text"], moves), moved, _strays(row["text"])):
                fixes[row["id"]] = moves
                row = dict(row, text=_rewrite(row["text"], moves))
            out.append(row)
        if fixes:
            with self.store.transaction(write=True) as connection:
                for page_id, moves in fixes.items():
                    now = connection.execute(select(W.c.text, W.c.prints).where(W.c.id == page_id)).first()
                    if now is not None and _settled(_rewrite(now.text, moves), [moves.get(f[:2], f)[:2] for *_, f in _raws(now.text)], _strays(now.text)):
                        prints = dict(now.prints, **{f"{f}/{p}": mark for f, p, mark in moves.values()})
                        connection.execute(update(W).where(W.c.id == page_id).values(text=_rewrite(now.text, moves), prints=prints))
        return out

    def _rows(self, name=None) -> list[dict]:
        with self.store.transaction() as connection:
            query = select(W) if name is None else select(W).where(W.c.name_key == _key(name if isinstance(name, str) else ""))
            rows = [dict(row) for row in connection.execute(query).mappings()]
        if name is not None and not rows:
            raise no_page(name)
        return sorted(rows, key=lambda row: (row["name_key"] != _key(INDEX), row["name_key"], row["name"]))

    @staticmethod
    def _head(row: dict) -> dict:
        return {"name": row["name"], "size": len(row["text"].encode("utf-8")), "version": row["version"],
                "updated_by": row["updated_by"], "updated_at": row["updated_at"]}

    def listing(self) -> dict:
        return {"pages": [self._head(row) for row in self._rows()]}

    def read(self, arguments, *, agents: bool = True) -> dict:
        """library_wiki_read; agents=False is the user's view (full addresses, no placeholders)."""
        allowed = {"page", "anchor", "start_line", "search", "history", "before", "version"}
        if not isinstance(arguments, dict) or not arguments.keys() <= allowed:
            raise invalid("library_wiki_read takes page (with anchor, start_line, history, before or version) or search.")
        look = _Look(self.library.list())
        if arguments.get("search") is not None:
            return self._search(arguments["search"], look, agents)
        if arguments.get("page") is None:
            if any(value is not None for value in arguments.values()):
                raise invalid("anchor, start_line, history, before and version go with page.")
            index = self._chunk(INDEX, look, None, None) if any(row["name_key"] == _key(INDEX) for row in self._rows()) else None
            return {"index": index, **self.listing()}
        if arguments.get("history"):
            return self.history(arguments["page"], arguments.get("before"))
        if arguments.get("version") is not None:
            return self.version(arguments["page"], arguments["version"], look if agents else None)
        return self._chunk(arguments["page"], look, arguments.get("anchor"), arguments.get("start_line"))

    def _chunk(self, name, look: _Look, anchor, start_line) -> dict:
        row = self._tracked(self._rows(name), look)[0]
        lines, _ = _split(look.masked(row["text"], row["version"]))
        if anchor is not None:
            if start_line is not None or not isinstance(anchor, str) or not anchor.strip():
                raise invalid("anchor is an id or heading text, without start_line.")
            start, stop = _section(lines, anchor.strip())
        else:
            if start_line is not None and (type(start_line) is not int or not 1 <= start_line <= len(lines)):
                raise invalid(f"start_line is 1-{len(lines)}.")
            start, stop = (start_line or 1) - 1, len(lines)
        text, end, cut = _lines(lines, start, stop)
        return {"page": row["name"], "version": row["version"], "updated_by": row["updated_by"], "updated_at": row["updated_at"],
                "total_lines": len(lines), "start_line": start + 1, "end_line": end, "text": text,
                "next_start_line": end + 1 if end < stop else None, **({"truncated": True} if cut else {})}

    def page(self, name) -> dict:
        """The user's page: the whole text, every file link's state (ok, hidden, missing) by folder/path."""
        look = _Look(self.library.list())
        row = self._tracked(self._rows(name), look)[0]
        raws = {(folder, path) for *_, (folder, path, _) in _raws(row["text"])}
        links = {f"{folder}/{path}": look.state(folder, path) for folder, path in raws}
        dirs = sorted(f"{f}/{p}" for f, p in raws if look.state(f, p) != "missing" and os.path.isdir(resolve(look.by_name[f], p, agents=False)))
        return {key: row[key] for key in ("id", "name", "version", "text", "created_by", "created_at", "updated_by", "updated_at")} | {"links": links, "dirs": dirs}

    def _search(self, query, look: _Look, agents: bool) -> dict:
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise invalid("search is 1-200 characters.")
        terms, hits = query.casefold().split(), []
        for row in self._tracked(self._rows(), look):
            text = look.masked(row["text"], row["version"]) if agents else row["text"]
            for number, line in enumerate(text.split("\n"), 1):
                if all(term in line.casefold() for term in terms):
                    hits.append({"page": row["name"], "line": number, "text": line.strip()[:SNIPPET]})
                    if len(hits) >= SEARCH_MAX:
                        return {"hits": hits, "truncated": True}
        return {"hits": hits, "truncated": False}

    def _history_of(self, connection, name) -> str:
        """The page of that name, else the one most recently deleted under it."""
        key = _key(name) if isinstance(name, str) else ""
        found = connection.execute(select(W.c.id).where(W.c.name_key == key)).scalar() or connection.execute(
            select(H.c.page_id).where(H.c.name_key == key, H.c.op == "delete").order_by(H.c.id.desc()).limit(1)).scalar()
        if found is None:
            raise no_page(name)
        return found

    def history(self, name, before=None) -> dict:
        if before is not None and type(before) is not int:
            raise invalid("before is a version number.")
        with self.store.transaction() as connection:
            query = select(H.c.version, H.c.op, H.c.name, H.c.client, H.c.time).where(H.c.page_id == self._history_of(connection, name))
            if before is not None:
                query = query.where(H.c.version < before)
            rows = [dict(row) for row in connection.execute(query.order_by(H.c.version.desc()).limit(HISTORY_MAX + 1)).mappings()]
        return {"page": name, "versions": rows[:HISTORY_MAX], "more": len(rows) > HISTORY_MAX}

    @staticmethod
    def _rebuild(connection, page_id: str, version) -> dict:
        if type(version) is not int:
            raise invalid("version is a version number.")
        rows = connection.execute(select(H).where(H.c.page_id == page_id, H.c.version >= version).order_by(H.c.version.desc())).mappings().all()
        if not rows or rows[-1]["version"] != version:
            raise HubError("not_found", f"No version {version}.", 404)
        text = ""
        for row in rows:
            text = row["text"] if row["text"] is not None else _apply(text, row["delta"])
        return dict(rows[-1], text=text)

    def version(self, name, version, look: _Look | None = None) -> dict:
        """One version in full; for Agents (look given) with the addresses they cannot read masked."""
        with self.store.transaction() as connection:
            row = self._rebuild(connection, self._history_of(connection, name), version)
        text = look.masked(row["text"], version) if look else row["text"]
        return {"page": name, "version": version, "op": row["op"], "name": row["name"], "client": row["client"], "time": row["time"], "text": text}

    # ----- writing (library_wiki_write; the user's restore and delete) -----

    def write(self, arguments, client: str | None) -> dict:
        forms = {"create": {"page", "text"}, "edit": {"page", "base_version", "text", "anchor", "old", "new"},
                 "rename": {"page", "base_version", "new_name"}, "delete": {"page", "base_version"}}
        op = arguments.get("op") if isinstance(arguments, dict) else None
        if op not in forms or not arguments.keys() - {"op"} <= forms[op]:
            raise invalid("op is create {page, text}, edit {page, base_version, text | anchor + text | old + new}, "
                          "rename {page, base_version, new_name} or delete {page, base_version}.")
        if op != "create" and type(arguments.get("base_version")) is not int:
            raise invalid("base_version is the version you read.")
        client, look = client or "unknown", _Look(self.library.list())
        if op == "rename":
            return self._rename(arguments, client)
        if op == "delete":
            return self._delete(arguments["page"], client, arguments["base_version"])
        name = _name(arguments.get("page"))
        current = None if op == "create" else self._tracked(self._rows(name), look)[0]
        if current is not None and current["version"] != arguments["base_version"]:
            raise self._conflict(current)
        checked: dict = {}
        draft = self._draft(arguments, current, look)
        self._check_files(draft[2], look, checked)
        with self.store.transaction(write=True) as connection:
            if op == "create":
                if connection.execute(select(W.c.name).where(W.c.name_key == _key(name))).first():
                    raise refused([f"A page named {name} exists."])
                row = None
            else:
                row = connection.execute(select(W).where(W.c.name_key == _key(name))).mappings().first()
                if row is None:
                    raise no_page(name)
                if row["version"] != arguments["base_version"]:
                    raise self._conflict(row)
                row = dict(row)
            text, errors, files, links, wanted = self._draft(arguments, row, look)
            errors += self._check_files(files, look, checked) + self._check_pages(connection, links, name, wanted, look)
            if errors:
                raise refused(errors)
            prints = dict(row["prints"] if row else {}, **{f"{f}/{p}": checked[f"{f}/{p}"] for f, p in files if checked.get(f"{f}/{p}")})
            now = _now()
            page = dict(row or {"id": str(uuid4()), "name": name, "version": 0, "created_by": client, "created_at": now},
                        text=text, prints=prints, updated_by=client, updated_at=now)
            page["version"] += 1
            if row is None:
                connection.execute(insert(W).values(name_key=_key(name), **page))
            else:
                connection.execute(update(W).where(W.c.id == page["id"]).values(text=text, prints=prints, version=page["version"],
                                                                                updated_by=client, updated_at=now))
            _record(connection, page, op, client)
        unreadable = [n for n, (*_, (folder, path, _)) in enumerate(_raws(text), 1) if look.state(folder, path) != "ok"]
        return {"page": name, "version": page["version"], "unavailable": unreadable}

    @staticmethod
    def _conflict(row: dict) -> HubError:
        return HubError("version_conflict", f"{row['name']} is at version {row['version']}; read it again and use that base_version.", 409)

    @staticmethod
    def _draft(arguments: dict, row: dict | None, look: _Look) -> tuple[str, list[str], set, set, str]:
        """The text a create or edit asks for, from the page as it is now (as the Agent read it, masked); the file links it adds,
        compared in that masked text, so a hidden address an Agent writes is new and refused like a missing one."""
        current, version = (row["text"], row["version"]) if row else ("", None)
        seen = look.masked(current, version) if row else ""
        if "old" in arguments or "new" in arguments:
            if not (isinstance(arguments.get("old"), str) and arguments["old"] and isinstance(arguments.get("new"), str)) or "text" in arguments:
                raise invalid("old and new go together, without text.")
            if (count := seen.count(arguments["old"])) != 1:
                raise refused([f"old appears {count} times in the page as read; it must appear once."])
            wanted = seen.replace(arguments["old"], arguments["new"])
        elif arguments.get("anchor") is not None:
            lines, trailing = _split(seen)
            if not isinstance(arguments["anchor"], str) or not arguments["anchor"].strip():
                raise invalid("anchor is an id or heading text.")
            start, stop = _section(lines, arguments["anchor"].strip())
            if _lines(lines, start, stop) != ("\n".join(lines[start:stop]), stop, False):
                raise refused(["This section is longer than one read (about 32 KiB); edit it with old + new or the whole text."])
            replaced = lines[:start] + _split(_body(arguments.get("text")))[0] + lines[stop:]
            wanted = "\n".join(replaced) + ("\n" if trailing else "")
        else:
            wanted = _body(arguments.get("text"))
        out, last, errors, kept = [], 0, [], _raws(current)
        errors += [f"{token}: link files only as [text](library:<folder>/<path>); other library: or unavailable: text is refused."
                   for token in sorted(_strays(wanted) - _strays(seen))]
        links = []
        for start, end, dest in _slots(wanted):  # every file link stored in one encoding, a placeholder as the link it keeps
            if (match := _PLACEHOLDER.fullmatch(_bare(dest))) is not None:
                if version is None or int(match.group(1)) != version or not 1 <= int(match.group(2)) <= len(kept):
                    errors.append(f"{_bare(dest)} keeps no link here: placeholders stay only in the page and version they were read from.")
                    continue
                folder, path, fragment = kept[int(match.group(2)) - 1][3]
            elif (found := _raw(dest)) is not None:
                if _ESCAPED.search(dest) or _bare(dest).endswith("\\"):
                    errors.append(f"{_bare(dest)[:120]}: write backslashes and & in file links percent-encoded (%5C, %26).")
                    continue
                folder, path, fragment = found
            else:
                continue
            out += [wanted[last:start], _dest(folder, path, fragment, dest.startswith("<"))]
            links.append((folder, path))
            last = end
        text = _body("".join(out) + wanted[last:])
        if not errors and not _settled(text, links, _strays(seen)):
            errors.append("A file link here would not read as one link once stored: close each [text](library:…) and keep it outside other links.")
        files = {found[:2] for *_, found in _raws(wanted)} - {found[:2] for *_, found in _raws(seen)}
        return text, errors, files, _page_links(wanted) - _page_links(seen), wanted  # page links, too, as the Agent sees them

    @staticmethod
    def _check_files(files: set, look: _Look, checked: dict) -> list[str]:
        """A new file link must be readable by the writing Agent (as library_read or library_browse reads it); a file's
        fingerprint is kept. Hidden and missing read the same."""
        errors = []
        for folder, path in sorted(files):
            key = f"{folder}/{path}"
            if key not in checked:
                checked[key] = False
                try:
                    target = resolve(look.by_name[folder], path) if folder in look.by_name else None
                    if target is not None:
                        home = look.by_name[folder]["id"]
                        checked[key] = dict(fingerprint(target), folder_id=home) if os.path.isfile(target) else {"folder_id": home}
                except (HubError, OSError):
                    pass
            if checked[key] is False:
                errors.append(f"library:{_encode(folder)}/{_encode(path)} was not found.")
        return errors

    @staticmethod
    def _check_pages(connection, links: set, name: str, mine: str, look: _Look) -> list[str]:
        """Pages and anchors, checked in the text the Agent sees (masked), so no hidden address answers a guess."""
        errors = []
        for target, anchor in sorted(links, key=lambda link: (link[0] or "", link[1] or "")):
            other = None if target is None or _key(target) == _key(name) else \
                connection.execute(select(W.c.text, W.c.version).where(W.c.name_key == _key(target))).first()
            if target is not None and _key(target) != _key(name) and other is None:
                errors.append(f"[[{target}]]: no page named {target}.")
                continue
            body = look.masked(other.text, other.version) if other else mine
            if anchor is not None:
                try:
                    _section(_split(body)[0], anchor)
                except HubError:
                    errors.append(f"[[{target or name}#{anchor}]]: no anchor {anchor} in {target or name}.")
        return errors

    def _rename(self, arguments: dict, client: str) -> dict:
        name, new = arguments.get("page"), _name(arguments.get("new_name"), "new_name")
        with self.store.transaction(write=True) as connection:
            row = connection.execute(select(W).where(W.c.name_key == _key(name if isinstance(name, str) else ""))).mappings().first()
            if row is None:
                raise no_page(name)
            if row["version"] != arguments["base_version"]:
                raise self._conflict(row)
            if new == row["name"] or connection.execute(select(W.c.id).where(W.c.name_key == _key(new), W.c.id != row["id"])).first():
                raise refused([f"A page named {new} exists."])
            relinked, now = [], _now()
            for other in connection.execute(select(W)).mappings().all():
                page = dict(other)
                if other["id"] == row["id"]:
                    page.update(name=new, text=_relink(other["text"], _key(row["name"]), new))
                elif _links_to(other["text"], _key(row["name"])):
                    page["text"] = _relink(other["text"], _key(row["name"]), new)
                    relinked.append(other["name"])
                else:
                    continue
                if not _settled(page["text"], [f for *_, f in _raws(other["text"])], _strays(other["text"])):
                    raise refused([f"Relinking {other['name']} would change its file links; rename to a plainer name."])
                page.update(version=other["version"] + 1, updated_by=client, updated_at=now)
                connection.execute(update(W).where(W.c.id == page["id"]).values(name=page["name"], name_key=_key(page["name"]), text=page["text"],
                                                                                version=page["version"], updated_by=client, updated_at=now))
                _record(connection, page, "rename" if other["id"] == row["id"] else "edit", client)
                if other["id"] == row["id"]:
                    version = page["version"]
        return {"page": new, "version": version, "relinked": relinked}

    def _delete(self, name, client: str, base_version: int | None) -> dict:
        """An Agent's delete (base_version given) is refused while other pages link here; the user's is not."""
        with self.store.transaction(write=True) as connection:
            row = connection.execute(select(W).where(W.c.name_key == _key(name if isinstance(name, str) else ""))).mappings().first()
            if row is None:
                raise no_page(name)
            if base_version is not None:
                if row["version"] != base_version:
                    raise self._conflict(row)
                linking = sorted(other.name for other in connection.execute(select(W.c.name, W.c.text).where(W.c.id != row["id"]))
                                 if _links_to(other.text, row["name_key"]))
                if linking:
                    raise refused([f"These pages link to {row['name']}: {', '.join(linking)}."])
            connection.execute(delete(W).where(W.c.id == row["id"]))
            _record(connection, dict(row, version=row["version"] + 1), "delete", client)
        return {"deleted": row["name"]}

    def remove(self, name) -> None:
        self._delete(name, "user", None)

    def restore(self, name, version) -> dict:
        """The user writes an old version back as the newest, under the current name; links are not checked again and the
        page's fingerprints (kept for every file it ever linked) still find moved files."""
        with self.store.transaction(write=True) as connection:
            row = connection.execute(select(W).where(W.c.name_key == _key(name if isinstance(name, str) else ""))).mappings().first()
            if row is None:
                raise no_page(name)
            old, now = self._rebuild(connection, row["id"], version), _now()
            page = dict(row, text=old["text"], version=row["version"] + 1, updated_by="user", updated_at=now)
            connection.execute(update(W).where(W.c.id == row["id"]).values(text=page["text"], version=page["version"], updated_by="user", updated_at=now))
            _record(connection, page, "restore", "user")
        return {"page": row["name"], "version": page["version"]}
