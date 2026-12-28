"""Strict output for the tested SiliconFlow chat endpoint only."""
from app.agent.plan_guard import HYPOTHESES, TOOL_ARGS
from app.schemas.hypothesis import OpenCandidate
from app.tools.http_register import READ_ONLY_TOOL_NAMES


def supports_schema(model):
    return (type(model).__module__.startswith("langchain_openai")
            and str(model.root_client.base_url).rstrip("/") == "https://api.siliconflow.cn/v1"
            and model.model_name == "deepseek-ai/DeepSeek-V4.1-Flash")


def candidate_schema(refs):
    candidate = OpenCandidate.model_json_schema()
    fields = candidate["properties"]
    candidate["required"] = list(fields)
    for name in ("supporting_evidence_ids", "opposing_evidence_ids"):
        fields[name]["items"]["enum"] = sorted(refs)
    return candidate


def closed_object(properties):
    return {"type": "object", "additionalProperties": False,
            "properties": properties, "required": list(properties)}


def plan_format(template_no, refs, remaining):
    choices = []
    for name in sorted(READ_ONLY_TOOL_NAMES):
        args = TOOL_ARGS[name].model_json_schema()
        fields = args["properties"]
        args["required"] = list(fields)
        for field in fields.values():
            field.pop("default", None)
        if "template_no" in fields:
            fields["template_no"]["enum"] = [template_no]
        choices.append(closed_object({"name": {"type": "string", "enum": [name]}, "args": args}))

    labels = [{"type": "null"}, {"type": "string", "enum": list(HYPOTHESES)}]
    if refs:
        labels.append(candidate_schema(refs))
    schema = closed_object({
        "next_tools": {"type": "array", "maxItems": remaining, "items": {"anyOf": choices}},
        "hypothesis": {"anyOf": labels},
    })
    return {"type": "json_schema", "json_schema": {
        "name": "investigation_plan", "strict": True, "schema": schema,
    }}
