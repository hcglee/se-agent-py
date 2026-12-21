"""24-a2a 教程配套：A2A（Agent2Agent）协议全链路演示。

用真实模型验证框架的双向 A2A 适配（se_agent/a2a/）：
1. serve_a2a 暴露侧：本地 SEAgent → A2A server（AgentCard 发现 + JSON-RPC/SSE）
2. AgentCard 能力发现：任何 A2A 客户端的第一步（name / capabilities / skills）
3. create_a2a_agent 消费侧：远端 A2A agent → AnyAgent（message/stream SSE 优先，
   artifact 文本为输出；abort → tasks/cancel 兜底）

一次委派 = 一个 A2A task：execute 开始 → status(WORKING)；
run completed → artifact(result 文本) + status(COMPLETED)。

运行：PYTHONPATH=项目根 python3 docs/examples/23_a2a_demo.py
"""
import asyncio
import json
import urllib.request

from se_agent import (
    SEAgent, AgentConfig,
    create_siliconflow_model, serve_a2a, create_a2a_agent,
)


async def main() -> None:
    # 1) 暴露侧：本地 expert agent → 挂为 A2A server（port=0 用临时端口）
    expert = SEAgent(AgentConfig(
        name="weather-expert",
        system_prompt=(
            "你是天气查询专家。用户会直接给你一个城市名。"
            "回答必须以「<城市名>天气提示：」开头，再用一句话给出一般性天气建议，不要反问。"
        ),
        model=create_siliconflow_model(),
        max_steps=2,
    ))
    server = serve_a2a({"agent": expert, "port": 0})
    print(f"A2A server: {server.url}")

    # 2) AgentCard 能力发现（协议规定的第一步；名字来自 agent.name）
    card = json.load(urllib.request.urlopen(
        server.url.rstrip("/") + "/.well-known/agent-card.json"))
    assert card["name"] == "weather-expert", card["name"]
    assert card["capabilities"]["streaming"] is True
    assert card["skills"], card["skills"]
    print(f"AgentCard: name={card['name']} streaming={card['capabilities']['streaming']}")
    print(f"skills: {[s['id'] for s in card['skills']]}")

    # 3) 消费侧：远端 A2A agent → AnyAgent（.run / await 与本地 agent 同形态）
    remote = create_a2a_agent({"baseUrl": server.url, "timeoutMs": 120000})
    handle = remote.run("杭州", {"context": {"source": "a2a-demo"}})
    result = await handle

    assert result["status"] == "completed", result
    assert result["output"], "artifact 文本不应为空"
    assert "杭州" in result["output"], f"输出应包含城市名：{result['output'][:60]}"
    print(f"task: {result['status']}，artifact 文本 = {result['output'].strip()[:46]}…")

    server.close()
    print("A2A 全链路演示通过（AgentCard 发现 → message/stream SSE → artifact 回传）。")


if __name__ == "__main__":
    asyncio.run(main())
