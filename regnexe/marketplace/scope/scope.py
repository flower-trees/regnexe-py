"""Where an ``enabled.yml`` declaration came from."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Scope(Enum):
    """Only USER and PROJECT have a concrete on-disk home (``~/.rex/enabled.yml`` and
    ``<project>/.rex/enabled.yml``). LOCAL and MANAGED are reserved for later; the enum does
    not encode a priority order -- see :class:`ScopeResolver`.
    """

    MANAGED = "managed"
    PROJECT = "project"
    LOCAL = "local"
    USER = "user"


@dataclass(frozen=True)
class ScopedEnabledState:
    """One scope's enabled/disabled declarations, parsed from that scope's ``enabled.yml``.

    Keys are the installer's choice of global id (``<plugin-id>@<marketplace-name>``,
    mirroring Claude Code); the resolver treats them as opaque strings.
    """

    scope: Scope
    enabled: dict[str, bool] = field(default_factory=dict)
