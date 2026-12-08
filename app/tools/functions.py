from app.config import settings
from app.llm.client import LLMClient


def get_coupon_stock(template_no: str) -> dict:
	"""
	模拟查询优惠券库存
	当前使用固定数据，后续替换
	:param template_no: 模板券编号
	:return: 查询到的模板
	"""
	
	headers = {
		"X-Agent-Api-Key": settings.java_agent_api_key
	}
	
	result = await client.get
	
	if result is None:
		return {
			"success": False,
			"error": "优惠券模板类不存在"
		}
	
	return {
		"success": True,
		"data": result
	}