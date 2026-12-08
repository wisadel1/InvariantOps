
from app.tools.executor import execute_tool


def test_tool_executor():
    # 测试正常调用
    result = execute_tool(
        "get_coupon_stock",
        {"template_no": "T17946323351294822"}
    )
    print("正常调用：", result)

    # 测试不存在的模板
    result = execute_tool(
        "get_coupon_stock",
        {"template_no": "T999"}
    )
    print("不存在的模板：", result)

    # 测试未知工具
    result = execute_tool(
        "delete_all_users",
        {}
    )
    print("未知工具：", result)

    # 测试非法参数
    result = execute_tool(
        "get_coupon_stock",
        {"template_no": ""}
    )
    print("非法参数：", result)

    # 测试多余参数
    result = execute_tool(
        "get_coupon_stock",
        {
            "template_no": "T17946323351294822",
            "user_id": 1
        }
    )
    print("多余参数：", result)


if __name__ == "__main__":
    test_tool_executor()
