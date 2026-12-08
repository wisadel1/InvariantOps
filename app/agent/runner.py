import json

from app.llm.client import LLMClient
from app.tools.executor import execute_tool
from app.tools.schemas import GET_COUPON_STOCK_TOOL


class AgentRunner:
	def __init__(self):
		self.llm = LLMClient()
		
	def run(self, user_message: str) -> str:
		# 让gemini判断是否需要使用工具
		interaction = self.llm.request_tool_call(user_message)
		
		tools = [
			{
				"type": "function",
				**GET_COUPON_STOCK_TOOL
			}
		]
		
		# 设置调用轮次上限避免循环
		for _ in range(5):
			# 提取模型返回的工具调用请求
			function_calls = [
				step for step in (interaction.steps or [])
				if step.type == "function_call"
			]
			
			# 没有调用说明模型可以直接回答
			if not function_calls:
				return interaction.output_text or "模型没有返回文本内容"
			
			function_results = []
			
			for step in function_calls:
				result = execute_tool(
					step.name,
					step.arguments
				)
				
				function_results.append({
					"type": "function_result",
					"name": step.name,
					"call_id": step.id,
					"result": [
						{
							"type": "text",
							"text": json.dumps(
								result,
								ensure_ascii = False
							)
						}
					]
				})
			
			interaction = self.llm.client.interactions.create(
				model = self.llm.model,
				previous_interaction_id = interaction.id,
				input = function_results,
				tools = tools
			)
			
		raise RuntimeError("Agent 工具调用次数过多")
	
	def close(self):
		self.llm.close()