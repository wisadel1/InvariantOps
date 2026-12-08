from app.tools.arguments import GetCouponStockArgs
from app.tools.functions import get_coupon_stock

TOOL_REGISTRY = {
	"get_coupon_stock": {
		"args_model": GetCouponStockArgs,
		"function": get_coupon_stock
	}
}

def execute_tool(tool_name: str, argument: dict) -> dict:
	"""
	根据模型返回工具名称和参数执行工具
	:param tool_name: 工具名称
	:param argument: 参数
	:return:
	"""
	tool = TOOL_REGISTRY.get(tool_name)
	
	if tool is None:
		return {
			"success": False,
			"error": f"不允许调用工具：{tool_name}"
		}
	
	try:
		# 校验参数
		args = tool["args_model"].model_validate(argument)
		
		result = tool["function"](**args.model_dump())
		
		return result
	except Exception as e:
		return {
			"success": False,
			"error": f"工具执行失败：{str(e)}"
		}