"""Small, strict machine settings. No provider or credential initialization."""

from __future__ import annotations

import os
import re
import secrets
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .errors import HubError
from .paths import RuntimePaths


class StartupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    schema_version: Literal[1] = 1
    host: Literal["127.0.0.1", "localhost", "::1"] = "127.0.0.1"
    port: int = Field(default=8766, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_version(cls, value):
        if type(value) is not int or value != 1:
            raise ValueError("Invalid schema version")
        return value


class _UniqueKeyLoader(yaml.SafeLoader):
    """Do not silently discard duplicated settings in a YAML mapping."""


def _mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ValueError("Duplicate setting")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load_settings(paths: RuntimePaths) -> StartupSettings:
    paths.validate()
    try:
        if not paths.config.exists():
            fd = paths.open_file(paths.config, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                yaml.safe_dump(StartupSettings().model_dump(), stream, sort_keys=False)
                stream.flush()
                os.fsync(stream.fileno())
        fd = paths.open_file(paths.config, os.O_RDONLY)
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            content = stream.read(65537)
            if len(content) > 65536:
                raise ValueError("Settings too large")
            value = yaml.load(content, Loader=_UniqueKeyLoader)
        return StartupSettings.model_validate(value)
    except HubError:
        raise
    except (OSError, ValueError, TypeError, yaml.YAMLError, ValidationError):
        raise HubError("invalid_settings", "Startup settings are invalid.", 400) from None


_TOKEN = re.compile(r"[0-9a-f]{64}\Z")


def load_token(paths: RuntimePaths) -> str:
    """The token of the web UI and the window: created once per data directory (0600); rotate by deleting the file."""
    path = paths.admin_token
    try:
        if not path.exists():
            fd = paths.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            token = secrets.token_hex(32)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(token + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            return token
        fd = paths.open_file(path, os.O_RDONLY)
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            token = stream.read(4096).strip()
        if not _TOKEN.fullmatch(token):
            raise ValueError("Invalid token")
        return token
    except HubError:
        raise
    except (OSError, ValueError):
        raise HubError("invalid_token_file", "Access token file is invalid.", 400) from None
