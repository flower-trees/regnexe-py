# Migrating from 0.1.x to 0.2.0

0.2.0 syncs regnexe-py with regnexe-agent (Java, `dev-0.1.3`), moves to deepagents 0.7.x, and
runs skills the way deepagents does — inside the main agent. Several APIs changed
incompatibly; this page lists each one with the fix. (中文说明见文末。)

## Requirements

| | 0.1.x | 0.2.0 |
|---|---|---|
| deepagents | `>=0.6.8` | `>=0.7.18,<0.8` |
| langchain-core | `>=1.4.2` | `>=1.6.4` |
| langgraph | `>=0.5.0` | `>=1.2` |
| Python | 3.11, 3.12 | 3.11, 3.12, 3.13 |

deepagents now pulls in `langchain-anthropic` and `langchain-google-genai`, so installs are
larger. `agent.invoke()`/`resume()`/`cancel()` no longer use the deprecated
`asyncio.get_event_loop()` (a warning on 3.12+, an error on 3.14); they run on a fresh loop and
raise `RuntimeError` if called from inside a running loop — use the `a…` variants there.

## Breaking changes

### 1. `regnexe.market` → `regnexe.marketplace`

There is no compatibility shim.

| Before | After |
|---|---|
| `from regnexe.market.simple_marketplace import SimpleMarketplace` | `from regnexe import SimpleMarketplace` |
| `from regnexe.plugin.descriptor import PluginDescriptor, CapabilityDescriptor` | `from regnexe.marketplace import PluginDescriptor, CapabilityDescriptor` |
| `from regnexe.plugin.enums import CapabilityType` | `from regnexe.marketplace import CapabilityType` |

`SimpleMarketplace.split_by_type()`, `install_instance()`, `install_skill()`, `install_subagent()`,
`install_skill_agent()`, `install_tool()` and `install_from_file()` are gone. Registration goes
through the builder (`with_*`) or `DefaultPluginManager`; a custom marketplace needs the
`Marketplace` protocol (`install`, `uninstall`, `enable`, `disable`, `search`, `resolve`, `find`,
`list_enabled`, `load`, `version`). `resolve()` still raises `KeyError`; `find()` returns `None`.

### 2. Skills run in the main agent, not as sub-agents

A skill is now instructions the main agent reads on demand and follows in its own context, with
all of its tools — like Claude Code and deepagents' native skills. It is no longer delegated to a
sub-agent through the `task` tool.

```python
# before
.with_tool(analyze_clause)
.with_skill("legal.contract_analyzer", {"name": "contract_analyzer", "description": "...",
                                        "system_prompt": "...", "tools": ["analyze_clause"]})

# after
.with_tool(analyze_clause)
.with_skill("contract_analyzer", "description...", "instructions...", allowed_tools=["analyze_clause"])
```

- `with_skill(name, description, instructions, *, allowed_tools=None, tags=None)`; the capability id
  is `name`. `allowed_tools` is informational — it never restricts anything.
- `@agent_skill(id, description, system_prompt, allowed_tools, tags)` keeps its signature; its
  `system_prompt` is the skill's instructions.
- `PluginDescriptor.builder().skill_config(...)` takes `SkillSpec` objects instead of dicts.
- Skill names become lowercase-hyphen virtual skill names for the agent runtime
  (`travel_advisor` → `travel-advisor`); the capability id is unchanged.
- A skill's activity is no longer a `TOOL_CALLED` labeled `skill:<name>` — it shows up as ordinary
  tool calls (`read_file` on its `SKILL.md`). Sub-agents keep their `subagent:<name>` labels.
- If you relied on a skill having its own isolated context, private tools or a different model, use
  `with_subagent` — unchanged, except that its `tools` may now also name marketplace tools as strings
  (`"tools": ["get_weather"]`).

### 3. Skills on disk need an explicit backend

`with_skill_dir(...)` is removed (in 0.1.x it registered the skill but the agent never saw it, because
deepagents' default backend cannot read local files). Use:

```python
.with_skills_directory("~/.rex/skills")          # skills/<name>/SKILL.md
.with_local_workspace("/some/root")               # read/write files + run skill scripts
# .with_local_workspace("/some/root", shell=False)  # files only
# .with_backend(my_backend)                         # or your own deepagents backend
```

`build()` raises `BackendConfigError` when disk skills are registered but no disk-capable backend is
configured. **A disk backend gives the model access to your local files and, with `shell=True`, to
shell commands — pair it with `with_interrupt_on(...)` and never enable it for untrusted input.**
Code-defined skills (`with_skill`, `@agent_skill`) need no backend.

### 4. Directory loading

| | 0.1.x | 0.2.0 |
|---|---|---|
| `with_directory(path)` | Recursively found any `SKILL.md` / `plugin.yaml` | Scans subdirectories that have a manifest (`plugin.yaml` or `.claude-plugin/plugin.json`) |
| Bare skills | via `with_directory` | `with_skills_directory(path)` |
| `plugin.yaml` | A list of `capabilities:` (metadata only) | The manifest: `pluginId`, `name`, `version`, `description`, `tags` |
| `SKILL.md` frontmatter | `capability_id`, `plugin_id`, `tags`, … | `name`, `description`, optional `allowed-tools`, `license`, `metadata` |
| Capability id | `{plugin_id}.skill` | `{plugin_id}.{name}`; flat skills use the bare directory name |

Old `plugin.yaml` files with a `capabilities:` list are no longer read. Convert each plugin to the
layout in the README (section 4): a manifest plus `tools/`, `skills/` and `subagents/`. Unknown
frontmatter fields in `SKILL.md` are ignored.

### 5. Conflicts are rejected, not overwritten

`install()` raises `PluginConflictError` for a duplicate plugin id or capability id — including two
capabilities of the same plugin with the same id. Directory and decorator loading skip the offending
plugin and log a warning on the `regnexe.marketplace` logger (first registration wins); code-defined
registrations (`with_skill`, `with_tool`, `with_subagent`) raise.

### 6. Smaller changes

- `@plugin(id, name="", description="", version="1.0", tags=None)` — `name` is now optional.
- Sub-agent `model` strings (`"aliyun:qwen-plus"`) are resolved when the agent is built, not when the
  sub-agent is registered, so a missing API key no longer fails at registration.
- The agent's graph is compiled at `build()` (so configuration errors surface early) and rebuilt when
  the marketplace changes.
- `AgentResult.status` gains `"max_iterations"`.

## What's new

- **Plugins as files**: manifest plugins (`plugin.yaml` or Claude Code's `.claude-plugin/plugin.json`),
  script tools in `tools/`, skills in `skills/`, sub-agents in `subagents/<name>/AGENT.md`.
- **Install cache and scopes**: `PluginCacheInstaller`, `enabled.yml` read/write, `Scope`, and
  `with_enabled_state(...)`; `marketplace.enable()/disable()/uninstall()`.
- **`with_backend`, `with_local_workspace`, `with_skills_directory`, `with_plugin_directory`.**
- **`agent.aexecute_skill(...)`** for `/skill-name args`, `agent.list_capabilities(...)`, `agent.marketplace`.
- **`with_project_memory(text)`** and **`with_max_iterations(n)`**.
- **Token events**: `TASK_TOKEN_SUMMARY`, `CAPABILITY_TOKEN_USAGE`, and `result.metadata["usage"]`.

## Not ported from regnexe-agent

The Java Search → Plan → Execute → Reflect loop has no counterpart here — deepagents is the loop — so
the planner/reflector models, `iterationsHint`, round hand-off, `maxRounds`, `ResultComposer` and
`TaskStore` are not ported. Context compaction and oversized tool results are handled by deepagents'
own middleware (`with_middleware(...)` to tune it). Resuming an unfinished task needs no special
call: LangGraph checkpoints every step, so `ainvoke()` on the same `session_id` continues.

---

# 从 0.1.x 迁移到 0.2.0

0.2.0 与 regnexe-agent（Java，`dev-0.1.3`）同步，升级到 deepagents 0.7.x，并且让 skill 像 deepagents
一样运行在主 Agent 内部。以下是不兼容的改动，以及对应的改法。

- **依赖**：deepagents `>=0.7.18,<0.8`，langchain-core `>=1.6.4`，langgraph `>=1.2`；新增 Python 3.13。
  同步方法 `invoke()/resume()/cancel()` 不再使用已弃用的 `asyncio.get_event_loop()`；在运行中的事件循环里
  调用会抛 `RuntimeError`，请改用 `ainvoke()/aresume()/acancel()`。
- **包改名**：`regnexe.market` → `regnexe.marketplace`，不提供兼容层；`CapabilityDescriptor`、
  `PluginDescriptor`、`CapabilityType` 都从 `regnexe.marketplace` 导入。`SimpleMarketplace` 上的
  `split_by_type()`、`install_instance()`、`install_skill()` 等已删除，注册请走 builder 的 `with_*`。
- **Skill 在主 Agent 内运行**：不再是通过 `task` 工具委派的子 Agent。`with_skill(name, description,
  instructions, allowed_tools=..., tags=...)`；`allowed_tools` 只作提示。需要隔离上下文、私有工具或独立
  模型时用 `with_subagent`（它的 `tools` 现在也可以写成 marketplace 里工具的名字）。
- **磁盘 skill 必须显式配置 backend**：`with_skill_dir` 已删除（0.1.x 里它注册了 skill，但 Agent 实际看不到）。
  用 `with_skills_directory(...)` 加 `with_local_workspace(root)`（能运行脚本）或 `shell=False`（只读写文件），
  或 `with_backend(...)`。没配磁盘 backend 时 `build()` 抛 `BackendConfigError`。**磁盘 backend 会让模型访问本地
  文件，`shell=True` 还能执行命令——请搭配 `with_interrupt_on(...)`，不要对不可信输入开启。**
- **目录加载**：`with_directory` 只扫描带 manifest（`plugin.yaml` 或 `.claude-plugin/plugin.json`）的子目录；
  散装 skill 用 `with_skills_directory`；旧的带 `capabilities:` 列表的 `plugin.yaml` 不再读取，请按 README 第 4 节
  改成 manifest + `tools/` `skills/` `subagents/` 的布局；`SKILL.md` 只认 `name`、`description`、`allowed-tools`
  等标准字段。能力 id 由 `{plugin_id}.skill` 改为 `{plugin_id}.{name}`，散装 skill 用目录名。
- **冲突会被拒绝**：重复的插件 id / 能力 id（包括同一插件内部重复）抛 `PluginConflictError`；目录和装饰器加载会跳过
  冲突的插件并在 `regnexe.marketplace` 日志里警告（先注册的生效），代码直注册则直接抛出。
- **其他**：`@plugin` 的 `name` 变为可选，新增 `version`、`tags`；子 Agent 的 `model` 字符串在构建 Agent 时才解析；
  Agent 的图在 `build()` 时编译（配置错误尽早暴露），marketplace 变化后自动重建；`AgentResult.status` 新增
  `"max_iterations"`。
- **新增**：manifest 插件与脚本工具、安装缓存与 `enabled.yml`、`with_backend` / `with_local_workspace`、
  `aexecute_skill`、`list_capabilities`、`with_project_memory`、`with_max_iterations`、
  `TASK_TOKEN_SUMMARY` / `CAPABILITY_TOKEN_USAGE` 事件。
- **未移植**：Java 的 Search→Plan→Execute→Reflect 循环在这里由 deepagents 承担，所以 planner/reflector 分角色模型、
  `iterationsHint`、轮次交接、`maxRounds`、`ResultComposer`、`TaskStore` 都没有对应物；上下文压缩和超大工具结果
  交给 deepagents 自带的中间件；恢复未完成的任务不需要特殊调用——在同一个 `session_id` 上再次 `ainvoke()` 即可。
