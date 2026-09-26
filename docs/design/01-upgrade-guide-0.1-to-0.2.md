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

---

# Full change list: v0.1.2 → 0.2.0 / 全部改动清单

Branch `dev-0.2.0`, 7 commits, 64 files, +5667 / −1068 (relative to tag `v0.1.2`). Aligned with
regnexe-agent `dev-0.1.3` @ `5b280c4`.

## Commits

| Commit | Summary |
|---|---|
| `031d3da` | Baseline characterization suite on deepagents 0.6.8 (scripted model, no API key) with two golden event traces |
| `ae1a29a` | deepagents → 0.7.18; `invoke()/resume()/cancel()` no longer use the deprecated event-loop API |
| `49fa52c` | **Breaking**: marketplace/plugin/skill model synced with regnexe-agent; skills run in the main agent |
| `348bae8` | Examples moved to the new skill and marketplace API |
| `282e816` | Token events, iteration budget, project memory, capability listing |
| `41fd32a` | README (EN/ZH), examples, `~` expansion, formatting |
| `b54cd28` | This guide moved to `docs/design/` |

## 1. Dependencies and runtime

- deepagents `>=0.7.18,<0.8`, langchain-core `>=1.6.4`, langgraph `>=1.2`, Python 3.13 classifier.
- The 0.6.8 → 0.7.18 upgrade was verified by running the same scripted-model suite and comparing the
  golden event traces before and after (identical), on Python 3.11 and 3.13.
- `invoke()/resume()/cancel()` run on a fresh loop (`asyncio.run`) and raise `RuntimeError` inside a running loop.

## 2. Marketplace, aligned with regnexe-agent

- `regnexe/market/` removed; new `regnexe/marketplace/` with `capability`, `plugin`, `loader/`, `scope/`.
- Loaders, as in Java: `ManifestPluginLoader` (`plugin.yaml` or `.claude-plugin/plugin.json`, plus `tools/`
  script tools, `skills/`, `subagents/<name>/AGENT.md`), `FlatSkillLoader` (`skills/<name>/SKILL.md`, capability
  id = directory name), `AnnotationPluginLoader` (decorators; `@plugin` gains `version` and `tags`), all behind
  `DefaultPluginManager`.
- Naming and conflicts: capability id `<plugin_id>.<name>`; `install()` rejects duplicate ids across plugins and
  inside one plugin (`PluginConflictError`); directory/decorator loading skips a clashing plugin with a logged
  warning (first registration wins); code-defined registration raises.
- `Scope`, `enabled.yml` loader/writer (atomic replace), `ScopeResolver` (later layer overrides earlier).
- `PluginCacheInstaller`: content-hash cache, `CURRENT` pointer, uninstall removes everything. Carries the two
  Java fixes (symlinked source resolved first; cache-directory id falls back to the parent directory name) and
  copies to a staging directory before renaming, so an interrupted install never looks complete.
- `Marketplace` protocol gains `uninstall/enable/disable/find/list_enabled/load` and a `version` that changes on
  every mutation; the agent rebuilds its graph when it changes.

## 3. Skills on deepagents' native mechanism

- Skills run in the main agent's context with all of its tools. Sub-agents remain the isolation boundary.
- **Disk skills** are passed to deepagents as real absolute paths and need a disk-capable backend
  (`with_backend`, or `with_local_workspace(root, shell=True/False)`). `build()` raises `BackendConfigError`
  otherwise — 0.1.x silently listed nothing. A directory holding a disabled skill is staged as a directory of
  symlinks so only enabled skills are exposed.
- **Code-defined skills** (`with_skill`, `@agent_skill`) become virtual `SKILL.md` files routed to the in-memory
  backend; no disk access. Names are slugified (`travel_advisor` → `travel-advisor`); a slug clash raises.
- `aexecute_skill` / `execute_skill` expand a skill into the current turn (same session, same tools) and
  re-read `SKILL.md` each time so live edits apply.
- Security: a disk backend lets the model read and write local files, and the shell variant runs arbitrary
  commands. It is never implicit; pair it with `with_interrupt_on(...)`.
- Sub-agent `tools` may name marketplace tools as strings; `model` strings resolve when the agent is built.

## 4. Agent and builder additions

- Events `TASK_TOKEN_SUMMARY` (once per run, only when the model reports usage) and `CAPABILITY_TOKEN_USAGE`
  (per LLM call inside a sub-agent); also `result.metadata["usage"]`.
- `with_max_iterations(n)` → `recursion_limit = 2n + 1` (measured on deepagents 0.7.x); exhausting it ends the
  run as the new status `max_iterations` and the work stays checkpointed.
- `with_project_memory(text)`, `agent.list_capabilities(type=None)`, `agent.marketplace`.
- New builder methods: `with_backend`, `with_local_workspace`, `with_skills_directory`, `with_plugin_directory`,
  `with_enabled_state`, `with_skill` (new signature).
- Directory arguments expand `~`; a missing skills directory logs a warning instead of loading nothing silently.
- The graph is compiled at `build()`, so configuration errors surface early.

## 5. Examples, docs, tests

- Examples 02/04/08/09 and readme/02/03/05/06 moved to the new API; new `readme/10_plugin_lifecycle.py`
  (no LLM needed) and `readme/11_skill_direct_invocation.py`.
- README and README_zh rewritten for skills, plugins on disk, backends and security, the install cache,
  direct invocation, events and the reference tables.
- Tests: none → 129 (skills/backend 21, loaders 27, marketplace 25, cache installer 12, scope 12, agent options 12,
  agent behavior 9, interrupt/cancel 4, misc 7), passing on Python 3.11 and 3.13.

## 6. Deliberately not done

- The Java Search/Plan/Execute/Reflect machinery (planner/reflector models, `iterationsHint`, round hand-off,
  `maxRounds`, `ResultComposer`, `TaskStore`), `claudeCompatWorkspace`, and Java's classpath scanning.
- Event labeling for skill activation (a skill shows up as ordinary `read_file` calls on its `SKILL.md`).
- The published platform articles under `docs/readme/` still describe the old skill API.

## Incompatible changes at a glance

1. `regnexe.market` → `regnexe.marketplace` (no shim).
2. `with_skill` has a new signature and skills are no longer sub-agents; `with_skill_dir` is removed.
3. Disk skills require an explicit disk-capable backend.
4. `with_directory` scans only manifest plugins; the old `plugin.yaml` capability-list format is no longer read.
5. Skill capability id `{plugin_id}.skill` → `{plugin_id}.{name}`.
6. Duplicate ids are rejected instead of overwritten.

---

# 全部改动清单（中文）

分支 `dev-0.2.0`，7 个提交，64 个文件，+5667 / −1068（相对 tag `v0.1.2`）。与 regnexe-agent `dev-0.1.3` @ `5b280c4` 对齐。

## 提交

| 提交 | 内容 |
|---|---|
| `031d3da` | 在 deepagents 0.6.8 上建立基线测试（脚本化模型，无需 API key），录制两份事件序列对照文件 |
| `ae1a29a` | deepagents 升到 0.7.18；同步方法不再使用已弃用的事件循环接口 |
| `49fa52c` | **不兼容**：marketplace / plugin / skill 模型与 regnexe-agent 同步，技能在主 Agent 内运行 |
| `348bae8` | 示例迁到新的技能与 marketplace API |
| `282e816` | token 事件、迭代预算、项目记忆、能力列表 |
| `41fd32a` | README（中英）、示例、`~` 展开、格式化 |
| `b54cd28` | 本指南移到 `docs/design/` |

## 1. 依赖与运行环境

- deepagents `>=0.7.18,<0.8`，langchain-core `>=1.6.4`，langgraph `>=1.2`，新增 Python 3.13。
- 升级 deepagents 时用同一套脚本化模型测试，对比升级前后的事件序列（完全一致），并在 Python 3.11 / 3.13 上验证。
- `invoke()/resume()/cancel()` 每次用新的事件循环（`asyncio.run`），在运行中的事件循环里调用会抛 `RuntimeError`。

## 2. Marketplace，与 regnexe-agent 对齐

- 删除 `regnexe/market/`，新增 `regnexe/marketplace/`（`capability`、`plugin`、`loader/`、`scope/`）。
- 与 Java 一致的三个 loader：`ManifestPluginLoader`（`plugin.yaml` 或 `.claude-plugin/plugin.json`，加 `tools/` 脚本工具、
  `skills/`、`subagents/<name>/AGENT.md`）、`FlatSkillLoader`（`skills/<name>/SKILL.md`，能力 id 就是目录名）、
  `AnnotationPluginLoader`（装饰器；`@plugin` 新增 `version`、`tags`），统一入口 `DefaultPluginManager`。
- 命名与冲突：能力 id 为 `<plugin_id>.<name>`；`install()` 拒绝跨插件和插件内部的重复 id（`PluginConflictError`）；
  目录/装饰器加载遇到冲突时跳过并记警告（先注册的生效）；代码直注册则直接抛出。
- `Scope`、`enabled.yml` 读写（原子替换）、`ScopeResolver`（后一层覆盖前一层）。
- `PluginCacheInstaller`：按内容哈希的缓存、`CURRENT` 指针、卸载即全部删除。带上 Java 的两个修复（软链接源目录先解析真实路径；
  缓存目录加载时用父目录名作 id），并先复制到临时目录再改名，中断的安装不会被误认为完整。
- `Marketplace` 协议新增 `uninstall/enable/disable/find/list_enabled/load` 和每次变更都会变化的 `version`，Agent 据此重建图。

## 3. 基于 deepagents 原生机制的技能

- 技能在主 Agent 的上下文里运行，共享它的全部工具；子 Agent 仍然是隔离边界。
- **磁盘技能**以真实绝对路径交给 deepagents，必须有磁盘型 backend（`with_backend`，或
  `with_local_workspace(root, shell=True/False)`），否则 `build()` 抛 `BackendConfigError`——0.1.x 是静默地什么都没列出来。
  含有被禁用技能的目录会用软链接目录临时中转，只暴露已启用的技能。
- **代码定义的技能**（`with_skill`、`@agent_skill`）变成虚拟 `SKILL.md`，路由到内存 backend，不需要磁盘访问。
  名字会转成小写连字符（`travel_advisor` → `travel-advisor`），转换后重名会报错。
- `aexecute_skill` / `execute_skill` 把技能说明展开进当前这一轮（同一会话、同样的工具），每次重新读取 `SKILL.md`，改动立即生效。
- 安全：磁盘 backend 允许模型读写本地文件，shell 版本还能执行任意命令。它从不隐式开启，请搭配 `with_interrupt_on(...)`。
- 子 Agent 的 `tools` 可以用字符串写 marketplace 中工具的名字；`model` 字符串在构建 Agent 时才解析。

## 4. Agent 与 builder 的新增

- 事件 `TASK_TOKEN_SUMMARY`（每次运行一次，仅当模型返回了用量）和 `CAPABILITY_TOKEN_USAGE`（子 Agent 内每次 LLM 调用）；
  同时提供 `result.metadata["usage"]`。
- `with_max_iterations(n)` → `recursion_limit = 2n + 1`（在 deepagents 0.7.x 上实测）；用完后以新状态 `max_iterations`
  结束，进度保留在检查点。
- `with_project_memory(text)`、`agent.list_capabilities(type=None)`、`agent.marketplace`。
- 新增 builder 方法：`with_backend`、`with_local_workspace`、`with_skills_directory`、`with_plugin_directory`、
  `with_enabled_state`，以及新签名的 `with_skill`。
- 目录参数会展开 `~`；技能目录不存在时给出警告，而不是静默什么都不加载。
- 图在 `build()` 时编译，配置错误尽早暴露。

## 5. 示例、文档、测试

- 示例 02/04/08/09 和 readme/02/03/05/06 迁到新 API；新增 `readme/10_plugin_lifecycle.py`（无需 LLM）和
  `readme/11_skill_direct_invocation.py`。
- README 与 README_zh 重写了技能、磁盘插件、backend 与安全、安装缓存、直接调用、事件和参考表。
- 测试：从无到 129 个（技能/backend 21、loader 27、marketplace 25、缓存安装 12、scope 12、agent 选项 12、
  agent 行为 9、中断/取消 4、其他 7），在 Python 3.11 和 3.13 上通过。

## 6. 刻意没做的

- Java 的 Search/Plan/Execute/Reflect 相关机制（planner/reflector 模型、`iterationsHint`、轮次交接、`maxRounds`、
  `ResultComposer`、`TaskStore`）、`claudeCompatWorkspace`，以及 Java 的类路径扫描。
- 技能激活的事件标注（技能表现为对其 `SKILL.md` 的普通 `read_file` 调用）。
- `docs/readme/` 下已发布的平台文章仍是旧的技能写法。

## 不兼容改动一览

1. `regnexe.market` → `regnexe.marketplace`（无兼容层）。
2. `with_skill` 新签名，技能不再是子 Agent；`with_skill_dir` 删除。
3. 磁盘技能必须显式配置磁盘型 backend。
4. `with_directory` 只扫描带 manifest 的目录；旧的 `plugin.yaml` 能力列表格式不再读取。
5. 技能能力 id 由 `{plugin_id}.skill` 改为 `{plugin_id}.{name}`。
6. 重复 id 被拒绝，不再覆盖。
