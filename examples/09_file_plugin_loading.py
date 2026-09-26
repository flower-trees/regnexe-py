"""Example 09 — File-based skills: with_skills_directory()

Loads skills straight from a directory, no Python code needed for the skill itself:

  examples/skills/
    translation/
      SKILL.md          <- YAML frontmatter (name, description) + markdown instructions

How it works: deepagents lists each skill's name and description in the system prompt and the
model reads SKILL.md (and any bundled references/ or scripts/) on demand. Because those are
real files on disk, the agent needs a disk-capable backend -- with_local_workspace(). This
skill has no scripts, so shell=False (read/write files, run nothing) is enough; a skill that
bundles scripts needs shell=True, which lets the model run commands -- combine it with
with_interrupt_on(...) for approval gates.

build() raises BackendConfigError if disk skills are registered without a backend, instead
of silently listing nothing.

Run this example from the repo root or any directory; the skills path is
resolved relative to this file's location.
"""

import asyncio
import os

from regnexe import ConsoleEventListener, RegnexeAgentBuilder, Vendor


SKILLS_DIR = os.path.join(os.path.dirname(__file__), "skills")


async def main() -> None:
    agent = (
        RegnexeAgentBuilder()
        .with_default_model(Vendor.DEEPSEEK, "deepseek-v4-flash")
        .with_skills_directory(SKILLS_DIR)            # every <dir>/SKILL.md becomes a skill
        .with_local_workspace(SKILLS_DIR, shell=False)  # lets the agent read the skill files
        .with_event_listener(ConsoleEventListener(show_system_prompt=True))
        .build()
    )

    print(f"Loading capabilities from: {SKILLS_DIR}\n")

    result = await agent.ainvoke(
        "Translate the following text to French: "
        "'Artificial intelligence is transforming the world.'",
        app_id="demo", user_id="user1", session_id="file-load-1",
    )

    print("\n========== File Plugin Loading Result ==========")
    print("Status:", result.status)
    print("Result:\n", result.final_text)
    print("================================================\n")


if __name__ == "__main__":
    asyncio.run(main())
