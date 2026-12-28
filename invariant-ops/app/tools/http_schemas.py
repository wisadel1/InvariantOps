HTTP_DIAGNOSIS_TOOLS = [
    {
        "name": "list_invariants",
        "description": "列出系统支持的只读业务不变量规则元数据。",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_stock_snapshot",
        "description": "获取指定优惠券模板的单次库存快照。",
        "parameters": {
            "type": "object",
            "properties": {"template_no": {"type": "string"}},
            "required": ["template_no"],
        },
    },
    {
        "name": "verify_invariants",
        "description": "调用 Java 确定性不变量验证 API（3~5 次采样）。",
        "parameters": {
            "type": "object",
            "properties": {
                "template_no": {"type": "string"},
                "samples": {"type": "integer"},
                "interval_ms": {"type": "integer"},
            },
            "required": ["template_no"],
        },
    },
    {
        "name": "audit_issuance",
        "description": "调用 Java 发券明细审计 API。",
        "parameters": {
            "type": "object",
            "properties": {
                "template_no": {"type": "string"},
                "page": {"type": "integer"},
                "page_size": {"type": "integer"},
            },
            "required": ["template_no"],
        },
    },
    {
        "name": "audit_orders",
        "description": "调用 Java 订单与优惠券三态绑定审计 API。",
        "parameters": {
            "type": "object",
            "properties": {
                "template_no": {"type": "string"},
                "sample_limit": {"type": "integer"},
            },
            "required": ["template_no"],
        },
    },
    {
        "name": "search_logs",
        "description": "受控检索 Java 结构化 JSONL 日志（不可信文本线索）。",
        "parameters": {
            "type": "object",
            "properties": {
                "filter_trace_id": {"type": "string"},
                "from_time": {"type": "string"},
                "to_time": {"type": "string"},
                "level": {"type": "string"},
                "keyword": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
    },
]
