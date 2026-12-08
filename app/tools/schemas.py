GET_COUPON_STOCK_TOOL = {
	"name": "get_coupon_stock",
	"description": "查询指定优惠券模板的库存信息",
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