"""Filesystem-only install/uninstall for the local-path plugin cache."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from regnexe.marketplace.loader.manifest_loader import ManifestPluginLoader

logger = logging.getLogger("regnexe.marketplace")

_HASH_LENGTH = 12


@dataclass(frozen=True)
class InstallResult:
    plugin_id: str
    hash: str
    installed_path: Path
    already_present: bool


class PluginCacheInstaller:
    """Copies plugins into a content-addressed cache under a ``marketplaces/<name>/`` root::

        marketplaces/<name>/
        ├── plugins/                 # the "installable" listing -- never touched here
        └── cache/
            └── <plugin-id>/
                ├── CURRENT          # plain text: the active hash
                └── <hash>/          # SHA-256 of the source content, first 12 hex chars

    Only local paths are supported (no remote fetch). Install is idempotent: re-installing
    identical content only refreshes ``CURRENT``. Uninstall is immediate and total.

    No CLI/session concept lives here: the caller does argument parsing and scope-to-path
    resolution; this class only does the copy/hash/pointer bookkeeping.
    """

    def __init__(self) -> None:
        self._manifest_loader = ManifestPluginLoader()

    def install(self, source: str | Path, marketplace_root: str | Path) -> InstallResult:
        """Copy ``source`` to ``cache/<plugin-id>/<hash>/`` and point ``CURRENT`` at it.

        ``source`` must carry a ``plugin.yaml`` or ``.claude-plugin/plugin.json`` manifest.
        """
        source = Path(source)
        if not source.is_dir():
            raise ValueError(f"Install source is not a directory: {source}")
        # Resolve a symlinked *root* up front: a walk only follows links met during
        # recursion, so a symlinked source (e.g. plugins/<id> -> a real external plugin)
        # would otherwise hash and copy nothing (the hash of empty input, e3b0c44298fc).
        resolved = source.resolve()
        manifest = self._manifest_loader.load_manifest(resolved)
        if manifest is None:
            raise ValueError(f"No plugin.yaml / .claude-plugin/plugin.json found under: {source}")
        plugin_id = manifest.plugin_id or resolved.name

        content_hash = self._content_hash(resolved)
        plugin_cache = Path(marketplace_root) / "cache" / plugin_id
        version_dir = plugin_cache / content_hash
        already_present = version_dir.is_dir()
        if not already_present:
            plugin_cache.mkdir(parents=True, exist_ok=True)
            # Copy aside, then rename: an interrupted copy never leaves a half-filled
            # directory that a later install would mistake for a complete cached version.
            staging = plugin_cache / f".{content_hash}.{uuid.uuid4().hex[:8]}.tmp"
            try:
                self._copy_tree(resolved, staging)
                os.replace(staging, version_dir)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
            logger.info("Installed plugin '%s' (%s) into %s", plugin_id, content_hash, version_dir)
        else:
            logger.info(
                "Plugin '%s' (%s) already cached -- refreshing CURRENT only",
                plugin_id,
                content_hash,
            )
        self._write_current(plugin_cache, content_hash)
        return InstallResult(plugin_id, content_hash, version_dir, already_present)

    def uninstall(self, marketplace_root: str | Path, plugin_id: str) -> bool:
        """Delete ``cache/<plugin_id>/`` entirely -- ``CURRENT`` and every historical hash.

        Returns False (not an error) when nothing was installed under that id.
        """
        plugin_cache = Path(marketplace_root) / "cache" / plugin_id
        if not plugin_cache.is_dir():
            return False
        shutil.rmtree(plugin_cache)
        logger.info("Uninstalled plugin '%s' from %s", plugin_id, marketplace_root)
        return True

    def resolve_current(self, marketplace_root: str | Path, plugin_id: str) -> Path | None:
        """The ``<hash>/`` directory ``cache/<plugin_id>/CURRENT`` names, or None."""
        plugin_cache = Path(marketplace_root) / "cache" / plugin_id
        current = plugin_cache / "CURRENT"
        if not current.is_file():
            return None
        try:
            resolved = plugin_cache / current.read_text(encoding="utf-8").strip()
        except OSError as exc:
            logger.warning(
                "Failed to read CURRENT for '%s' under %s: %s", plugin_id, marketplace_root, exc
            )
            return None
        return resolved if resolved.is_dir() else None

    def list_installed_ids(self, marketplace_root: str | Path) -> list[str]:
        """Plugin ids under ``cache/`` that currently resolve to a valid version."""
        cache_root = Path(marketplace_root) / "cache"
        if not cache_root.is_dir():
            return []
        return sorted(
            p.name
            for p in cache_root.iterdir()
            if p.is_dir()
            and not p.name.startswith(".")
            and self.resolve_current(marketplace_root, p.name) is not None
        )

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _write_current(plugin_cache: Path, content_hash: str) -> None:
        plugin_cache.mkdir(parents=True, exist_ok=True)
        tmp = plugin_cache / "CURRENT.tmp"
        tmp.write_text(content_hash, encoding="utf-8")
        os.replace(tmp, plugin_cache / "CURRENT")

    @staticmethod
    def _content_files(root: Path) -> list[Path]:
        """Regular files under ``root`` in sorted order, skipping ``.git/`` (VCS metadata is
        not part of the plugin). Symlinked directories inside the tree are not followed."""
        files = []
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d != ".git")
            for name in sorted(filenames):
                path = Path(dirpath) / name
                if path.is_file():
                    files.append(path)
        return sorted(files, key=lambda p: p.relative_to(root).as_posix())

    def _content_hash(self, root: Path) -> str:
        """SHA-256 over each file's relative path + content in sorted path order --
        deterministic regardless of filesystem iteration order."""
        digest = hashlib.sha256()
        for path in self._content_files(root):
            digest.update(path.relative_to(root).as_posix().encode("utf-8"))
            digest.update(b"\x00")
            digest.update(path.read_bytes())
        return digest.hexdigest()[:_HASH_LENGTH]

    def _copy_tree(self, source: Path, target: Path) -> None:
        target.mkdir(parents=True)
        for dirpath, dirnames, _ in os.walk(source, followlinks=False):
            dirnames[:] = [
                d for d in dirnames if d != ".git" and not (Path(dirpath) / d).is_symlink()
            ]
            for d in dirnames:
                (target / (Path(dirpath) / d).relative_to(source)).mkdir(
                    parents=True, exist_ok=True
                )
        for path in self._content_files(source):
            dest = target / path.relative_to(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest)
