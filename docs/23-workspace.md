# 23 · Workspace —— 多 Agent 共享文件空间

> 多 Agent 协作的文件透传用 **workspace（共享文件空间）** 解决：主/子 Agent 在**同一空间**下读写文件。
> 同环境共享实例；异构环境通过上层 Workspace 服务抽象成同一空间。
> 配套示例：[21_delegation_collab.py](./examples/21_delegation_collab.py)（四段演示）、[22_org_parallel.py](./examples/22_org_parallel.py)（org 并行 + workspace）。

## 为什么是 workspace

委派时"把文件传给子 Agent"有两种思路：

| 方案 | 做法 | 问题 |
| --- | --- | --- |
| 消息内嵌 parts | 把 `image_url` 等 parts 拼进子 run 输入 | 纯文本模型直接 400；大文件挤占上下文；产出文件难以回传 |
| **workspace 共享空间** | 主/子 Agent 读写同一份文件空间，消息里只有**路径占位** | 模型无关（文本模型也能处理文件）；产出经快照 diff 自动回传 |

se-agent-py 采用 workspace 方案，并把三个动作做成框架内建：

1. **输入落盘**：run 输入中的多模态 parts（data URL / 附件文本）自动写入 `input/`，消息中替换为文本占位——纯文本模型也能处理文件
2. **委派共享**：`create_agent_tool` 默认把主 Agent 的 workspace 传给子 run（`args.files=false` 关闭）
3. **产出回收**：委派期间 workspace 快照 diff，新增文件以清单回传主 Agent

## 快速上手

```python
import asyncio
from se_agent import SEAgent, AgentConfig, tool, LocalWorkspace, create_workspace_tools

async def main():
    ws = LocalWorkspace("./team-workspace")      # 共享空间：一个目录

    reviewer = SEAgent(AgentConfig(
        name="reviewer",
        system_prompt="用 ws_read 读取输入文件评审，用 ws_write 写入 output/review.md",
        model=create_siliconflow_model(),
        tools=create_workspace_tools(ws),        # ws_list / ws_read / ws_write
        workspace=ws,                            # 子 Agent 自身也配置同一空间
    ))

    lead = SEAgent(AgentConfig(
        name="lead",
        system_prompt="委派评审任务，汇报结论与产出文件",
        model=create_siliconflow_model(),
        workspace=ws,                            # 主 Agent 配置 workspace
        # tools=[create_agent_tool(agent=reviewer)]  # 委派时自动共享 workspace
    ))

    # 输入中的多模态文件自动落入 workspace（消息替换为文本占位）
    result = await lead.run([
        {"type": "text", "text": "评审需求规格"},
        {"type": "file", "name": "spec.md", "text": "需求正文……"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}},
    ])

    print(result.output)                          # 结论 + 【产出文件（workspace 共享空间）】清单
    print(await ws.list())                        # ['input/spec.md', 'input/image-2.png', 'output/review.md']

asyncio.run(main())
```

运行效果（真实模型，见示例 21）：子 Agent 用 `ws_read` 读到 `input/spec.md` 完成评审，
用 `ws_write` 产出 `output/review.md`；委派结果把产出文件清单回传主 Agent，
主 Agent 侧直接可读同一份文件——**主/子 Agent 在同一空间下工作**。

## API

### LocalWorkspace

```python
from se_agent import LocalWorkspace

ws = LocalWorkspace("./root-dir")     # 目录不存在会自动创建
await ws.write("output/a.md", "文本") # 写入（str/bytes），返回相对路径
data = await ws.read("output/a.md")   # 读取，返回 bytes
files = await ws.list("output/")      # 列出（前缀过滤），返回排序后的相对路径列表
```

路径安全：拒绝 `..` 越界与绝对路径；重名写入不覆盖（`_unique_path` 追加 `-1/-2` 后缀）。

### HttpWorkspace + serve_workspace（异构环境）

主/子 Agent 无法处于同一进程/主机时，由**上层 Workspace 服务**背书：

```python
from se_agent import serve_workspace, HttpWorkspace

httpd, url = serve_workspace("./team-workspace")   # stdlib 守护线程，立即开始服务
try:
    remote = HttpWorkspace(url)                    # "另一台机器"上的子 Agent 视角
    await remote.write("remote/notice.txt", "来自远端")   # PUT  /files/{path}
    await remote.read("output/review.md")                 # GET  /files/{path}
    await remote.list("output/")                          # GET  /files?prefix=...
finally:
    httpd.shutdown()
```

主侧继续用 `LocalWorkspace("./team-workspace")`——远端写的文件主侧立即可见，
**抽象后仍是"同一空间"**。REST 约定只有三条（PUT / GET / 列表），业务侧可自行实现服务端。

### create_workspace_tools

```python
from se_agent import LocalWorkspace, create_workspace_tools

ws = LocalWorkspace("./ws")
tools = create_workspace_tools(ws)   # dict 形态三件套，直接进 AgentConfig.tools
# ws_list(prefix?)   列出文件
# ws_read(path)      读取文本（bytes 按 utf-8 容错解码）
# ws_write(path, content)  写入文本
```

需要读写共享空间的 Agent 都应注册这三件套（主 Agent 读取子 Agent 产出、
org 主管读下属产出、team 成员读会议附件，都是它们）。

### ingest_input_files（输入落盘）

框架在 run 启动时自动调用（runner boot）；team / org 的输入落盘也走它：

```python
from se_agent.workspace import ingest_input_files

new_input, stored = await ingest_input_files(input, ws)
# 非 text parts → 写入 input/，替换为 "[文件] input/xxx（已存入 workspace）" 文本占位
# data URL 直接解码；http(s) 外链尽力下载（失败占位注明原始 URL，不中断运行）
# input 为 str 时原样返回（无文件）
```

## 与委派/团队/组织的关系

| 层 | workspace 行为 |
| --- | --- |
| `create_agent_tool` 委派 | 默认共享主 run 的 workspace 给子 run；产出 = 委派期间的快照 diff；`args.files=false` 关闭 |
| persistent 会话延续 | 协作历史记录产出文件清单，同名会话再次委派时随历史注入 |
| Team | 输入文件落共享空间，成员输入附「收到的文件」清单；成员 run 继承 workspace |
| Org | 主管/下属共享同一空间；下属任务文本自动附当前可读文件清单；并行委派（fan-out）下多人写同一空间 |
| Foreign Agent | `call_fn` 的 `opts.workspace` 携带共享空间；远端用 `HttpWorkspace` 指向同一服务 |

workspace 的注入链路：`AgentConfig.workspace`（Agent 级默认）→ `RunOptions.workspace`
（单次 run 覆盖，委派时由 agent_tool 传入）→ `RunContext.workspace`（工具/策略可读）。

## 异构环境完整示例

见 [21_delegation_collab.py](./examples/21_delegation_collab.py) 第 4 段：`serve_workspace`
起服务后，`HttpWorkspace` 客户端（模拟另一台机器）写入 `remote/notice.txt`，
主侧 `LocalWorkspace` 立即可见；远端也能读到主侧子 Agent 的产出 `output/review.md`。

## API 速查

| 名称 | 用途 |
| --- | --- |
| `LocalWorkspace(root)` | 本地目录空间（同环境共享实例 = 同一目录） |
| `HttpWorkspace(base_url)` | 远端空间客户端（异构环境） |
| `serve_workspace(root, host, port=0)` | 起 Workspace 服务，返回 `(server, base_url)`；`server.shutdown()` 停止 |
| `create_workspace_tools(ws)` | `ws_list` / `ws_read` / `ws_write` 三件套 |
| `ingest_input_files(input, ws)` | run 输入多模态 parts → 落盘 + 占位替换 |
| `AgentConfig.workspace` / `RunOptions.workspace` | 空间注入入口 |
| 委派 `args.files` | 是否共享 workspace（默认 true） |

## 边界说明

- workspace 是**文件空间**，不是数据库：适合产物文件、输入附件、评审报告；不适合高频结构化状态
- 外链下载尽力而为（失败不中断运行，占位注明来源）；内网不可达环境建议主 Agent 侧先取回文件再入 run
- `serve_workspace` 是零依赖的参考实现（stdlib 线程服务），生产部署可换成对象存储后端实现同一契约（write/read/list）
