"""YAML from a file someone else may have written: bounded in size, and no aliases, whose nesting can grow without bound."""

from __future__ import annotations

import yaml


class _Loader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.events.AliasEvent):
            raise yaml.YAMLError("aliases are not supported")
        return super().compose_node(parent, index)


def load(text: str, limit: int):
    """The document, or yaml.YAMLError for anything this cannot or will not read."""
    if len(text) > limit:
        raise yaml.YAMLError("document too large")
    try:
        return yaml.load(text, _Loader)  # noqa: S506 (a SafeLoader)
    except (ValueError, OverflowError, RecursionError) as exc:  # an impossible date, a number too long, nesting too deep
        raise yaml.YAMLError("unreadable document") from exc
