"""RegnexeAgent — main agent orchestrator built on deepagents."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING, Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langgraph.errors import GraphRecursionError

from regnexe.event.listener import AgentEventListener
from regnexe.llm.model_provider import resolve_sub_agent_model
from regnexe.marketplace.capability import CapabilityDescriptor, CapabilityType
from regnexe.marketplace.loader.skill_loader import read_skill_instructions
from regnexe.marketplace.marketplace import Marketplace
from regnexe.result import AgentResult
from regnexe.session.session_key import SessionKey
from regnexe.skill_runtime import SkillWiring, wire_skills

if TYPE_CHECKING:
    pass

# Display label for each CapabilityType, used to prefix TOOL_CALLED/TOOL_RESULT
# events as "<label>:<name>" (e.g. "skill:travel_advisor", "mcp_tool:get_weather").
_CAPABILITY_TYPE_LABELS: dict[CapabilityType, str] = {
    CapabilityType.MCP_TOOL: "mcp_tool",
    CapabilityType.SKILL: "skill",
    CapabilityType.SUB_AGENT: "subagent",
}


class _UsageTally:
    """Token usage of one run, in total and per capability (sub-agent) it delegated to."""

    _FIELDS = ("input_tokens", "output_tokens", "total_tokens")

    def __init__(self) -> None:
        self.llm_calls = 0
        self.total: dict[str, int] = {}
        self.by_capability: dict[str, dict[str, int]] = {}

    @classmethod
    def _flatten(cls, usage: dict[str, Any]) -> dict[str, int]:
        flat = {f: int(usage.get(f) or 0) for f in cls._FIELDS}
        flat["cache_read_tokens"] = int(
            (usage.get("input_token_details") or {}).get("cache_read") or 0
        )
        flat["reasoning_tokens"] = int(
            (usage.get("output_token_details") or {}).get("reasoning") or 0
        )
        return flat

    def add(self, usage: dict[str, Any], capability: str | None) -> dict[str, int]:
        """Record one LLM call; returns its flattened usage."""
        flat = self._flatten(usage)
        self.llm_calls += 1
        buckets = [self.total] + (
            [self.by_capability.setdefault(capability, {})] if capability else []
        )
        for bucket in buckets:
            for key, value in flat.items():
                bucket[key] = bucket.get(key, 0) + value
        return flat

    @property
    def has_usage(self) -> bool:
        return bool(
            self.total.get("total_tokens")
            or self.total.get("input_tokens")
            or self.total.get("output_tokens")
        )

    def summary(self) -> dict[str, Any]:
        return {"llm_calls": self.llm_calls, **self.total, "by_capability": self.by_capability}


def _run_sync(coro: Any) -> Any:
    """Run a coroutine to completion from synchronous code.

    Uses a fresh event loop per call (``asyncio.run``) instead of the deprecated
    ``asyncio.get_event_loop()``, which warns on Python 3.12+ and raises on 3.14 when no
    loop is set. Refuses to run inside an already-running loop, where blocking would
    deadlock -- callers there should ``await`` the async variant instead.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    coro.close()
    raise RuntimeError(
        "Synchronous invoke()/resume()/cancel() cannot be used inside a running event loop; "
        "await ainvoke()/aresume()/acancel() instead."
    )


class RegnexeAgent:
    """Agent orchestrator that wraps deepagents' create_deep_agent.

    Call :meth:`ainvoke` (async) or :meth:`invoke` (sync wrapper) to run a task.
    The underlying deepagents graph is compiled when the agent is built and cached; it is
    rebuilt when the marketplace changes (a plugin is installed, uninstalled, enabled or
    disabled).
    """

    def __init__(
        self,
        model: BaseChatModel,
        marketplace: Marketplace,
        checkpointer: Any,
        store: Any | None,
        backend: Any | None,
        listener: AgentEventListener | None,
        interrupt_on: dict[str, Any] | None,
        system_prompt: str | None,
        middleware: list[Any],
        project_memory: str | None = None,
        max_iterations: int | None = None,
    ) -> None:
        self._model = model
        self._marketplace = marketplace
        self._checkpointer = checkpointer
        self._store = store
        self._backend = backend
        self._listener = listener
        self._interrupt_on = interrupt_on
        self._system_prompt = system_prompt
        self._middleware = middleware
        self._project_memory = project_memory
        self._max_iterations = max_iterations
        self._session_key = SessionKey()
        self._deep_agent: Any = None  # lazy-compiled deepagents graph
        self._built_version: int = -1  # marketplace.version the graph was built against
        self._wiring: SkillWiring = SkillWiring()
        self._running_tasks: dict[str, asyncio.Task] = {}
        self._capability_types: dict[str, CapabilityType] = {}  # name -> type, for event labeling
        # Fail fast on a skills/backend mismatch instead of at the first invocation.
        self._get_or_create_agent()

    @property
    def marketplace(self) -> Marketplace:
        """Read-only access for callers that list or look up capabilities."""
        return self._marketplace

    def list_capabilities(self, type: CapabilityType | None = None) -> list[CapabilityDescriptor]:
        """Enabled capabilities, optionally only of one type (e.g. SKILL for a ``/skills`` list)."""
        return [c for c in self._marketplace.search("") if type is None or c.type == type]

    # ------------------------------------------------------------------ public

    async def ainvoke(
        self,
        goal: str,
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
    ) -> AgentResult:
        thread_id = self._session_key.to_thread_id(app_id, user_id, session_id)
        deep_agent = self._get_or_create_agent()

        return await self._run_graph(
            deep_agent,
            thread_id=thread_id,
            input_=self._graph_input(HumanMessage(content=goal)),
            log_goal=goal,
        )

    def invoke(
        self,
        goal: str,
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
    ) -> AgentResult:
        """Synchronous wrapper around :meth:`ainvoke`."""
        return _run_sync(self.ainvoke(goal, app_id=app_id, user_id=user_id, session_id=session_id))

    async def aresume(
        self,
        decisions: list[dict[str, Any]],
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
    ) -> AgentResult:
        """Resume a thread paused by with_interrupt_on() with human decisions.

        Each decision matches langgraph/langchain's HumanInTheLoopMiddleware Decision
        shape, e.g. ``{"type": "approve"}``, ``{"type": "reject", "message": "..."}``,
        ``{"type": "edit", "edited_action": {...}}``, or
        ``{"type": "respond", "message": "..."}``. Supply exactly one decision per
        pending interrupted tool call, in the same order they were requested (see
        ``AgentResult.metadata["interrupt"]`` from the call that produced the pause).
        """
        from langgraph.types import Command

        thread_id = self._session_key.to_thread_id(app_id, user_id, session_id)
        deep_agent = self._get_or_create_agent()

        return await self._run_graph(
            deep_agent,
            thread_id=thread_id,
            input_=Command(resume={"decisions": decisions}),
            log_goal=f"[resume] decisions={decisions}",
        )

    def resume(
        self,
        decisions: list[dict[str, Any]],
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
    ) -> AgentResult:
        """Synchronous wrapper around :meth:`aresume`."""
        return _run_sync(
            self.aresume(decisions, app_id=app_id, user_id=user_id, session_id=session_id)
        )

    async def acancel(
        self,
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
    ) -> bool:
        """Stop the run currently in flight for this session, at whatever point it's at.

        Unlike with_interrupt_on() (a pre-configured pause before a specific tool, for
        approval), this is a user-triggered stop that can land at any point. The target
        ainvoke()/aresume() call must be running as a separate asyncio.Task (e.g. via
        asyncio.create_task(...)) -- cancelling your own awaiting task is a no-op since
        there is no concurrent task to deliver the cancellation to.

        Returns True if a running task was found and cancelled, False if nothing was
        in flight for this session. The cancelled call returns a normal
        AgentResult(status="cancelled") rather than raising -- LangGraph checkpoints
        after every completed step, so a later plain ainvoke() on the same session_id
        continues from the last completed step (no aresume() needed; that path is only
        for fulfilling a pending with_interrupt_on() approval).
        """
        thread_id = self._session_key.to_thread_id(app_id, user_id, session_id)
        task = self._running_tasks.get(thread_id)
        if task is None or task.done():
            return False
        return task.cancel()

    def cancel(
        self,
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
    ) -> bool:
        """Synchronous wrapper around :meth:`acancel`."""
        return _run_sync(self.acancel(app_id=app_id, user_id=user_id, session_id=session_id))

    async def aexecute_skill(
        self,
        skill: str,
        args: str = "",
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
        display_goal: str | None = None,
    ) -> AgentResult:
        """Invoke a skill directly, e.g. for a CLI ``/skill-name args`` command.

        Like Claude Code, this expands the skill's instructions into the current turn: the
        main agent -- same session, same tools -- runs it, rather than a separate executor.
        The model is told the skill's directory, so bundled ``scripts/`` and ``references/``
        resolve (running scripts needs a shell-capable backend).

        Args:
            skill: capability id, or the skill's name when that is unambiguous.
            args: free-form text handed to the skill as the user's request.
            display_goal: how the turn is shown in logs (default ``"/<name> <args>"``).

        Raises:
            ValueError: unknown skill, not a skill, or an ambiguous name.
        """
        cap = self._find_skill(skill)
        spec = cap.skill
        thread_id = self._session_key.to_thread_id(app_id, user_id, session_id)
        goal = display_goal or f"/{spec.name} {args}".strip()

        lines = [
            f'The user invoked the skill "{spec.name}" directly. Follow its instructions for this request.'
        ]
        if spec.path:
            lines.append(
                f"Skill directory: {spec.path} (relative paths in the instructions resolve against it)"
            )
        lines += [
            "",
            "<skill-instructions>",
            read_skill_instructions(spec),
            "</skill-instructions>",
            "",
            f"Request: {args.strip() or '(no arguments)'}",
        ]
        message = HumanMessage(content="\n".join(lines), additional_kwargs={"display_goal": goal})

        return await self._run_graph(
            self._get_or_create_agent(),
            thread_id=thread_id,
            input_=self._graph_input(message),
            log_goal=goal,
        )

    def execute_skill(
        self,
        skill: str,
        args: str = "",
        app_id: str = "default",
        user_id: str = "default",
        session_id: str = "default",
        display_goal: str | None = None,
    ) -> AgentResult:
        """Synchronous wrapper around :meth:`aexecute_skill`."""
        return _run_sync(
            self.aexecute_skill(
                skill,
                args,
                app_id=app_id,
                user_id=user_id,
                session_id=session_id,
                display_goal=display_goal,
            )
        )

    def _find_skill(self, ref: str) -> CapabilityDescriptor:
        cap = self._marketplace.find(ref)
        if cap is None:
            by_name = [
                c
                for c in self._marketplace.search("")
                if c.type == CapabilityType.SKILL
                and c.skill is not None
                and ref in (c.skill.name, c.name)
            ]
            if len(by_name) > 1:
                ids = ", ".join(c.capability_id for c in by_name)
                raise ValueError(f"Ambiguous skill name {ref!r}; use a capability id: {ids}")
            cap = by_name[0] if by_name else None
        if cap is None:
            raise ValueError(f"Unknown skill: {ref!r}")
        if cap.type != CapabilityType.SKILL or cap.skill is None:
            raise ValueError(f"Not a skill capability: {ref!r}")
        return cap

    # ------------------------------------------------------------------ internals

    async def _run_graph(
        self,
        deep_agent: Any,
        thread_id: str,
        input_: Any,
        log_goal: str,
    ) -> AgentResult:
        task_id = str(uuid.uuid4())
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
        if self._max_iterations is not None:
            # An iteration is one model call plus the tool calls it requests: 2 graph steps,
            # after 1 step of setup. So n iterations need 2n + 1 steps (measured on deepagents
            # 0.7.x): a run answering after n-1 tool rounds fits exactly, and a runaway loop
            # executes n rounds and stops.
            config["recursion_limit"] = 2 * self._max_iterations + 1

        if self._listener:
            await self._listener.dispatch(
                "AGENT_STARTED", "RegnexeAgent", {"goal": log_goal, "task_id": task_id}
            )

        final_text = ""
        status = "completed"
        interrupt_payload: Any = None

        self._running_tasks[thread_id] = asyncio.current_task()
        # Tracks in-flight subagent ("task" tool) calls for this run only, keyed by
        # run_id -- must stay local to this _run_graph() call, not on self, since
        # acancel() allows multiple ainvoke()/aresume() calls to run concurrently.
        in_flight: dict[str, dict[str, str]] = {}
        tally = _UsageTally()
        try:
            async for event in deep_agent.astream_events(input_, config=config, version="v2"):
                await self._dispatch(event, in_flight, tally)

            state = await deep_agent.aget_state(config)
            final_text = self._extract_final_text(state)

            if state.next:
                status = "interrupted"
                interrupt_payload = [
                    interrupt.value for task in state.tasks for interrupt in task.interrupts
                ]

        except asyncio.CancelledError:
            # Deliberately not re-raised: LangGraph already checkpointed every step
            # completed so far, so callers get a normal AgentResult(status="cancelled")
            # instead of having to catch CancelledError themselves.
            status = "cancelled"
            state = await deep_agent.aget_state(config)
            final_text = self._extract_final_text(state)

        except GraphRecursionError as exc:
            # The step budget (with_max_iterations) ran out. Steps so far are checkpointed, so
            # a later call on the same session continues from where this stopped.
            status = "max_iterations"
            final_text = str(exc)

        except Exception as exc:
            status = "error"
            final_text = str(exc)
        finally:
            self._running_tasks.pop(thread_id, None)

        metadata: dict[str, Any] = {}
        if interrupt_payload:
            metadata["interrupt"] = interrupt_payload
        if tally.has_usage:
            metadata["usage"] = tally.summary()
            if self._listener:
                await self._listener.dispatch("TASK_TOKEN_SUMMARY", "RegnexeAgent", tally.summary())

        if self._listener:
            await self._listener.dispatch("AGENT_COMPLETED", "RegnexeAgent", {"status": status})

        return AgentResult(
            status=status,
            final_text=final_text,
            task_id=task_id,
            thread_id=thread_id,
            metadata=metadata,
        )

    def _get_or_create_agent(self) -> Any:
        """Build the deepagents graph on first call; rebuild when the marketplace changed."""
        version = getattr(self._marketplace, "version", None)
        if self._deep_agent is None or (version is not None and version != self._built_version):
            self._deep_agent = self._build_deep_agent(self._system_prompt)
            self._built_version = version if version is not None else 0
        return self._deep_agent

    def _build_deep_agent(self, system_prompt: str | None) -> Any:
        from deepagents import create_deep_agent

        descriptors = self._marketplace.search("")
        tools = [
            d.tool for d in descriptors if d.type == CapabilityType.MCP_TOOL and d.tool is not None
        ]
        subagents = [
            self._prepare_subagent(d, descriptors)
            for d in descriptors
            if d.type == CapabilityType.SUB_AGENT and d.sub_agent is not None
        ]
        skills = [d for d in descriptors if d.type == CapabilityType.SKILL and d.skill is not None]
        self._warn_duplicate_skill_names(skills)
        self._wiring = wire_skills(skills, self._backend)
        self._capability_types = self._build_capability_type_map(descriptors)

        kwargs: dict[str, Any] = dict(
            model=self._model,
            tools=tools or None,
            skills=self._wiring.sources or None,
            subagents=subagents or None,
            backend=self._wiring.backend,
            system_prompt=self._compose_system_prompt(system_prompt),
            checkpointer=self._checkpointer,
            store=self._store,
            middleware=self._middleware or None,
        )
        if self._interrupt_on:
            kwargs["interrupt_on"] = self._interrupt_on

        return create_deep_agent(**{k: v for k, v in kwargs.items() if v is not None})

    def _compose_system_prompt(self, system_prompt: str | None) -> str | None:
        """The caller's prompt plus the long-term project memory, which is always present
        regardless of session (independent of the checkpointer's per-session history)."""
        memory = (self._project_memory or "").strip()
        if not memory:
            return system_prompt
        block = f"# Project memory\n\nLong-term instructions for this project; always follow them.\n\n{memory}"
        return f"{system_prompt}\n\n{block}" if system_prompt else block

    @staticmethod
    def _warn_duplicate_skill_names(skills: list[CapabilityDescriptor]) -> None:
        """deepagents resolves two skills of the same name by letting the last one win,
        silently hiding the other -- make that visible."""
        import logging

        seen: dict[str, str] = {}
        for cap in skills:
            name = cap.skill.name
            if name in seen:
                logging.getLogger("regnexe.marketplace").warning(
                    "Skills %r and %r share the name %r; the agent runtime lists only the later one.",
                    seen[name],
                    cap.capability_id,
                    name,
                )
            seen[name] = cap.capability_id

    def _graph_input(self, message: HumanMessage) -> dict[str, Any]:
        """Graph input for one turn; carries the virtual skill files so code-defined skills
        are readable (idempotent -- state already holds them after the first turn)."""
        graph_input: dict[str, Any] = {"messages": [message]}
        if self._wiring.files:
            graph_input["files"] = dict(self._wiring.files)
        return graph_input

    @staticmethod
    def _build_capability_type_map(descriptors: list[Any]) -> dict[str, CapabilityType]:
        """Map the name each capability is *invoked* by (deepagents tool/subagent_type
        name) to its registered CapabilityType, for labeling TOOL_CALLED/TOOL_RESULT
        events. Unregistered names (e.g. deepagents' own built-in tools) are absent.
        """
        capability_types: dict[str, CapabilityType] = {}
        for desc in descriptors:
            if desc.type == CapabilityType.MCP_TOOL and desc.tool is not None:
                capability_types[desc.tool.name] = desc.type
            elif desc.type == CapabilityType.SUB_AGENT and desc.sub_agent is not None:
                capability_types[desc.sub_agent.get("name", desc.name)] = desc.type
        return capability_types

    def _capability_label(self, name: str) -> str | None:
        cap_type = self._capability_types.get(name)
        return _CAPABILITY_TYPE_LABELS.get(cap_type) if cap_type else None

    def _prepare_subagent(
        self, desc: CapabilityDescriptor, descriptors: list[CapabilityDescriptor]
    ) -> Any:
        """Resolve a sub-agent's ``model`` ("vendor:model" string) and any str ``tools``
        (names of marketplace tools to share) into what deepagents expects."""
        spec = resolve_sub_agent_model(desc.sub_agent)
        tool_refs = spec.get("tools") or []
        if any(isinstance(t, str) for t in tool_refs):
            spec = {
                **spec,
                "tools": [
                    self._resolve_tool_ref(t, desc, descriptors) if isinstance(t, str) else t
                    for t in tool_refs
                ],
            }
        return spec

    @staticmethod
    def _resolve_tool_ref(
        ref: str, owner: CapabilityDescriptor, descriptors: list[CapabilityDescriptor]
    ) -> Any:
        """A tool named by capability id (``plugin.tool``) or by tool name."""
        for d in descriptors:
            if (
                d.type == CapabilityType.MCP_TOOL
                and d.tool is not None
                and ref in (d.capability_id, d.tool.name)
            ):
                return d.tool
        raise ValueError(
            f"Sub-agent {owner.capability_id!r}: tool {ref!r} not found in the marketplace. "
            "Register it with with_plugin() or with_tool() first."
        )

    async def _dispatch(
        self,
        event: dict[str, Any],
        in_flight: dict[str, dict[str, str]],
        tally: _UsageTally,
    ) -> None:
        kind = event.get("event", "")
        if kind == "on_chat_model_end":
            self._record_usage(event, in_flight, tally)
            if self._listener:
                await self._dispatch_capability_usage(event, in_flight)
        if not self._listener:
            return
        name = event.get("name", "")
        data = event.get("data", {})

        match kind:
            case "on_chat_model_start":
                # data["input"]["messages"] is a list of batches; take the first batch
                raw = data.get("input", {}).get("messages", [])
                batch = raw[0] if raw else []
                messages = [_serialize_message(m) for m in batch]
                await self._listener.dispatch("LLM_START", name, {"messages": messages})

            case "on_chat_model_end":
                output = data.get("output")
                usage = getattr(output, "usage_metadata", None) or {}
                text = ""
                if output is not None:
                    content = getattr(output, "content", "")
                    text = content if isinstance(content, str) else str(content)
                await self._listener.dispatch("LLM_END", name, {"usage": usage, "text": text})

            case "on_tool_start":
                await self._dispatch_tool_start(event, in_flight)

            case "on_tool_end":
                await self._dispatch_tool_end(event, in_flight)

    @staticmethod
    def _usage_of(event: dict[str, Any]) -> dict[str, Any]:
        output = event.get("data", {}).get("output")
        return getattr(output, "usage_metadata", None) or {}

    def _record_usage(
        self, event: dict[str, Any], in_flight: dict[str, dict[str, str]], tally: _UsageTally
    ) -> None:
        usage = self._usage_of(event)
        if not usage:
            return
        nested = self._nested_under(event.get("parent_ids", []), in_flight)
        tally.add(usage, nested["name"] if nested else None)

    async def _dispatch_capability_usage(
        self, event: dict[str, Any], in_flight: dict[str, dict[str, str]]
    ) -> None:
        """One event per LLM call made *inside* a sub-agent, attributed to that sub-agent."""
        usage = self._usage_of(event)
        nested = self._nested_under(event.get("parent_ids", []), in_flight)
        if usage and nested:
            await self._listener.dispatch(
                "CAPABILITY_TOKEN_USAGE",
                nested["name"],
                {
                    "usage": usage,
                    "capability_type": nested["type"],
                },
            )

    async def _dispatch_tool_start(
        self, event: dict[str, Any], in_flight: dict[str, dict[str, str]]
    ) -> None:
        name = event.get("name", "")
        run_id = event.get("run_id", "")
        raw_input = event.get("data", {}).get("input", {})
        nested_under = self._nested_under(event.get("parent_ids", []), in_flight)

        # deepagents dispatches a Skill/Sub-Agent through its own "task" tool,
        # subagent_type-keyed -- relabel using the subagent's own name instead of
        # the literal "task", and remember it so nested tool calls inside it (matched
        # by parent_ids) can be tagged "[<type>:<name>] ...".
        if name == "task" and isinstance(raw_input, dict) and "subagent_type" in raw_input:
            subagent_name = raw_input["subagent_type"]
            label = self._capability_label(subagent_name) or "subagent"
            in_flight[run_id] = {"type": label, "name": subagent_name}
            await self._listener.dispatch(
                "TOOL_CALLED",
                subagent_name,
                {
                    "input": raw_input.get("description", raw_input),
                    "capability_type": label,
                    "nested_under": nested_under,
                },
            )
            return

        await self._listener.dispatch(
            "TOOL_CALLED",
            name,
            {
                "input": raw_input,
                "capability_type": self._capability_label(name),
                "nested_under": nested_under,
            },
        )

    async def _dispatch_tool_end(
        self, event: dict[str, Any], in_flight: dict[str, dict[str, str]]
    ) -> None:
        name = event.get("name", "")
        run_id = event.get("run_id", "")
        raw_output = event.get("data", {}).get("output", "")
        nested_under = self._nested_under(event.get("parent_ids", []), in_flight)

        task_ctx = in_flight.pop(run_id, None)
        if task_ctx is not None:
            await self._listener.dispatch(
                "TOOL_RESULT",
                task_ctx["name"],
                {
                    "output": self._extract_output_text(raw_output),
                    "capability_type": task_ctx["type"],
                    "nested_under": nested_under,
                },
            )
            return

        await self._listener.dispatch(
            "TOOL_RESULT",
            name,
            {
                "output": self._extract_output_text(raw_output),
                "capability_type": self._capability_label(name),
                "nested_under": nested_under,
            },
        )

    @staticmethod
    def _nested_under(
        parent_ids: list[str], in_flight: dict[str, dict[str, str]]
    ) -> dict[str, str] | None:
        """Find the innermost active subagent ("task" tool) call this event is nested
        under, by walking parent_ids from the closest ancestor inward. Looked up by
        run_id rather than a shared stack, since concurrent ainvoke() calls (acancel())
        interleave events from independent runs.
        """
        for pid in reversed(parent_ids):
            if pid in in_flight:
                return in_flight[pid]
        return None

    @staticmethod
    def _extract_output_text(output: Any) -> str:
        """Extract human-readable text from a tool/task result.

        A deepagents "task" (subagent) result is a LangGraph Command whose final
        answer lives at output.update["messages"][-1].content; a plain tool result is
        usually a ToolMessage with .content directly.
        """
        update = getattr(output, "update", None)
        if isinstance(update, dict):
            messages = update.get("messages") or []
            if messages:
                content = getattr(messages[-1], "content", None)
                if isinstance(content, str):
                    return content

        content = getattr(output, "content", None)
        if isinstance(content, str):
            return content

        return str(output)

    @staticmethod
    def _extract_final_text(state: Any) -> str:
        messages = getattr(state, "values", {}).get("messages", [])
        for msg in reversed(messages):
            content = getattr(msg, "content", "")
            if (
                content
                and not getattr(msg, "tool_calls", None)
                and type(msg).__name__ == "AIMessage"
            ):
                return content if isinstance(content, str) else str(content)
        return ""


def _serialize_message(msg: Any) -> dict[str, Any]:
    """Convert a LangChain message object to a plain dict for logging."""
    msg_type = type(msg).__name__.replace("Message", "").lower()  # SystemMessage→system
    content = getattr(msg, "content", "")
    result: dict[str, Any] = {
        "role": msg_type,
        "content": content if isinstance(content, str) else str(content),
    }
    tool_calls = getattr(msg, "tool_calls", None)
    if tool_calls:
        result["tool_calls"] = [
            {"name": tc.get("name", ""), "args": tc.get("args", {})} for tc in tool_calls
        ]
    tool_call_id = getattr(msg, "tool_call_id", None)
    if tool_call_id:
        result["tool_call_id"] = tool_call_id
    return result
