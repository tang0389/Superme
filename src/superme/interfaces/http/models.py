"""Request shapes. The registry independently enforces resource invariants."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, with_config


ResourceType = Literal["mcp", "skill", "api", "tool"]
Capability = Literal["generate", "decide", "embed", "rerank"]
ResourceName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
Description = Annotated[str, Field(max_length=500)]
CredentialReference = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
]
PositiveVersion = Annotated[int, Field(strict=True, gt=0)]


def _query_version(value: str) -> int:
    # Query parameters are strings. Reject floating-point and boolean spellings
    # before converting to the same strict version type used by JSON requests.
    if not isinstance(value, str) or re.fullmatch(r"[0-9]+", value) is None:
        raise ValueError("Invalid version.")
    return int(value)


QueryVersion = Annotated[PositiveVersion, BeforeValidator(_query_version)]


class ResourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: ResourceType
    name: ResourceName
    description: Description = ""
    enabled: bool = False
    capabilities: list[Capability] = Field(default_factory=list)
    credential_ref: CredentialReference | None = None


@with_config(ConfigDict(extra="forbid", strict=True))
class ResourceChanges(TypedDict, total=False):
    name: ResourceName
    description: Description
    enabled: bool
    capabilities: list[Capability]
    credential_ref: CredentialReference | None


class DisplayOrder(BaseModel):
    """The order the Resources page shows one list in (resource ids of a type, or a connection's endpoint names)."""
    model_config = ConfigDict(extra="forbid", strict=True)

    name: Annotated[str, StringConstraints(pattern=r"^(mcp|api|skill|tool|endpoints:[0-9a-f-]{36})$")]
    keys: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(max_length=2000)


class ResourcePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_version: PositiveVersion
    changes: Annotated[ResourceChanges, Field(min_length=1)]


class MCPCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: ResourceName
    description: Description = ""
    config: dict[str, Any]


class MCPImport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    document: dict[str, Any]


class MCPVersion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_version: PositiveVersion


class MCPPatch(MCPVersion):
    name: ResourceName | None = None
    description: Description | None = None
    config: dict[str, Any] | None = None


class MCPServerPatch(MCPPatch):
    keep_secrets: bool = False  # the saved secrets may go to a new host


class MCPTools(MCPVersion):
    selected_tools: Annotated[list[str], Field(max_length=256)]


class MCPEnabled(MCPVersion):
    enabled: bool


class ToolCreate(MCPCreate):  # config = {file, function, interpreter?, cwd?, env?}
    pass


class ToolFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    file: Annotated[str, Field(min_length=1, max_length=4096)]


Secret = Annotated[str, Field(min_length=1, max_length=8192)]


class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: ResourceName
    secret: Secret


class CredentialPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: ResourceName | None = None
    secret: Secret | None = None


class APICreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: ResourceName
    description: Description = ""
    base_url: str
    auth: dict[str, Any]
    headers: dict[str, Any] = Field(default_factory=dict)
    endpoints: list[Any] = Field(default_factory=list)


class APIPatch(MCPVersion):
    name: ResourceName | None = None
    description: Description | None = None
    base_url: str | None = None
    auth: dict[str, Any] | None = None
    headers: dict[str, Any] | None = None
    endpoints: list[Any] | None = None
    keep_secrets: bool = False  # the saved credential may go to a new host


class APITest(MCPVersion):
    endpoint: Annotated[str, Field(min_length=1, max_length=64)]


class SkillCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: Annotated[str, Field(min_length=1, max_length=4096)]


MemoryText = Annotated[str, Field(min_length=1, max_length=4000)]
MemoryTags = Annotated[list[Annotated[str, Field(min_length=1, max_length=32)]], Field(max_length=10)]
MemoryDetails = Annotated[list[dict[str, Any]], Field(max_length=20)]  # validated by kind in core/memory.py
EntryIds = Annotated[list[Annotated[str, Field(max_length=36)]], Field(max_length=50)]


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: Annotated[str, Field(min_length=1, max_length=120)]
    approach: MemoryText
    outcome: Annotated[str, Field(max_length=4000)] = ""
    scope: Annotated[str, Field(min_length=1, max_length=200)]
    tags: MemoryTags = Field(default_factory=list)
    verified: bool = False
    details: MemoryDetails = Field(default_factory=list)


class MemoryPatch(MCPVersion):
    title: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    approach: MemoryText | None = None
    outcome: Annotated[str, Field(max_length=4000)] | None = None
    scope: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    tags: MemoryTags | None = None
    verified: bool | None = None
    pinned: bool | None = None
    suppressed: bool | None = None
    details: MemoryDetails | None = None


class TopicCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: Annotated[str, Field(min_length=1, max_length=80)]
    description: Annotated[str, Field(min_length=1, max_length=200)]
    summary: Annotated[str, Field(max_length=4000)] = ""


class TopicPatch(MCPVersion):
    title: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    description: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    summary: Annotated[str, Field(max_length=4000)] | None = None
    add: EntryIds | None = None
    remove: EntryIds | None = None


class EndpointRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    resource_id: Annotated[str, Field(min_length=1, max_length=64)]
    endpoint: Annotated[str, Field(min_length=1, max_length=80)]


class SemanticConfig(MCPVersion):
    embedding: EndpointRef
    rerank: EndpointRef | None = None


Weight = Annotated[float, Field(ge=0, le=1, strict=False)]
Threshold = Annotated[float, Field(ge=0.5, le=0.99, strict=False)]


class RankingConfig(MCPVersion):
    keyword_weight: Weight
    semantic_weight: Weight
    min_similarity: Annotated[float, Field(ge=0, le=0.9, strict=False)]
    duplicate_threshold: Threshold
    recency_weight: Weight
    half_life_days: Annotated[int, Field(ge=7, le=3650)]
    top_k: Annotated[int, Field(ge=1, le=20)]


class ClientEnabled(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    enabled: bool


RulePaths = Annotated[list[Annotated[str, Field(min_length=1, max_length=512)]], Field(max_length=200)]


class LibraryFolderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: Annotated[str, Field(min_length=1, max_length=4096)]
    name: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    description: Annotated[str, Field(max_length=500)] | None = None
    excluded: RulePaths | None = None


class LibraryFolderPatch(MCPVersion):
    name: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    description: Annotated[str, Field(max_length=500)] | None = None
    excluded: RulePaths | None = None
    included: RulePaths | None = None


class LibraryHidden(MCPVersion):
    path: Annotated[str, Field(max_length=4096)]
    hidden: bool


class ExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    query: Annotated[str, Field(min_length=1, max_length=200)]
    scope: Annotated[str, Field(max_length=200)] | None = None
    tags: MemoryTags | None = None
    limit: Annotated[int, Field(ge=1, le=20)] | None = None
