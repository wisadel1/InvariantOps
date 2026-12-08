from platform import system

from google import genai
from google.genai import types

from app.config import settings
from app.llm.prompts import INTENT_SYSTEM_PROMPT
from app.schemas.intent import IntentResult
from app.tools.schemas import GET_COUPON_STOCK_TOOL


class LLMClient:
	def __init__(self):
		self.model = settings.gemini_model
		
		self.client = genai.Client(
			api_key = settings.gemini_api_key
		)
		
	def generate(
			self,
			prompt: str,
			system_instruction: str
	) -> str:
		response = self.client.models.generate_content(
			model = self.model,
			contents = prompt,
			config = types.GenerateContentConfig(
				system_instruction = system_instruction,
				temperature = 0.3,
				max_output_tokens = 512
			)
		)
		
		if response.text is None:
			raise RuntimeError("模型没有返回文本内容")
		
		return response.text
	
	def close(self):
		self.client.close()

	def classify_intent(self, user_message: str) -> IntentResult:
		interaction = self.client.interactions.create(
			model = self.model,
			input = user_message,
			system_instruction = INTENT_SYSTEM_PROMPT,
			response_format = {
				"type": "text",
				"mime_type": "application/json",
				"schema": IntentResult.model_json_schema()
			}
		)
		
		if not interaction.output_text:
			raise RuntimeError("模型没有返回意图识别结果")
		
		return IntentResult.model_validate_json(
			interaction.output_text
		)
	
	def request_tool_call(self, user_message: str):
		interaction = self.client.interactions.create(
			model = self.model,
			input = user_message,
			system_instruction = (
				"你是一个校园优惠券系统的智能运营助手。"
				"根据用户需求判断是否需要调用工具。"
				"如果用户询问优惠券库存，调用 get_coupon_stock。"
				"如果缺少必要参数，不要编造参数。"
				"不要编造任何库存数据。"
			),
			tools = [
				{
					"type": "function",
					"name": GET_COUPON_STOCK_TOOL["name"],
					"description": GET_COUPON_STOCK_TOOL["description"],
					"parameters": GET_COUPON_STOCK_TOOL["parameters"]
				}
			]
		)
		
		return interaction