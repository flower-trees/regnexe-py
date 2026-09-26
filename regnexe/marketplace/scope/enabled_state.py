"""Read and write one ``enabled.yml`` (``globalId -> enabled``)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import yaml

logger = logging.getLogger("regnexe.marketplace")


class EnabledStateLoader:
    """Parses one ``enabled.yml``::

        weather-tools@personal: false
        security-review@default: true

    A missing, empty or unparseable file is not an error -- it means the scope declared
    nothing, so an empty dict is returned.
    """

    def load(self, enabled_yml: str | Path) -> dict[str, bool]:
        path = Path(enabled_yml)
        if not path.exists():
            return {}
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            logger.warning("Failed to parse enabled.yml '%s': %s", path, exc)
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v).strip().lower() == "true" for k, v in raw.items()}


class EnabledStateWriter:
    """The write side of :class:`EnabledStateLoader`.

    Used by ``/plugin install|uninstall|enable|disable`` to persist the soft on/off switch
    (disable is not uninstall). Writes are read-modify-write of the whole file, atomic via
    temp file + rename, but concurrent writers to one file can still clobber each other.
    """

    def __init__(self) -> None:
        self._loader = EnabledStateLoader()

    def set_enabled(self, enabled_yml: str | Path, global_id: str, value: bool) -> None:
        """Sets ``global_id: value``, preserving every other key already in the file."""
        current = self._loader.load(enabled_yml)
        current[global_id] = value
        self._write(Path(enabled_yml), current)

    def remove(self, enabled_yml: str | Path, global_id: str) -> None:
        """Removes ``global_id`` entirely, leaving no ``false`` residue (used by uninstall)."""
        current = self._loader.load(enabled_yml)
        if global_id not in current:
            return
        del current[global_id]
        self._write(Path(enabled_yml), current)

    @staticmethod
    def _write(path: Path, content: dict[str, bool]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = yaml.safe_dump(
            content, default_flow_style=False, sort_keys=False, allow_unicode=True
        )
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)  # a crash mid-write leaves the old file intact
