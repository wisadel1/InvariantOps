from app.llm.client import LLMClient


def test_intent_classification():
	client = LLMClient()
	
	test_cases = [
		{
			"message": "帮我看看优惠券还剩多少",
			"expected": "coupon_stock_query",
		},
		{
			"message": "查询订单 ORDER01 的状态",
			"expected": "order_query"
		},
		{
			"message": "帮我删除所有优惠券模板",
			"expected": "unknown"
		},
		{
			"message": "你好，你能做什么",
			"expected": "general_chat"
		}
	]
	
	try:
		for case in test_cases:
			result = client.classify_intent(
				case["message"]
			)
			
			print("\n用户输入：", case["message"])
			print("模型识别：", result.intent)
			print("判断理由：", result.reason)
			print("预期结果：", case["expected"])
			
			assert result.intent == case["expected"]
	finally:
		client.close()
	
if __name__ == "__main__":
	test_intent_classification()