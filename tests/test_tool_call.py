from app.llm.client import LLMClient


def test_tool_call():
	client = LLMClient()
	
	try:
		interaction = client.request_tool_call(
			"帮我查询优惠券模板 T17946323351294822 的库存"
		)
		
		print("模型返回结果：")
		print(interaction)
		
		print("\n模型文本数出：")
		print(interaction.output_text)
	finally:
		client.close()
		
if __name__ == "__main__":
	test_tool_call()