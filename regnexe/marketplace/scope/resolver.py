"""Merge each scope's ``enabled.yml`` into one enabled/disabled decision per plugin."""

from __future__ import annotations

from regnexe.marketplace.scope.scope import ScopedEnabledState


class ScopeResolver:
    """Priority is deliberately not hardcoded: callers pass layers already ordered from lowest
    to highest priority, and a later layer's key overrides an earlier layer's same key. Which
    scope should win is a harness (CLI) wiring decision, not the framework's.
    """

    def resolve(self, layers: list[ScopedEnabledState]) -> dict[str, bool]:
        result: dict[str, bool] = {}
        for layer in layers:
            if layer.enabled:
                result.update(layer.enabled)
        return result

    def is_enabled(self, resolved: dict[str, bool], global_id: str) -> bool:
        """A plugin never mentioned in any ``enabled.yml`` defaults to enabled -- declaring
        nothing means "no opinion", not "off"."""
        return resolved.get(global_id, True)
