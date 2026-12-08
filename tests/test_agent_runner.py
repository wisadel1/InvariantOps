
from app.agent.runner import AgentRunner


def test_agent_runner():
    agent = AgentRunner()

    try:
        answer = agent.run(
            "帮我查询优惠券模板 T17946323351294822 的库存，"
            "并判断 Redis 和数据库中的库存是否一致。"
        )

        print("Agent 最终回答：")
        print(answer)

    finally:
        agent.close()


if __name__ == "__main__":
    test_agent_runner()
