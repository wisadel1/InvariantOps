import asyncio
from typing import Any

from google import genai
from google.genai import types

from app.config import settings
from app.llm.prompts import INTENT_SYSTEM_PROMPT
from app.schemas.intent import IntentResult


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
	
	async def start_interaction(self, user_message: str, system_instruction: str, tools: list[dict[str, Any]] | None = None):
		kwargs: dict[str, Any] = {
			"model": self.model,
			"input": user_message,
			"system_instruction": system_instruction,
		}
		formatted_tools = self._format_tools(tools)
		if formatted_tools is not None:
			kwargs["tools"] = formatted_tools
		return await asyncio.to_thread(self.client.interactions.create,**kwargs)
	
	async def continue_interaction(self, previous_interaction_id: str,
	                         function_results: list[dict[str, Any]],
	                         tools: list[dict[str, Any]] | None = None):
		kwargs = {
			"model": self.model,
			"previous_interaction_id": previous_interaction_id,
			"input": function_results,
		}
		formatted_tools = self._format_tools(tools)
		if formatted_tools is not None:
			kwargs["tools"] = formatted_tools
		return await asyncio.to_thread(self.client.interactions.create, **kwargs)
	
	@staticmethod
	def _format_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
		if not tools:
			return None
		return [{"type": "function", **tool} for tool in tools]