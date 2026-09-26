"""README example 5 — File-system directory loading: with_directory().

Best for ops-managed, hot-pluggable capabilities -- no Python classes or decorators,
just files on disk. A plugin bundle is one directory with a manifest:

  plugins/
    weather-plugin/
      plugin.yaml                 <- manifest: name, version, description, tags
                                     (or .claude-plugin/plugin.json, Claude Code style)
      tools/
        get_weather.py            <- a script tool: a command-line script, run as a subprocess
        get_weather.yaml          <- optional sidecar: description, tags
      skills/
        advisor/
          SKILL.md                <- a skill: YAML frontmatter + instructions

with_directory() scans each subdirectory that has a manifest and registers its tools and
skills as capabilities ("weather-plugin.get_weather", "weather-plugin.advisor"). Add or
remove plugin folders -- no code changes required either way.

Skills are real files the model reads on demand, so the agent needs a disk-capable backend:
with_local_workspace(). This plugin's skill has no scripts, so shell=False (files only, no
command execution) is enough. build() raises BackendConfigError if disk skills are registered
without a backend, rather than silently listing nothing.
"""

import asyncio
import shutil
import tempfile
from pathlib import Path

from regnexe import ConsoleEventListener, RegnexeAgentBuilder, Vendor

PLUGIN_YAML = """\
name: Weather Plugin
version: "1.0"
description: Weather lookups and outdoor-activity advice
tags: [weather]
"""

GET_WEATHER_PY = """\
import sys

if __name__ == "__main__":
    city = sys.argv[1] if len(sys.argv) > 1 else "Beijing"
    print(f"{city}: sunny, 22 C, excellent air quality.")
"""

GET_WEATHER_YAML = """\
description: "Get today's weather for a city. Pass the city name as the argument."
tags: [weather]
"""

SKILL_MD = """\
---
name: advisor
description: "Outdoor activity advisor: checks weather then gives a go/no-go verdict with practical tips. TRIGGER: whenever the user asks whether to do an outdoor activity."
---
You are an outdoor activity advisor.
1. Call get_weather for the city the user mentions.
2. Based on the result, give a short go/no-go recommendation and one practical tip
   (clothing, timing, or hydration).
"""


async def main() -> None:
    base_dir = Path(tempfile.mkdtemp(prefix="regnexe-readme-plugins-"))
    plugin_dir = base_dir / "weather-plugin"
    (plugin_dir / "tools").mkdir(parents=True)
    (plugin_dir / "skills" / "advisor").mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text(PLUGIN_YAML)
    (plugin_dir / "tools" / "get_weather.py").write_text(GET_WEATHER_PY)
    (plugin_dir / "tools" / "get_weather.yaml").write_text(GET_WEATHER_YAML)
    (plugin_dir / "skills" / "advisor" / "SKILL.md").write_text(SKILL_MD)

    try:
        agent = (
            RegnexeAgentBuilder()
            .with_default_model(Vendor.DEEPSEEK, "deepseek-v4-flash")
            .with_directory(base_dir)                       # scans each plugin bundle inside
            .with_local_workspace(base_dir, shell=False)    # lets the agent read the skill files
            .with_event_listener(ConsoleEventListener())
            .build()
        )

        print("Registered:", [c.capability_id for c in agent.marketplace.search("")])

        result = await agent.ainvoke(
            "Should I go for an outdoor run in Beijing today?",
            app_id="readme", user_id="reader", session_id="05-directory",
        )

        print("\nStatus :", result.status)
        print("Output :", result.final_text)
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
