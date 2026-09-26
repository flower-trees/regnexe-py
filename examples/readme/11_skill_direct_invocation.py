"""README example 11 — Invoking a skill directly (`/skill-name args`).

execute_skill() expands a skill's instructions into the current turn: the main agent -- same
session, same tools -- runs it. This is what a CLI does for a slash command. Here the skill is
the SKILL.md shipped under examples/skills/; it has no scripts, so a files-only workspace is
enough (use shell=True for skills that bundle runnable scripts, ideally behind
with_interrupt_on approval).
"""

import asyncio
import os

from regnexe import ConsoleEventListener, RegnexeAgentBuilder, Vendor
from regnexe.marketplace import CapabilityType

SKILLS_DIR = os.path.join(os.path.dirname(__file__), "..", "skills")


async def main() -> None:
    agent = (
        RegnexeAgentBuilder()
        .with_default_model(Vendor.DEEPSEEK, "deepseek-v4-flash")
        .with_skills_directory(SKILLS_DIR)
        .with_local_workspace(SKILLS_DIR, shell=False)
        .with_event_listener(ConsoleEventListener())
        .build()
    )

    print("Available skills:", [c.capability_id for c in agent.list_capabilities(CapabilityType.SKILL)])

    # like typing:  /translation Translate to French: "Good morning, everyone."
    result = await agent.aexecute_skill(
        "translation", 'Translate to French: "Good morning, everyone."',
        app_id="readme", user_id="reader", session_id="11-skill-direct",
    )

    print("\nStatus :", result.status)
    print("Output :", result.final_text)


if __name__ == "__main__":
    asyncio.run(main())
