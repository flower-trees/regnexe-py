"""Local-path plugin cache: content-addressed install, CURRENT pointer, uninstall."""

from __future__ import annotations

import os

import pytest

from regnexe.marketplace.loader import PluginCacheInstaller


def _write_source(root, plugin_id="hello-plugin", value="value: 1"):
    source = root / "sources" / plugin_id
    source.mkdir(parents=True)
    (source / "plugin.yaml").write_text("name: Hello\n")
    (source / "data.txt").write_text(value)
    return source


def test_install_copies_content_and_points_current_at_its_hash(tmp_path):
    installer = PluginCacheInstaller()
    source = _write_source(tmp_path)

    result = installer.install(source, tmp_path / "market")

    assert result.plugin_id == "hello-plugin" and len(result.hash) == 12 and not result.already_present
    assert result.installed_path == tmp_path / "market" / "cache" / "hello-plugin" / result.hash
    assert (result.installed_path / "data.txt").read_text() == "value: 1"
    assert (tmp_path / "market" / "cache" / "hello-plugin" / "CURRENT").read_text() == result.hash
    assert installer.resolve_current(tmp_path / "market", "hello-plugin") == result.installed_path


def test_installing_the_same_content_twice_is_an_idempotent_noop(tmp_path):
    installer = PluginCacheInstaller()
    source = _write_source(tmp_path)

    first = installer.install(source, tmp_path / "market")
    second = installer.install(source, tmp_path / "market")

    assert second.hash == first.hash and second.already_present


def test_different_content_gets_a_new_hash_and_moves_current(tmp_path):
    installer = PluginCacheInstaller()
    source = _write_source(tmp_path)
    first = installer.install(source, tmp_path / "market")

    (source / "data.txt").write_text("value: 2")
    second = installer.install(source, tmp_path / "market")

    assert second.hash != first.hash
    assert installer.resolve_current(tmp_path / "market", "hello-plugin") == second.installed_path
    assert first.installed_path.is_dir()                # history is kept until uninstall


def test_dot_git_is_excluded_from_hash_and_copy(tmp_path):
    installer = PluginCacheInstaller()
    source = _write_source(tmp_path)
    baseline = installer.install(source, tmp_path / "m1").hash

    (source / ".git").mkdir()
    (source / ".git" / "HEAD").write_text("ref: refs/heads/main")
    with_git = installer.install(source, tmp_path / "m2")

    assert with_git.hash == baseline
    assert not (with_git.installed_path / ".git").exists()


def test_symlinked_source_resolves_to_the_real_content(tmp_path):
    installer = PluginCacheInstaller()
    real = _write_source(tmp_path)
    link = tmp_path / "via-symlink"
    os.symlink(real, link)

    result = installer.install(link, tmp_path / "market")

    assert result.hash != "e3b0c44298fc"                # not the hash of empty input
    assert (result.installed_path / "plugin.yaml").exists()
    assert (result.installed_path / "data.txt").exists()
    assert result.plugin_id == "hello-plugin"           # the real directory's name


def test_manifest_can_supply_the_plugin_id(tmp_path):
    source = tmp_path / "some-dir"
    source.mkdir()
    (source / "plugin.yaml").write_text("pluginId: declared-id\n")

    assert PluginCacheInstaller().install(source, tmp_path / "market").plugin_id == "declared-id"


def test_missing_manifest_or_source_is_rejected(tmp_path):
    installer = PluginCacheInstaller()
    bare = tmp_path / "bare"
    bare.mkdir()

    with pytest.raises(ValueError, match="No plugin.yaml"):
        installer.install(bare, tmp_path / "market")
    with pytest.raises(ValueError, match="not a directory"):
        installer.install(tmp_path / "missing", tmp_path / "market")


def test_uninstall_removes_the_whole_cache_dir_including_history(tmp_path):
    installer = PluginCacheInstaller()
    source = _write_source(tmp_path)
    installer.install(source, tmp_path / "market")
    (source / "data.txt").write_text("value: 2")
    installer.install(source, tmp_path / "market")

    assert installer.uninstall(tmp_path / "market", "hello-plugin") is True

    assert not (tmp_path / "market" / "cache" / "hello-plugin").exists()


def test_uninstall_of_something_not_installed_returns_false(tmp_path):
    assert PluginCacheInstaller().uninstall(tmp_path / "market", "ghost") is False


def test_list_installed_ids_reflects_install_and_uninstall(tmp_path):
    installer = PluginCacheInstaller()
    market = tmp_path / "market"
    assert installer.list_installed_ids(market) == []

    installer.install(_write_source(tmp_path, "b-plugin"), market)
    installer.install(_write_source(tmp_path, "a-plugin"), market)
    assert installer.list_installed_ids(market) == ["a-plugin", "b-plugin"]

    installer.uninstall(market, "a-plugin")
    assert installer.list_installed_ids(market) == ["b-plugin"]


def test_a_dangling_current_pointer_is_treated_as_not_installed(tmp_path):
    installer = PluginCacheInstaller()
    cache = tmp_path / "market" / "cache" / "ghost"
    cache.mkdir(parents=True)
    (cache / "CURRENT").write_text("deadbeef0000")

    assert installer.resolve_current(tmp_path / "market", "ghost") is None
    assert installer.list_installed_ids(tmp_path / "market") == []


def test_no_staging_leftovers_after_install(tmp_path):
    installer = PluginCacheInstaller()
    result = installer.install(_write_source(tmp_path), tmp_path / "market")

    leftovers = [p.name for p in result.installed_path.parent.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
