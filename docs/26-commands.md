# 26 · 斜杠命令——命令协议 v2 与统一命令目录

> 命令不是 prompt 的装饰品，而是框架协议：与用户输入**彻底分离**、以独立消息进入
> loop、由各能力中间件自管、并可被**框架级机制**统一定向探测。
> 配套示例：[25_command_goal_demo.py](./examples/25_command_goal_demo.py)（真实模型全链路）。

## 协议 v2：命令与 prompt 彻底分离

| 规则 | 说明 |
| --- | --- |
| 输入永远原样透传 | 输入文本里的 `/xxx` 就是普通任务文本（`"/help"` 会直接进模型）；命令检测是**应用层职责** |
| 命令只走第二参数通道 | `agent.run("任务", RunOptions(commands=[...]))`——命令与任务文本是两条独立通道 |
| 字符串 = 纯命令名 | `"goal"`、`"help"`（容忍前导 `/`）；**不携带任务内容** |
| 结构化 = 命令名 + 参数 | `{"name": "skill", "args": "calc-verify"}`——`args` 即命令参数（如引用的具体技能名） |
| 命令 = 独立信息进 loop | 每条命令渲染成独立 user 消息（`[斜杠命令] /xxx`）先于任务消息落栈——模型全程可见、随记忆落盘，local 命令的执行报告也写入消息 |

```python
from se_agent import RunOptions

await agent.run("", RunOptions(commands=["help"]))                  # 纯命令 run：短路返回，steps=0
await agent.run("计算 37*73", RunOptions(commands=[{"name": "skill", "args": "calc-verify"}]))
await agent.run("计算 45*44", RunOptions(commands=["goal"]))        # 目标来自任务文本
```

## 两类命令

| 类型 | 语义 | 链路行为 |
| --- | --- | --- |
| **local**（不和模型交互） | 本地执行，一次 LLM 调用都不发生 | 任务为空 → 短路返回 local 结果；任务非空 → 执行报告写入命令消息后继续 run |
| **routed**（引到模型） | 处理权路由给声明它的能力中间件 | 中间件处理激活逻辑，能力正文/引导由其幂等注入 system |

## CommandMiddleware：协议层（不含业务）

```python
from se_agent import CommandMiddleware

agent = SEAgent(AgentConfig(..., middleware=[
    CommandMiddleware(compactor=my_compactor),   # /compact 的压缩机制依赖注入（不引用其他 middleware）
    SkillMiddleware(skills=...),                 # 自管 /skill
    GoalMiddleware(),                            # 自管 /goal
]))
```

| 职责 | 说明 |
| --- | --- |
| 解析与规范化 | `RunOptions.commands` → `{name, args}`；未知命令/参数错误 → 短路返回用法说明（不浪费一次调用） |
| local 内置 | `/help`（列命令，动态含路由命令与处理方）、`/compact`（一轮会话记忆就地压缩，机制注入）、`/off`（经 `clear_session` 协议清空链上所有中间件的会话激活状态） |
| 自定义 local 命令 | `CommandMiddleware(commands=[{"name": "freeze", "description": "...", "handler": fn}])`；重名/非法名 → ValueError |
| 发现式路由 | 运行时扫描 `scope.middlewares` 的 `command_routes` 声明——**零静态 import**，挂载即被发现 |
| 消息协议落点 | `patch["commandMessages"]` → runner 在 begin 前把命令落栈为独立 user 消息 |

**中间件自管命令的声明方式**（约定接口，声明留在中间件、聚合探测下沉为基础设施）：

```python
class GoalMiddleware:
    @property
    def command_routes(self):
        return {"goal": {"description": "进入目标模式", "handler": self._handle_goal_command}}
```

## 命令目录探测：前端选择器的数据源

框架级机制 [se_agent/commands.py](../se_agent/commands.py)——**三种输入，同一固定格式**：

```python
from se_agent import discover_commands

discover_commands([mw1, mw2, ...])   # 一组中间件实例
discover_commands(config)            # AgentConfig（实例化前即可探测，含 skills 配置糖展开）
discover_commands(agent)             # SEAgent 实例（装配后的完整链）
agent.commands                        # 实例便捷 property
```

固定输出（JSON-safe、不含 handler、按 name 排序，直接给前端渲染命令选择器）：

```json
{
  "version": 1,
  "commands": [
    {"name": "compact", "description": "对当前会话记忆执行一轮就地压缩", "kind": "local",  "owner": "commands", "usage": "/compact"},
    {"name": "goal",    "description": "进入目标模式：/goal",            "kind": "routed", "owner": "goal",     "usage": "/goal"},
    {"name": "skill",   "description": "激活技能并在本会话注入其指示",    "kind": "routed", "owner": "skills",   "usage": "/skill"}
  ]
}
```

- `kind`：`local`（本地执行）/ `routed`（能力中间件处理）——前端可据此区分交互形态
- `owner`：处理中间件名——用户知道命令归谁管
- **重名 → ValueError**：装配期暴露冲突，不静默覆盖；目录输入幂等透传

## 仲裁纪律（middleware 不打架）

- 幂等注入：能力正文/引导一律走 `append_unique_to_system`（按 marker 判重）——Retry 重试不产生重复段落
- 命名空间：`[待办清单]`/`[目标模式]`/`[技能:x]` 段落标记互不重叠，工具名前缀分离（`goal_*`/`todo_*`）
- 中间件之间零实例引用、零 import；跨能力引导只走 prompt 文本

## 示例与测试

- 示例：[25_command_goal_demo.py](./examples/25_command_goal_demo.py)——目录探测、`/help` 短路、结构化 skill 命令、`goal` 命令真模型全链路
- 测试：`tests/test_command_goal.py`（30 例：协议 v2 废除混排回归、三输入探测同源、重名拒绝、幂等注入）
