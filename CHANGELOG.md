# 变更日志

## [Unreleased] — 2026-12-09 委派协作增强（workspace 文件共享 / 会话延续 / 后台执行 / org 并行）

### 新增 Workspace（se_agent/workspace.py）——文件透传的 workspace 方案

主/子 Agent 在同一空间下工作，解决多 Agent 协作的文件透传：

- **同环境**：主/子 Agent 共享同一 Workspace 实例（`LocalWorkspace` 落同一目录）
- **异构环境**（不在同一进程/主机）：上层 Workspace 服务 `serve_workspace`（stdlib 守护线程）
  + `HttpWorkspace` 客户端指向同一端点——抽象后仍是"同一空间"
- **输入落盘**：run 输入中的多模态 parts 由 runner 自动落入 `input/` 并替换为文本占位
  （纯文本模型也能处理文件）；外链 URL 尽力下载（失败占位不中断）
- **产出回收**：委派期间 workspace 快照 diff → 产出文件清单回传主 Agent
- `create_workspace_tools(ws)`：ws_list / ws_read / ws_write 三个 dict 形态工具；
  路径越界（..）拒绝
- `AgentConfig.workspace` / `RunOptions.workspace` / `RunContext.workspace` 全链路注入；
  委派/团队/组织默认把主 Agent 的 workspace 传给子 run

### create_agent_tool（tools/agent_tool.py）

- **workspace 共享**：主 Agent 的 workspace 默认共享给子 Agent（`args.files=false` 关闭）；
  产出文件经快照 diff 以清单回传（主 Agent 只收结论 + 文件清单）
- **会话延续**（`persistent=True`）：按 `args.session` 命名会话保存协作历史
  （任务→结论→产出文件），同名会话跨调用自动注入——子 Agent 记忆与主 Agent 相互独立
- **后台执行**（`background=True`）：委派立即返回 ticketId（主 Agent 可先做别的），
  `args.wait=ticketId` 收取结论（timeout_sec 可配）

### Team / Org（team/team.py, team/org.py）

- 输入多模态文件落共享 workspace（消息替换为占位）；成员/主管/下属 run 共享同一 workspace
- org 下属任务文本自动附当前可读文件清单；`create_team_tool` / `create_org_tool`
  经 create_agent_tool 自动获得全部能力
- **org 并行委派（fan-out/join）**：主管一轮多个 `@点名` → `asyncio.gather` 并行执行，
  全部汇报同轮回账；`_parse_route` → `_parse_routes`（多成员解析 + 同轮去重）；
  主管提示词说明并行委派格式

### Foreign agent（tools/foreign_agent.py）

- 无代码改动：经 create_agent_tool 包装后自动获得全部能力；
  `call_fn` 的 `opts.workspace` 携带共享空间（远端用 HttpWorkspace 指向同一服务）

### 其他

- `create_siliconflow_model` 支持 `SILICONFLOW_BASE_URL` / `SE_BASE_URL` 环境变量回退
- `se_agent` 导出 `LocalWorkspace` / `HttpWorkspace` / `serve_workspace` / `create_workspace_tools`

### 测试与文档

- 新增离线测试 6 项：workspace 共享 + 产出 diff、files=false、输入落盘（data URL/附件/坏 URL 占位）、
  ws 工具读写与越界拒绝、persistent 命名会话延续、background ticket、org 多 @ 解析
- 新增示例 [21_delegation_collab.py](docs/examples/21_delegation_collab.py)：真实模型验证
  会话延续（确认码复述）/ 后台执行（ticketId 立即返回 + 并行任务 + 收取）/
  workspace 文件共享（多模态输入落盘 + 子 Agent 读写产出）/ 异构环境（HTTP workspace 双端读写）
- 新增示例 [22_org_parallel.py](docs/examples/22_org_parallel.py)：真实模型验证
  org 并行委派（第 1 轮 fan-out 前后端并行 → join 后联调总结）+ workspace 文件共享
  （两位下属写 output/api.md / output/page.md，主管直接可读）
- 文档：15-agent-tool.md（workspace 章节）、17-org.md（文件共享）、19-foreign-agent.md
  （call_fn workspace 契约）、**23-workspace.md（新增独立章节：空间概念 / API /
  异构环境 / 与委派·团队·组织的关系 / API 速查）**、01-model.md（base_url 回退）、
  README 示例索引、CHANGELOG
- 验证：pytest 47/47 通过；示例 21 真实模型两次全过；
  org 并行委派真实模型验证（第 1 轮并行委派 2 成员 → 汇报齐全后联调）；07/08/17 既有示例无回归

## [Unreleased] — 2026-12-21 A2A 协议修复 + 示例与教程章节

> A2A 双向适配（`se_agent/a2a/`，此前已合入）经真实模型全链路评测后修复 2 个阻断级 bug，
> 并补齐示例与独立教程章节。

### 修复

- **a2a_server.py**：`execute_agent` 闭包定义后未挂载到 HTTP server
  （其他 5 个方法均已挂载）——任何 `message/send` / `message/stream` 任务必炸
  `'ThreadingHTTPServer' object has no attribute 'execute_agent'`
- **a2a_agent.py**：FAILED 任务的失败原因（`status.message` 文本）被消费侧
  无条件收为正常输出 → 远端执行失败被误报为 `completed`；现 failed 语义优先于任何文本

### 测试与文档

- 新增示例 [23_a2a_demo.py](docs/examples/23_a2a_demo.py)：真实模型验证
  A2A 全链路——AgentCard 发现 → `message/stream`(SSE) → artifact 回传真模型输出
  → task completed；断言 card 字段与输出内容
- 新增文档 [24-a2a.md](docs/24-a2a.md)：协议核心概念与映射表 / 双向 API /
  全链路示例 / 与委派树组合 / 边界与未覆盖（push notifications、tasks/get、多模态 parts）
- README 章节导航与示例索引、官网（侧边栏 ch24、首页互操作 A2A 卡、徽章 24 章 24 示例）、CHANGELOG
- 验证：pytest 25 项离线测试通过（真实模型测试因旧 Key 失效已换新 Key 重验通过项见 CI 记录）；
  示例 23 真实模型全链路通过

## [Unreleased] — 2026-12-21 MCP 真实 client + 三大能力接入 agent loop

> 此前 create_mcp_tools 为占位 stub（不含真实 MCP client，且有循环变量闭包 bug）。
> 本轮升级为真实 stdio JSON-RPC 实现，示例 + 独立教程章节（25-mcp-internals.md）。

### 新增

- **McpClient**（se_agent/mcp/mcp_client.py）：stdio 子进程 + JSON-RPC 2.0，
  initialize 握手（协议版本协商 / serverInfo / capabilities）→ notifications/initialized；
  tools/list·tools/call、resources/list·resources/read、prompts/list·prompts/get；
  isError 业务错误 → McpError（executor 包成 error 工具结果回给模型自行纠正）
- **connect_mcp(command, env, include_bridge)**：一条龙返回 (client, 工具表)——
  tools 直接进工具表（inputSchema 与 se-agent parameters 同构零转换）；
  **resources / prompts 以桥接工具暴露**（mcp_read_resource / mcp_get_prompt，
  不带参数时返回可用清单，agent 可自主发现）——三大能力全部接入 agent loop
- **示例** [24_mcp_demo.py](docs/examples/24_mcp_demo.py) + **server 实现**
  [mcp_demo_server.py](docs/examples/mcp_demo_server.py)（零第三方依赖 stdio
  JSON-RPC，完整实现 tools/resources/prompts 三大能力）：真实模型全链路——
  读 resource 指南 → 调 MCP 工具 → 取 prompt 模板，指南约定（注明模拟数据）
  真实影响模型输出
- **文档** [25-mcp-internals.md](docs/25-mcp-internals.md)：连接四步路径 /
  注册策略（tools 直连 vs 桥接的理由）/ 一次调用的完整旅程 / server 信息获取 /
  鉴权（stdio env 注入 vs HTTP OAuth 2.1）/ API 速查
- 修复 create_mcp_tools 占位 stub 的闭包 bug（多工具共用 execute 时全部
  调用最后一个工具名）

### 验证

- 离线：client ↔ server 三大能力 + 桥接工具 + isError 语义全通过
- 真实模型：示例 24 全链路通过（tool_calls 含 mcp_read_resource / get_weather /
  mcp_get_prompt，输出含「杭州」且按指南注明「模拟数据」）

## [Unreleased] — 2026-12-09 策略裁决类型化（StepDecision）

> **破坏性 API 变更**：`OrchestrationStrategy.after_step` 的返回值从字符串键 dict
> （`StrategyDecision = Dict[str, Any]`）改为类型化 `StepDecision` dataclass。
> 自定义策略需同步修改返回值。

### 变更动机

- 字符串键 dict 是弱契约：键名拼错（如 `{"Done": True}`）在运行期静默失配，
  引擎 `decision.get("done")` 拿到 False 后空转循环，IDE / 类型检查器无法防护
- 属性访问 + 语义构造器（`cont()` / `finish(output)`）让策略代码可静态检查、可读性更好
- 裁决本身是引擎与策略之间的封闭协议（只有 done/output 两个问题），封闭比开放更合适

### 改动清单

- **core/types/run.py**：删除 `StrategyDecision` 别名，新增 `StepDecision`
  （`dataclass(frozen=True)`：`done: bool` + `output: Optional[str]`，
  构造器 `cont()` / `finish(output)`）；ABC 签名 `after_step(...) -> StepDecision`
- **runtime/runner.py**：循环尾部消费改为 `if decision.done: finish_result(decision.output or "")`
- **strategies/react_strategy.py / plan_execute_strategy.py**：返回值改用 `StepDecision.cont()/.finish()`
- **se_agent/__init__.py**：导出 `StepDecision`
- **tests/test_se_agent.py**：`_NeverDoneStrategy` 改用 `StepDecision.cont()`
- **docs**：14-strategy.md（协议签名 + Cautious/Reflection 示例）、22-internals.md（主循环伪码）、
  examples/16_strategy_demo.py（OneShot）、examples/mini_strategy.py 与 mini_strategy_explained.md 同步

### 验证

- mini 教学示例（零依赖）输出与改动前一致
- 示例 16（真实模型）通过；pytest 41/41 通过

## [Unreleased] — 2026-12-08 真实 API 全面评测修复

> 范围：用硅基流动真实模型（GLM-5.3-Flash）对 41 项测试与 11 个示例做全面评测，
> 修复仅联网运行才能暴露的 7 个缺陷。评测结论：41/41 测试通过、11/11 示例通过。
> 本段对应本地提交 `5a27040`。

### 协议层（protocol/chat_provider.py）

- **修复流式解析崩溃**：`resp.ait_lines()` 为笔误（httpx 正确方法是 `aiter_lines()`），
  导致所有流式 LLM 调用在读取 SSE 行时抛 `AttributeError`——此前离线测试无法覆盖，
  真实调用下 9 个模型测试全部失败。
- **修复 `_schema_to_dict` 类型假设**：请求 tools 元素可能是 Tool 对象、ToolSchema dict
  或线上格式 dict；此前只按对象处理，结构化输出虚拟工具（dict）触发
  `'dict' object has no attribute 'name'`。现统一兼容三种形态并输出线上格式。
- **补齐密钥回退链**：`create_siliconflow_model()` 的 api_key 此前只读
  `SILICONFLOW_API_KEY`，现补上 `SE_API_KEY` 通用回退（与模型名回退 `SE_MODEL` 对齐）。

### Team（team/team.py）

- **修复 `_add_usage` 的 Python 陷阱**：`getattr(u, "x", u.get("x", 0))` 中的 default
  表达式**总是被求值**——`TokenUsage` 对象没有 `.get` 方法即抛
  `AttributeError`（Team 会话首轮即失败）。改为显式 dict / 对象双分支。

### Org（team/org.py）

- **修复主管轮判定反转**：`_manager_prompt(round <= max)` 在每轮都为
  `final=True`——主管从第一轮就被要求"已达委派上限、基于已有汇报直接答复"，
  导致永远不委派（delegations 恒空）。正确语义为仅最后一轮强制答复：
  `round == self._max`。
- **修复事件不冒泡**：org 的事件通道从未被写入，`run` 迭代器静默无输出。
  现将主管 run 与下属 run 的事件桥接进 `_EventChannel`，
  `render_run(run, show_role=True)` 可实时渲染 `── [角色] ──` 思考框与发言流。

### SuperAgent（superagent/superagent.py）

- **修复无效自增**：`++self._eval_seq` / `++self._ticket_seq` 在 Python 中是双重
  正号运算（值不变），id 恒为 `e-0` / `t-0` 导致 ticket 键冲突。改为标准自增。
- **修复 `wait_idle` 竞态**：`create_task` 创建的 eval 任务首次调度前 `_busy`
  尚未递增，`wait_idle` 会误判空闲立即返回（统计时 evals/replies 恒 0）。
  现先 `await asyncio.sleep(0)` 让已创建任务获得首次调度再检查计数。

### 示例与测试

- `docs/examples/09_superagent.py`：补缺失的 `create_siliconflow_model` 导入。
- `docs/examples/08_org.py`：任务描述显式表达委派意图（模型中立写法，不绑措辞）。
- `tests/test_se_agent.py`：Org 用例任务同样补委派意图说明。

### 验证

- 全量测试：**41 passed**（31 离线 + 9 真实模型），耗时 3m09s
- 示例：**11/11 PASS**（00–10，真实模型驱动）
- 委派链端到端验证：轮 1 委派 backend → 轮 2 基于 backend 汇报委派 frontend → 汇总
- SuperAgent 端到端验证：gate 过滤闲聊、2 工单 / 2 研判 / 4 回复

### 兼容性说明

- 全部修复为行为纠正，不改变公开 API 签名。
- `create_siliconflow_model()` 新增 `SE_API_KEY` 回退属于宽松化增强，
  显式 `SILICONFLOW_API_KEY` 优先级不变。
