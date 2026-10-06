"""RegnexeAgentBuilder — fluent API for constructing a RegnexeAgent."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Self

from langchain_core.language_models import BaseChatModel

from regnexe.agent import RegnexeAgent
from regnexe.event.listener import AgentEventListener
from regnexe.llm.model_provider import ModelProvider
from regnexe.llm.vendor import Vendor
from regnexe.marketplace.capability import SkillSpec
from regnexe.marketplace.loader.plugin_manager import DefaultPluginManager
from regnexe.marketplace.plugin import PluginDescriptor
from regnexe.marketplace.scope import EnabledStateLoader, Scope, ScopedEnabledState, ScopeResolver
from regnexe.marketplace.simple_marketplace import SimpleMarketplace


class RegnexeAgentBuilder:
    """Builder for :class:`RegnexeAgent`.

    Usage::

        agent = (
            RegnexeAgentBuilder()
            .with_default_model(Vendor.ALIYUN, "qwen-max")
            .with_plugin(WeatherPlugin())
            .with_event_listener(ConsoleEventListener())
            .build()
        )

    Capabilities are installed into the marketplace as each ``with_*`` call is made, so the
    call order is the install order: on an id clash the first registration wins and the later
    one is skipped with a warning.
    """

    def __init__(self) -> None:
        self._model: BaseChatModel | None = None
        self._marketplace = SimpleMarketplace()
        self._checkpointer: Any = None
        self._store: Any = None
        self._backend: Any = None
        self._listener: AgentEventListener | None = None
        self._interrupt_on: dict[str, Any] | None = None
        self._system_prompt: str | None = None
        self._project_memory: str | None = None
        self._max_iterations: int | None = None
        self._middleware: list[Any] = []
        self._model_provider = ModelProvider()

    # ------------------------------------------------------------------ model

    def with_default_model(self, vendor: Vendor, model_name: str) -> Self:
        """Set the LLM provider and model."""
        self._model = self._model_provider.resolve(vendor, model_name)
        return self

    def with_model(self, model: BaseChatModel) -> Self:
        """Pass a pre-built LangChain BaseChatModel directly."""
        self._model = model
        return self

    def with_model_spec(self, spec: str) -> Self:
        """Set model from a ``vendor:model_name`` string, e.g. ``'aliyun:qwen-max'``."""
        self._model = self._model_provider.resolve_from_spec(spec)
        return self

    # ------------------------------------------------------------------ capabilities

    def with_marketplace(self, marketplace: SimpleMarketplace) -> Self:
        """Replace the default in-memory marketplace with a custom backing store.

        Any object implementing the :class:`~regnexe.marketplace.Marketplace` protocol works;
        the simplest way to swap storage (e.g. a database table) is subclassing
        SimpleMarketplace and overriding ``install()``/``search()``/``find()``. Capabilities
        registered before this call stay in the old marketplace, so call it first.
        """
        self._marketplace = marketplace
        return self

    def with_plugin(self, *plugins: object) -> Self:
        """Register PluginDescriptor objects or ``@plugin`` / ``@agent_skill`` /
        ``@agent_subagent`` decorated class instances."""
        manager = DefaultPluginManager()
        for plugin in plugins:
            if isinstance(plugin, PluginDescriptor):
                manager.register_descriptor(plugin)
            else:
                manager.register(plugin)
        self._marketplace.load(manager)
        return self

    def with_directory(self, *paths: str | Path) -> Self:
        """Load manifest-based plugins from each directory's subdirectories.

        Each subdirectory is one plugin bundle carrying ``plugin.yaml`` or
        ``.claude-plugin/plugin.json`` plus ``tools/``, ``skills/`` and ``subagents/``.
        A subdirectory without a manifest is skipped (for bare skills use
        :meth:`with_skills_directory`).
        """
        manager = DefaultPluginManager()
        for path in paths:
            manager.add_directory(path)
        self._marketplace.load(manager)
        return self

    def with_plugin_directory(self, *paths: str | Path) -> Self:
        """Load already-resolved plugin directories -- each one carries its own manifest.

        Unlike :meth:`with_directory` these are not parents of many plugins; typical use is
        the ``marketplaces/<name>/cache/<plugin-id>/<hash>/`` paths from
        :class:`~regnexe.marketplace.loader.PluginCacheInstaller`.
        """
        manager = DefaultPluginManager()
        for path in paths:
            manager.add_plugin_directory(path)
        self._marketplace.load(manager)
        return self

    def with_skills_directory(self, *paths: str | Path) -> Self:
        """Load manifest-less skills from ``<path>/<name>/SKILL.md`` (read live, never cached).

        Each subdirectory is its own single-skill plugin whose id is the directory name.
        Skills from disk need a disk-capable backend -- see :meth:`with_backend` /
        :meth:`with_local_workspace`; ``build()`` raises if none is configured.
        """
        manager = DefaultPluginManager()
        for path in paths:
            manager.add_skills_directory(path)
        self._marketplace.load(manager)
        return self

    def with_enabled_state(
        self,
        enabled_yml_by_scope: dict[Scope, str | Path | None],
        priority_order: list[Scope],
    ) -> Self:
        """Apply each scope's ``enabled.yml`` on top of what is installed so far.

        ``priority_order`` runs lowest priority first -- a later scope's key overrides an
        earlier one's. Keys are ``<plugin-id>@<marketplace-name>``; the marketplace only keys
        on plugin id, so the ``@...`` suffix is dropped. Call after the plugins are registered
        (a no-op for plugins not installed yet); scopes mapped to None are skipped.
        """
        loader = EnabledStateLoader()
        layers = [
            ScopedEnabledState(scope, loader.load(enabled_yml_by_scope[scope]))
            for scope in priority_order
            if enabled_yml_by_scope.get(scope) is not None
        ]
        for global_id, enabled in ScopeResolver().resolve(layers).items():
            plugin_id = global_id.rsplit("@", 1)[0] if "@" in global_id else global_id
            (self._marketplace.enable if enabled else self._marketplace.disable)(plugin_id)
        return self

    def with_tool(self, *tools: Any) -> Self:
        """Register one or more pre-built LangChain tools directly as MCP_TOOL capabilities."""
        manager = DefaultPluginManager()
        for tool in tools:
            manager.register_tool(tool)
        self._marketplace.load(manager)
        return self

    def with_skill(
        self,
        name: str,
        description: str,
        instructions: str,
        *,
        allowed_tools: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> Self:
        """Register a code-defined skill (``capability_id == name``).

        It runs inside the main agent's own context and shares all of its tools -- the model
        reads ``instructions`` on demand, exactly like a ``SKILL.md`` file. ``allowed_tools``
        is informational only. For an isolated context, private tools or another model use
        :meth:`with_subagent`.
        """
        manager = DefaultPluginManager()
        manager.register_skill(
            SkillSpec(
                name=name,
                description=description,
                instructions=instructions,
                allowed_tools=list(allowed_tools or []),
            ),
            tags,
        )
        self._marketplace.load(manager)
        return self

    def with_subagent(
        self,
        capability_id: str,
        sub_agent: Any,
        tags: list[str] | None = None,
        name: str | None = None,
        description: str | None = None,
    ) -> Self:
        """Register a SUB_AGENT capability (deepagents SubAgent TypedDict).

        A sub-agent is an isolation boundary: its own context, and ``tools`` may be private
        @tool objects invisible to the outer agent (or str names of marketplace tools to
        share). ``model`` may be a ``"vendor:model"`` string or a chat model.
        name/description default to sub_agent["name"] / sub_agent["description"].
        """
        manager = DefaultPluginManager()
        manager.register_subagent(capability_id, sub_agent, tags, name, description)
        self._marketplace.load(manager)
        return self

    # ------------------------------------------------------------------ backend

    def with_backend(self, backend: Any) -> Self:
        """Set the deepagents backend the agent's file tools (and skills) operate on.

        The default is deepagents' in-memory ``StateBackend``: no disk access, which is right
        for server-side agents but cannot see skills stored on disk. Pass a disk-capable
        backend (``FilesystemBackend(root_dir, virtual_mode=False)``, or ``LocalShellBackend``
        to also run commands and skill scripts) to enable them.

        Security: a disk backend lets the model read and write local files, and a shell
        backend lets it run arbitrary commands with your permissions. ``permissions=`` rules
        do not confine a shell; pair this with :meth:`with_interrupt_on` for approval gates.
        """
        self._backend = backend
        return self

    def with_local_workspace(
        self, root_dir: str | Path | None = None, *, shell: bool = True
    ) -> Self:
        """Convenience for a local-disk backend with real paths (``virtual_mode=False``).

        ``shell=True`` (default) uses ``LocalShellBackend``: the agent can also execute
        commands, which is what lets skills run their bundled ``scripts/``.
        ``shell=False`` uses ``FilesystemBackend``: files can be read and written but nothing
        runs. See :meth:`with_backend` for the security implications.
        """
        from deepagents.backends import FilesystemBackend, LocalShellBackend

        backend_cls = LocalShellBackend if shell else FilesystemBackend
        root = Path(root_dir).expanduser() if root_dir is not None else None
        self._backend = backend_cls(root_dir=root, virtual_mode=False)
        return self

    # ------------------------------------------------------------------ session / persistence

    def with_checkpointer(self, checkpointer: Any) -> Self:
        """Set the LangGraph checkpointer for session memory.

        Defaults to MemorySaver (in-process). Replace with a persistent
        checkpointer (e.g. AsyncSqliteSaver, RedisSaver) to survive restarts.
        All ainvoke() calls sharing the same session_id land on the same thread.
        """
        self._checkpointer = checkpointer
        return self

    def with_store(self, store: Any) -> Self:
        """Set the LangGraph BaseStore passed through to create_deep_agent."""
        self._store = store
        return self

    def with_middleware(self, *middleware: Any) -> Self:
        """Append one or more deepagents middleware objects to the agent's stack.

        Use this to customise context management, e.g. swap the default
        SummarizationMiddleware for one tuned to your token budget::

            from deepagents.middleware.summarization import SummarizationMiddleware
            from deepagents.backends import StateBackend

            summ = SummarizationMiddleware(
                model=my_model,
                backend=StateBackend(),
                trigger=("tokens", 60_000),
                keep=("messages", 10),
            )
            agent = RegnexeAgentBuilder()
                .with_default_model(...)
                .with_middleware(summ)
                .build()
        """
        self._middleware.extend(middleware)
        return self

    # ------------------------------------------------------------------ observability / control

    def with_event_listener(self, listener: AgentEventListener) -> Self:
        """Attach an event listener (e.g. ConsoleEventListener)."""
        self._listener = listener
        return self

    def with_interrupt_on(self, interrupt_on: dict[str, Any]) -> Self:
        """Configure deepagents interrupt_on for human-in-the-loop gates."""
        self._interrupt_on = interrupt_on
        return self

    def with_system_prompt(self, prompt: str) -> Self:
        """Prepend a custom system prompt to every invocation."""
        self._system_prompt = prompt
        return self

    def with_project_memory(self, content: str) -> Self:
        """Long-term project memory (``REX.md`` / ``AGENTS.md``-style text), always present.

        Appended to the system prompt on every run, whatever the session. It is independent
        of per-session history (the checkpointer). Typically the caller concatenates a
        user-level and a project-level file; the builder reads no files itself.
        """
        self._project_memory = content
        return self

    def with_max_iterations(self, max_iterations: int) -> Self:
        """Cap the number of model calls in one run (a ReAct-style iteration budget).

        One iteration is a model call plus the tool calls it requests, so a run that answers
        directly needs 1, and one tool round followed by the answer needs 2. When the budget
        runs out the run ends with ``AgentResult.status == "max_iterations"`` (the last
        iteration's tool calls still ran). The work so far is checkpointed, so calling again
        on the same session continues from there.
        """
        if max_iterations < 1:
            raise ValueError("max_iterations must be >= 1")
        self._max_iterations = max_iterations
        return self

    def with_todo_list(
        self,
        enabled: bool = True,
        *,
        system_prompt: str | None = None,
        tool_description: str | None = None,
    ) -> Self:
        """Give the agent a ``write_todos`` tool for self-directed planning on complex,
        multi-step work.

        This is LangChain's own ``TodoListMiddleware`` (``langchain.agents.middleware``) --
        the same tool and system-prompt guidance Claude Code's own ``write_todos`` uses
        ("use for 3+ step tasks, skip it for simple ones, mark steps done as you go, answer
        in a separate message after your last write_todos call") -- not a reimplementation.
        deepagents' default middleware stack has no planning step of its own (confirmed by
        inspecting it directly: Skills/Filesystem/SubAgent/Summarization/PatchToolCalls/
        AsyncSubAgent, nothing todo-shaped), so a simple request correctly gets no visible
        planning phase unless this is added.

        ``enabled=False`` is a no-op (not an error), so callers can wire this unconditionally
        from a config flag -- ``builder.with_todo_list(config.agent.todo_list)`` -- without
        an if/else at the call site. ``system_prompt``/``tool_description`` pass through to
        ``TodoListMiddleware`` for callers who want to adjust its guidance; omitted, its own
        (Claude-Code-equivalent) defaults are used.
        """
        if not enabled:
            return self
        from langchain.agents.middleware import TodoListMiddleware

        kwargs: dict[str, Any] = {}
        if system_prompt is not None:
            kwargs["system_prompt"] = system_prompt
        if tool_description is not None:
            kwargs["tool_description"] = tool_description
        return self.with_middleware(TodoListMiddleware(**kwargs))

    # ------------------------------------------------------------------ build

    def build(self) -> RegnexeAgent:
        """Build the agent.

        Raises:
            ValueError: no model configured.
            BackendConfigError: skills registered from disk but no disk-capable backend set.
        """
        if self._model is None:
            raise ValueError(
                "No model configured. Call with_default_model() or with_model() first."
            )

        checkpointer = self._checkpointer
        if checkpointer is None:
            from langgraph.checkpoint.memory import MemorySaver

            checkpointer = MemorySaver()

        return RegnexeAgent(
            model=self._model,
            marketplace=self._marketplace,
            checkpointer=checkpointer,
            store=self._store,
            backend=self._backend,
            listener=self._listener,
            interrupt_on=self._interrupt_on,
            system_prompt=self._system_prompt,
            middleware=self._middleware,
            project_memory=self._project_memory,
            max_iterations=self._max_iterations,
        )
