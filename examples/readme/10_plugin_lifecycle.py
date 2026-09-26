"""README example 10 — Plugin lifecycle: install, enable/disable, load. No LLM needed.

A plugin directory is copied into a content-addressed cache (PluginCacheInstaller), switched
on and off with per-scope enabled.yml files, and loaded into an agent from the cache. The
same steps a CLI's `/plugin install|disable|list` commands perform.
"""

import tempfile
from pathlib import Path

from regnexe import RegnexeAgentBuilder, Scope
from regnexe.marketplace import CapabilityType
from regnexe.marketplace.loader import PluginCacheInstaller
from regnexe.marketplace.scope import EnabledStateLoader, EnabledStateWriter

from langchain_core.language_models.fake_chat_models import FakeListChatModel


def make_plugin(root: Path, plugin_id: str, skill: str) -> Path:
    """A tiny plugin: a manifest plus one skill."""
    plugin = root / plugin_id
    (plugin / "skills" / skill).mkdir(parents=True)
    (plugin / "plugin.yaml").write_text(f"name: {plugin_id}\nversion: '1.0'\n")
    (plugin / "skills" / skill / "SKILL.md").write_text(
        f"---\nname: {skill}\ndescription: The {skill} skill\n---\nDo {skill} things.\n"
    )
    return plugin


def build_agent(market: Path, user_yml: Path, project_yml: Path):
    installer = PluginCacheInstaller()
    installed = [installer.resolve_current(market, plugin_id) for plugin_id in installer.list_installed_ids(market)]
    return (
        RegnexeAgentBuilder()
        .with_model(FakeListChatModel(responses=["ok"]))        # stands in for a real model
        .with_local_workspace(market, shell=False)              # disk skills need a disk backend
        .with_plugin_directory(*installed)
        .with_enabled_state(
            {Scope.USER: user_yml, Scope.PROJECT: project_yml},
            priority_order=[Scope.USER, Scope.PROJECT],         # lowest priority first
        )
        .build()
    )


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="regnexe-lifecycle-"))
    market = root / "home" / ".rex" / "marketplaces" / "default"
    user_yml = root / "home" / ".rex" / "enabled.yml"
    project_yml = root / "project" / ".rex" / "enabled.yml"

    # 1. install two plugins into the cache (idempotent: same content -> same hash)
    installer = PluginCacheInstaller()
    for plugin_id, skill in (("travel", "packing"), ("legal", "review")):
        result = installer.install(make_plugin(root / "src", plugin_id, skill), market)
        print(f"installed {result.plugin_id} ({result.hash}); again -> "
              f"already_present={installer.install(root / 'src' / plugin_id, market).already_present}")

    agent = build_agent(market, user_yml, project_yml)
    print("enabled:", [p.plugin_id for p in agent.marketplace.list_enabled()])

    # 2. the user turns 'legal' off; the project turns it back on -- project overrides user
    writer = EnabledStateWriter()
    writer.set_enabled(user_yml, "legal@default", False)
    print("after user disable:   ", [p.plugin_id for p in build_agent(market, user_yml, project_yml).marketplace.list_enabled()])
    writer.set_enabled(project_yml, "legal@default", True)
    print("after project enable: ", [p.plugin_id for p in build_agent(market, user_yml, project_yml).marketplace.list_enabled()])
    print("user enabled.yml:", EnabledStateLoader().load(user_yml))

    # 3. list what a `/skills` command would show; toggling at runtime rebuilds the agent's graph
    print("skills:", [c.capability_id for c in agent.list_capabilities(CapabilityType.SKILL)])
    agent.marketplace.disable("travel")
    print("after runtime disable:", [c.capability_id for c in agent.list_capabilities(CapabilityType.SKILL)])

    # 4. uninstall removes the cache entry entirely
    print("uninstalled legal:", installer.uninstall(market, "legal"), "| left:", installer.list_installed_ids(market))


if __name__ == "__main__":
    main()
