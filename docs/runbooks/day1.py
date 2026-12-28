"""Run from repository root with Python 3.12 and Docker Desktop."""
import json
import os
import secrets
import subprocess as sp

import replay_claim as lab


def exercise(key):
    lab.sql("""INSERT INTO coupon_template
        (id,template_no,name,total_quantity,issued_quantity,valid_start,valid_end)
        VALUES(1,'T202601','day1',100,0,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 7 DAY);""")
    assert lab.redis("MSETNX", lab.STOCK, "100", "coupon:stock:epoch:1", "day1") == "1"
    assert lab.redis("HSET", "coupon:pending:1", "epoch", "day1", "rev", "0") == "2"
    token = lab.claim()
    lab.wait_for(lambda: lab.redis("HGET", token, "state") == "COMPLETED")

    def drained():
        q = lab.queue()
        return q.get("messages") == 0 and q.get("message_stats", {}).get("ack", 0) >= 1

    lab.wait_for(drained)
    q = lab.queue()
    stats = q["message_stats"]
    print("RabbitMQ", {k: stats.get(k) for k in ("publish", "deliver", "ack")}, q["messages"])
    assert lab.redis("GET", lab.STOCK) == "99"
    assert lab.redis("SISMEMBER", lab.USERS, "1001") == "1"
    assert lab.sql("SELECT issued_quantity,(SELECT COUNT(*) FROM user_coupon) "
                   "FROM coupon_template WHERE id=1;") == "1\t1"
    print("COMPLETED Redis=99 issued=1 rows=1")
    headers = {"X-Api-Key": key}
    res = lab.request("/investigations", {"templateNo": "T202601",
                      "userRequest": "排查 T202601 库存一致性"}, 28481, headers)
    print("investigation", res.get("status"), res.get("finalStatus"))
    report = lab.request("/investigations/" + res["diagnosisId"] + "/report", port=28481, headers=headers)
    meta = report["metadata"]
    verdict = report.get("deterministic_verification", report.get("deterministicVerification"))
    trace = report.get("execution_trace", report.get("executionTrace"))
    print("report", list(report), "verification", list(verdict or {}), "trace", len(trace or []))
    assert res["finalStatus"] == meta.get("final_status", meta.get("finalStatus")) == "HEALTHY"
    assert verdict.get("overall_status", verdict.get("overallStatus")) == "PASS"
    assert len(trace) == 1 and trace[0]["status"] == "SUCCESS"
    assert trace[0].get("tool_name", trace[0].get("toolName")) == "verify_invariants"
    print("PASS: HEALTHY, verify_invariants SUCCESS")


def main(scenario=None, *, pause_consumer=True):
    env = os.environ.copy()
    for name in ("MYSQL_ROOT_PASSWORD", "AGENT_API_KEY", "ADMIN_API_KEY", "INVARIANTOPS_API_KEY", "RABBITMQ_PASS"):
        env[name] = secrets.token_hex(20)
    env.update(RABBITMQ_USER="week1", ALERT_ENABLED="false", GEMINI_API_KEY="", OPENAI_API_KEY="",
               OPENAI_BASE_URL="", LLM_PROVIDER="gemini")
    for name, port in zip(("JAVA", "MYSQL", "REDIS", "RABBITMQ", "RABBITMQ_MGMT", "AGENT"),
                          (28480, 23406, 26479, 25773, 25774, 28481), strict=True):
        env[name + "_PORT"] = "127.0.0.1:" + str(port)
    override = {"services": {"campus-coupon": {"environment": {
        "APP_CLAIM_ASYNC_ENABLED": "true", "SPRING_RABBITMQ_USERNAME": "week1",
        "SPRING_RABBITMQ_PASSWORD": env["RABBITMQ_PASS"]}}}}
    if scenario and pause_consumer:
        override["services"]["campus-coupon"]["environment"]["SPRING_RABBITMQ_LISTENER_SIMPLE_AUTO_STARTUP"] = "false"
    cmd = ["docker", "compose", "-p", lab.PROJECT, "--env-file", ".env.example",
           "-f", "docker-compose.yml", "-f", "-"]

    def compose(*args, java_env=None):
        if java_env:
            override["services"]["campus-coupon"]["environment"].update(java_env)
        sp.run(cmd + list(args), cwd=lab.ROOT, env=env, text=True, input=json.dumps(override), check=True)

    print("Isolated project", lab.PROJECT, flush=True)
    compose("config", "--quiet")
    try:
        compose("up", "--build", "-d", "--wait", "--wait-timeout", "180")
        if scenario:
            scenario(env["INVARIANTOPS_API_KEY"], compose)
        else:
            exercise(env["INVARIANTOPS_API_KEY"])
    finally:
        compose("stop")


if __name__ == "__main__":
    main()
