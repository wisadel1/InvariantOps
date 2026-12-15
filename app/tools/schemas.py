
def _build_template_no_tool(name: str, description: str) -> dict:
	return {
		"name": name,
		"description": description,
		"parameters": {
			"type": "object",
			"properties": {
				"template_no": {
					"type": "string",
					"description": "优惠券模板编号",
				}
			},
			"required": ["template_no"],
		},
	}


DIAGNOSE_STOCK_TOOL = _build_template_no_tool(
	name="diagnose_stock",
	description="对指定优惠券模板进行多次采样，诊断 MySQL 与 Redis 的剩余库存是否一致，并判断差异是瞬态收敛还是持续存在。",
)

INSPECT_COUPON_ISSUANCE_TOOL = _build_template_no_tool(
	name="inspect_coupon_issuance",
	description=(
		"核对指定优惠券模板的 issued_quantity 与 user_coupon 实际发券明细总数及状态分布（可用/已占用）是否一致。"
		"注意：此查询开销较大，仅在库存诊断发现不一致、怀疑计数漂移，或用户明确要求核对发券明细时调用。"
	),
)

INSPECT_ORDER_COUPON_CONSISTENCY_TOOL = _build_template_no_tool(
	name="inspect_order_coupon_consistency",
	description=(
		"排查指定优惠券模板下 user_coupon 与 orders 之间的跨表异常（包括已取消订单仍锁定券的僵尸占用券、"
		"有效订单未锁定券以及超时未关闭的 CREATED 订单）。仅在怀疑存在卡单、异常占用或需深挖库存差异根因时调用。"
	),
)

LIST_INVARIANTS_TOOL = {
	"name": "list_invariants",
	"description": (
		"查看当前业务系统登记的全部只读业务不变量规则（包括公式、收敛窗口、严重等级及对应排查工具）。"
		"当用户要求全面审计、询问系统支持检查哪些规则或需要先制定多步排查计划时调用。"
	),
	"parameters": {
		"type": "object",
		"properties": {},
		"required": [],
	},
}

VERIFY_COUPON_INVARIANTS_TOOL = _build_template_no_tool(
	name="verify_coupon_invariants",
	description=(
		"对指定优惠券模板执行全量确定性业务不变量验证：自动采集库存采样、发券明细和订单关联数据，"
		"由程序化规则裁决 PASS / FAIL / INCONCLUSIVE，并给出确定性根因代码与人工排查建议。"
		"适合用于全面体检，或在发现库存异常后做最终权威定性。"
	),
)

DIAGNOSIS_TOOLS = [
	LIST_INVARIANTS_TOOL,
	DIAGNOSE_STOCK_TOOL,
	INSPECT_COUPON_ISSUANCE_TOOL,
	INSPECT_ORDER_COUPON_CONSISTENCY_TOOL,
	VERIFY_COUPON_INVARIANTS_TOOL,
]
