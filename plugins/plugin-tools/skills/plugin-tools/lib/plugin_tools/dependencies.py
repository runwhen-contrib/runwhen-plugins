"""Resolve direct requirements from real compiled versions supplied by the registry."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from runwhen_capability.plugin.deps import CompiledDependency, DependencyError, from_compiled
from runwhen_capability.plugin.semver import parse_version, satisfies, version_key

from plugin_tools.manifest import InvalidPlugin

MAX_DEPENDENCIES = 256
MAX_DEPENDENCY_BYTES = 16 * 1024 * 1024
_NAME = re.compile(r"^[a-z][a-z0-9-]{0,62}$")


@dataclass(frozen=True)
class DependencyCatalog:
    versions: dict[str, dict[str, dict]] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: Any = None) -> "DependencyCatalog":
        if raw is None:
            return cls()
        if not isinstance(raw, list):
            raise TypeError("dependencies must be a list of compiled plugin documents")
        if len(raw) > MAX_DEPENDENCIES:
            raise ValueError(f"dependencies has more than {MAX_DEPENDENCIES} documents")
        try:
            encoded = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
            size = len(encoded.encode("utf-8"))
        except (TypeError, ValueError, RecursionError, UnicodeError):
            raise ValueError("dependencies must contain JSON compiled plugin documents") from None
        if size > MAX_DEPENDENCY_BYTES:
            raise ValueError(f"dependencies exceeds {MAX_DEPENDENCY_BYTES} bytes")
        versions: dict[str, dict[str, dict]] = {}
        documents: dict[tuple[str, str], dict] = {}
        for doc in raw:
            if not isinstance(doc, dict):
                raise TypeError("dependencies entries must be compiled plugin documents")
            plugin = doc.get("plugin")
            if doc.get("apiVersion") != "runwhen.com/compiled-plugin/v1" or not isinstance(
                plugin, dict
            ):
                raise TypeError("dependencies entries must be compiled plugin documents")
            name, version = plugin.get("name"), plugin.get("version")
            if not isinstance(name, str) or not _NAME.fullmatch(name):
                raise ValueError("dependencies compiled plugin name is invalid")
            try:
                parse_version(version)
            except ValueError as exc:
                raise ValueError(
                    f"dependencies compiled plugin version is invalid: {exc}"
                ) from None
            identity = (name, version)
            previous = documents.get(identity)
            if previous is not None and previous != doc:
                raise ValueError(
                    f"dependencies has conflicting definitions for {identity[0]}@{identity[1]}"
                )
            documents[identity] = doc
            versions.setdefault(name, {})[version] = doc
        return cls(versions)

    def resolve(self, requires: Mapping[str, str]) -> dict[str, CompiledDependency]:
        selected: dict[str, CompiledDependency] = {}
        for name, requirement in requires.items():
            if name == "platform":
                continue
            try:
                compatible = [
                    version
                    for version in self.versions.get(name, {})
                    if satisfies(version, requirement)
                ]
                version = max(compatible, key=version_key) if compatible else None
            except ValueError as exc:
                raise InvalidPlugin(f"plugin.yaml requires {name!r}: {exc}") from None
            if version is None:
                raise InvalidPlugin(
                    f"plugin.yaml requires {name!r} at {requirement!r}, but no compatible registered "
                    "dependency definition was supplied; sync its source first"
                )
            try:
                selected[name] = from_compiled(self.versions[name][version])
            except DependencyError as exc:
                raise InvalidPlugin(f"registered dependency {name}@{version}: {exc}") from None
        return selected
