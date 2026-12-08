"""09 · 真实模型 SuperAgent：trigger → Router → Worker → on_reply。"""
import asyncio

from se_agent import AgentConfig, SEAgent, create_siliconflow_model, create_super_agent


def make_agent(name: str, prompt: str) -> SEAgent:
    return SEAgent(AgentConfig(
        name=name,
        system_prompt=prompt,
        model=create_siliconflow_model(),
        max_steps=2,
    ))


async def main():
    router = make_agent(
        "router",
        "你是任务研判员。需要处理时，直接输出自包含的任务描述；闲聊或无需处理时只输出 ignore。",
    )
    worker = make_agent("worker", "你是客服，用简洁、准确的中文回答用户问题。")

    async def on_reply(reply):
        print(f"  [reply:{reply['kind']}] [{reply['threadKey']}] {reply['text']}")

    sa = create_super_agent({
        "name": "customer-service",
        "router": router,
        "worker": worker,
        "onReply": on_reply,
        "policy": {
            # 这是确定性的业务 gate，不替代 Router/Worker 的真实模型调用。
            "gate": lambda trigger: any(
                word in trigger["text"] for word in ("如何", "怎么", "?")
            ),
        },
    })

    print("提交触发：")
    triggers = [
        {"actor": "u1", "source": "web", "text": "如何重置密码？", "threadKey": "chat-u1"},
        {"actor": "u2", "source": "web", "text": "今天天气不错", "threadKey": "chat-u2"},
        {"actor": "u3", "source": "web", "text": "怎么申请退款？", "threadKey": "chat-u3"},
    ]
    for trigger in triggers:
        print(sa.submit(trigger))

    await sa.wait_idle()
    await asyncio.sleep(1)  # 等待 worker 的回复回调

    print("\n=== 统计 ===")
    print(f"ticket 数: {len(sa.tickets())}")
    print(f"eval 数: {len(sa.evals())}")
    print(f"回复数: {len(sa.replies())}")
    print(f"gate 过滤: {sa._threads['chat-u2']['triggers'][0]['text']}")

    await sa.close()


if __name__ == "__main__":
    asyncio.run(main())
