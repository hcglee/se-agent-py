# 变更日志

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
