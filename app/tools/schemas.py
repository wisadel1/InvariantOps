
DIAGNOSE_STOCK_TOOL = {
	"name": "diagnose_stock",
	"description": "对指定优惠券模板进行多次采样，诊断 MySQL 与 Redis 的剩余库存是否一致，并判断差异是瞬态收敛还是持续存在。",
	"parameters": {
		"type": "object",
		"properties": {
			"template_no": {
				"type": "string",
				"description": "优惠券模板编号"
			}
		},
		"required": ["template_no"]
	}
}