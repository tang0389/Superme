"""P14: the tool map appended to Superme's MCP instructions.

The user's exposed tools by source (MCP servers, API endpoints by capability, Tools), built from what Superme has saved each
time a client starts a session, so agents whose clients load tools on demand know what exists and which words to search.
"""

from __future__ import annotations

import os.path
import re

HEADER = ("Tools from the user's own sources in Superme, listed by source. If your client loads tools on demand, search "
          "with these prefixes, names or capability words.")
# CORE_SCOPE §2: capability labels only describe an endpoint to the user and agents; their order and glosses are fixed.
CAPABILITIES = (("generate", "write or chat"), ("decide", "classify, judge or choose"), ("embed", "text to vectors"),
                ("rerank", "order candidates by relevance"), ("search", "search the web or a corpus"),
                ("other", "other or unlabelled endpoints"))
GLOSSES = dict(CAPABILITIES)
TEXT_LIMIT = 120
# A sentence ends at . ! ? before a capital letter (so "e.g. this" stays whole) or at CJK end punctuation.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])|(?<=[。！？])")
_WORD_GAP = 30  # cut back to a space only within this many characters (text without spaces, e.g. CJK, is cut hard)


def _text(value: str | None) -> str:
    """Whitespace collapsed; at most TEXT_LIMIT characters, cut at a word boundary with an ellipsis."""
    text = " ".join((value or "").split())
    if len(text) <= TEXT_LIMIT:
        return text
    cut = text[:TEXT_LIMIT - 1]
    space = cut.rfind(" ")
    if not text[TEXT_LIMIT - 1].isspace() and text[TEXT_LIMIT - 1] not in ".,;:!?)" and space >= len(cut) - _WORD_GAP:
        cut = cut[:space]  # drop the word the cut splits
    return cut.rstrip(" .,;:") + "…"


def _first_sentence(value: str | None) -> str:
    return _text(_SENTENCE_END.split(" ".join((value or "").split()), maxsplit=1)[0])


def _prefix(server_name: str, names: list[str]) -> str:
    """The longest common prefix of the server's tool names up to its last underscore, as `prefix_*`; the full name for one
    tool; the server name when the names share no such prefix."""
    if len(names) == 1:
        return names[0]
    common = os.path.commonprefix(names)
    common = common[:common.rfind("_") + 1]
    return common + "*" if common else " ".join(server_name.split())


def tool_map(servers: list[tuple[dict, dict]], endpoints: list[tuple[dict, dict]], functions: list[dict]) -> str:
    """The map text from MCPManager.exposed_tools(), APIGateway.exposed_endpoints() and ToolManager.exposed() (the same
    tools tools/list exposes); empty when there is nothing to list."""
    sections = []
    by_server: dict[str, tuple[dict, list[str]]] = {}
    for server, tool in servers:
        by_server.setdefault(server["id"], (server, []))[1].append(tool["gateway_name"])
    if by_server:
        lines = []
        for server, names in by_server.values():
            line = f"- {_prefix(server['name'], sorted(names))} ({len(names)} tool{'' if len(names) == 1 else 's'})"
            description = _text(server.get("description"))
            lines.append(f"{line}: {description}" if description else line)
        sections.append("MCP servers:\n" + "\n".join(sorted(lines, key=str.casefold)))
    by_capability: dict[str, list[str]] = {}
    for _connection, endpoint in endpoints:
        capability = endpoint.get("capability") if endpoint.get("capability") in GLOSSES else "other"
        by_capability.setdefault(capability, []).append(endpoint["gateway_name"])
    if by_capability:
        sections.append("Models (API endpoints, by capability):\n" + "\n".join(
            f"- {capability} ({gloss}): {', '.join(sorted(by_capability[capability]))}"
            for capability, gloss in CAPABILITIES if capability in by_capability))
    if functions:
        lines = []
        for item in sorted(functions, key=lambda item: item["tool"]["gateway_name"]):
            sentence = _first_sentence(item["tool"].get("description"))
            name = item["tool"]["gateway_name"]
            lines.append(f"- {name}: {sentence}" if sentence else f"- {name}")
        sections.append("Tools:\n" + "\n".join(lines))
    return "\n\n".join([HEADER, *sections]) if sections else ""
