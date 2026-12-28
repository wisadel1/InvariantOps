from app.llm.client import LLMClient

def test_gemini_connection():
	client = LLMClient()
	
	try:
		answer = client.generate(
			prompt = "请用一句话介绍什么是优惠券库存。",
			system_instruction = "你是一个专业的优惠券运营助手，请使用中文回答。"
		)
		
		print("Gemini 返回结果：")
		print(answer)
		
		assert answer.strip() != ""
	finally:
		client.close()
		
if __name__ == "__main__":
	test_gemini_connection()