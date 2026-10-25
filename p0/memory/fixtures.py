"""Deterministic model adapters; imported only after probe storage is configured.

These fixtures implement Mem0 2.2.1's actual additive extraction response and
embedding interfaces. They do not implement a memory store or search engine.
"""
from __future__ import annotations

import hashlib
import json
import math
import re

from mem0.embeddings.base import EmbeddingBase
from mem0.llms.base import LLMBase

DIMENSIONS = 384
PROVIDER = "subergar_p0_offline"


class OfflineLLM(LLMBase):
    """Extract the single submitted fact from the real SDK-generated prompt."""

    def generate_response(
        self, messages, response_format=None, tools=None, tool_choice="auto", **kwargs
    ):
        if tools or response_format != {"type": "json_object"}:
            raise ValueError("P0 fixture supports only Mem0 additive JSON extraction")
        prompt = messages[-1]["content"]
        marker = "## New Messages\n"
        if marker not in prompt:
            raise ValueError("Unsupported Mem0 extraction prompt; review installed version")
        new_messages = prompt.split(marker, 1)[1].split("\n\n## Observation Date", 1)[0]
        # Mem0 parse_messages() prefixes each submitted message with its role.
        if not new_messages.startswith("user: "):
            raise ValueError("P0 fixture expects one user message")
        text = new_messages.removeprefix("user: ").strip()
        if not text:
            raise ValueError("P0 fixture received empty text")
        return json.dumps({"memory": [{"id": "0", "text": text}]}, ensure_ascii=False)


class OfflineEmbedding(EmbeddingBase):
    """Stable hashed token vectors, suitable for fixture assertions only."""

    def embed(self, text, memory_action=None):
        if memory_action not in {None, "add", "search", "update"}:
            raise ValueError("Unknown fixture embedding action")
        values = [0.0] * DIMENSIONS
        tokens = re.findall(r"\w+", text.casefold(), flags=re.UNICODE) or [text.casefold()]
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            # Two buckets reduce accidental one-token collisions in small probes.
            for offset in (0, 4):
                index = int.from_bytes(digest[offset:offset + 4], "big") % DIMENSIONS
                values[index] += 1.0
        norm = math.sqrt(sum(value * value for value in values))
        return [value / norm for value in values]

