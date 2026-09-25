"""SimpleMarketplace -- in-memory registry; search returns every enabled capability."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from regnexe.marketplace.capability import CapabilityDescriptor
from regnexe.marketplace.marketplace import PluginConflictError
from regnexe.marketplace.plugin import PluginDescriptor

if TYPE_CHECKING:
    from regnexe.marketplace.loader.plugin_manager import PluginManager

logger = logging.getLogger("regnexe.marketplace")


class SimpleMarketplace:
    def __init__(self) -> None:
        self._plugins: dict[str, PluginDescriptor] = {}
        self._enabled: set[str] = set()
        self._capability_ids: set[str] = set()
        self._version = 0

    @property
    def version(self) -> int:
        return self._version

    # ------------------------------------------------------------------ mutate

    def install(self, plugin: PluginDescriptor) -> None:
        """Register a plugin, rejecting duplicate plugin/capability ids instead of overwriting.

        capability_id is what the model sees and echoes back, so a silent collision would make
        two unrelated capabilities indistinguishable. The check covers ids already installed
        *and* duplicates inside ``plugin`` itself (e.g. a ``tools/foo`` and a ``skills/foo`` in
        one plugin both compute ``<plugin_id>.foo``).
        """
        if plugin.plugin_id in self._plugins:
            raise PluginConflictError(f"Plugin already installed: {plugin.plugin_id}")
        seen_in_plugin: set[str] = set()
        for cap in plugin.capabilities:
            if cap.capability_id in self._capability_ids or cap.capability_id in seen_in_plugin:
                raise PluginConflictError(f"Capability id already registered: {cap.capability_id}")
            seen_in_plugin.add(cap.capability_id)
        self._capability_ids.update(seen_in_plugin)
        self._plugins[plugin.plugin_id] = plugin
        self._enabled.add(plugin.plugin_id)
        self._version += 1
        logger.debug("Installed plugin: %s", plugin.plugin_id)

    def uninstall(self, plugin_id: str) -> None:
        removed = self._plugins.pop(plugin_id, None)
        self._enabled.discard(plugin_id)
        if removed is not None:
            for cap in removed.capabilities:
                self._capability_ids.discard(cap.capability_id)
        self._version += 1

    def enable(self, plugin_id: str) -> None:
        if plugin_id in self._plugins:
            self._enabled.add(plugin_id)
            self._version += 1

    def disable(self, plugin_id: str) -> None:
        if plugin_id in self._enabled:
            self._enabled.discard(plugin_id)
            self._version += 1

    def load(self, manager: PluginManager) -> None:
        manager.install_to(self)

    # ------------------------------------------------------------------ query

    def search(self, query: str) -> list[CapabilityDescriptor]:
        # v1: query ignored -- return every capability of every enabled plugin
        return [cap for plugin in self.list_enabled() for cap in plugin.capabilities]

    def find(self, capability_id: str) -> CapabilityDescriptor | None:
        for plugin in self.list_enabled():
            for cap in plugin.capabilities:
                if cap.capability_id == capability_id:
                    return cap
        return None

    def resolve(self, capability_id: str) -> CapabilityDescriptor:
        cap = self.find(capability_id)
        if cap is None:
            raise KeyError(f"Capability not found: {capability_id!r}")
        return cap

    def list_enabled(self) -> list[PluginDescriptor]:
        return [p for pid, p in self._plugins.items() if pid in self._enabled]
