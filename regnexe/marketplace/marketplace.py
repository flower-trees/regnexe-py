"""Marketplace protocol: the capability index behind every ``with_*()`` builder method."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from regnexe.marketplace.capability import CapabilityDescriptor
from regnexe.marketplace.plugin import PluginDescriptor

if TYPE_CHECKING:
    from regnexe.marketplace.loader.plugin_manager import PluginManager


class PluginConflictError(RuntimeError):
    """A plugin or capability id is already registered."""


@runtime_checkable
class Marketplace(Protocol):
    @property
    def version(self) -> int:
        """Bumped by every install/uninstall/enable/disable; agents rebuild their graph on change."""

    def install(self, plugin: PluginDescriptor) -> None: ...
    def uninstall(self, plugin_id: str) -> None: ...
    def enable(self, plugin_id: str) -> None: ...
    def disable(self, plugin_id: str) -> None: ...
    def search(self, query: str) -> list[CapabilityDescriptor]: ...
    def resolve(self, capability_id: str) -> CapabilityDescriptor: ...
    def find(self, capability_id: str) -> CapabilityDescriptor | None: ...
    def list_enabled(self) -> list[PluginDescriptor]: ...
    def load(self, manager: PluginManager) -> None: ...
