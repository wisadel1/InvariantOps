import json
from typing import Any
from uuid import uuid4

from app.harness.context import (
    HarnessContext,
    ToolCallBudgetExceededError,
    ToolNotAllowedError,
)
from app.harness.exceptions import ToolArgumentsError, ToolExecutionError
from app.harness.policy import HarnessPolicy
from app.harness.registry import ToolNotFoundError
from app.harness.runner import HarnessRunner
from app.llm.client import LLMClient
from app.llm.prompts import DIAGNOSIS_AGENT_SYSTEM_PROMPT
from app.schemas.harness import HarnessTask


class AgentRunner:
    def __init__(
        self,
        llm_client: LLMClient,
        harness_runner: HarnessRunner,
        tools: list[dict[str, Any]],
        system_instruction: str = DIAGNOSIS_AGENT_SYSTEM_PROMPT,
        max_turns: int = 5,
    ):
        self.llm = llm_client
        self.harness = harness_runner
        self.tools = tools
        self.system_instruction = system_instruction
        if max_turns < 1:
            raise ValueError("max_turns 必须大于 0")
        self.max_turns = max_turns

    async def run(
        self,
        user_message: str,
        policy: HarnessPolicy | None = None,
    ) -> HarnessTask:
        active_policy = policy or HarnessPolicy(
            allowed_tools={tool["name"] for tool in self.tools},
        )
        task = HarnessTask(task_id=uuid4())

        async def operation(context: HarnessContext) -> dict[str, Any]:
            tool_outputs: list[dict[str, Any]] = []
            verification_report: dict[str, Any] | None = None

            interaction = await self.llm.start_interaction(
                user_message,
                self.system_instruction,
                self.tools,
            )
            for turn in range(self.max_turns):
                function_calls = [
                    step
                    for step in (interaction.steps or [])
                    if step.type == "function_call"
                ]

                if not function_calls:
                    return {
                        "answer": interaction.output_text
                        or "模型没有返回文本内容",
                        "stop_reason": "completed",
                        "turns": turn + 1,
                        "verification_report": verification_report,
                        "tool_outputs": tool_outputs,
                    }

                function_results = []
                for step in function_calls:
                    try:
                        result = await self.harness.execute_tool(
                            context,
                            step.name,
                            step.arguments,
                        )
                        if isinstance(result, dict):
                            tool_outputs.append(
                                {
                                    "tool_name": step.name,
                                    "output": result,
                                }
                            )
                            if step.name in (
                                "verify_invariants",
                                "verify_coupon_invariants",
                            ):
                                verification_report = result
                    except (
                        ToolNotFoundError,
                        ToolNotAllowedError,
                        ToolCallBudgetExceededError,
                        ToolArgumentsError,
                        ToolExecutionError,
                    ) as exc:
                        result = {
                            "success": False,
                            "error": str(exc),
                        }

                    function_results.append(
                        {
                            "type": "function_result",
                            "name": step.name,
                            "call_id": step.id,
                            "result": [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        result,
                                        ensure_ascii=False,
                                    ),
                                }
                            ],
                        }
                    )

                interaction = await self.llm.continue_interaction(
                    interaction.id,
                    function_results,
                    self.tools,
                )

            return {
                "answer": "已经达到最大分析轮次限制，请提供更具体的模板信息后重试",
                "stop_reason": "max_turns_exceeded",
                "turns": self.max_turns,
                "verification_report": verification_report,
                "tool_outputs": tool_outputs,
            }

        return await self.harness.run_task(task, active_policy, operation)
