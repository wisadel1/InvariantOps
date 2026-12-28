"""From repository root: python docs/runbooks/replay_claim.py (Docker Desktop, Python 3.12)."""
import base64
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import subprocess as sp
import time

if not __debug__:
    raise RuntimeError("Assertions are required")
ROOT = Path(__file__).resolve().parents[2]
PROJECT = "claimlab" + secrets.token_hex(6)
PREFIX = PROJECT + "-"
JAVA = PREFIX + "campus-coupon-1"
STOCK = "coupon:stock:1"
USERS = "coupon:claimed:users:1"


def run(service, *args, stdin=None):
    return sp.check_output(["docker", "exec", "-i", PREFIX + service + "-1", *args],
                           text=True, encoding="utf8", input=stdin).strip()


def sql(statement):
    return run("mysql", "sh", "-c", 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -BN campus_coupon',
               stdin=statement)


def redis(*args):
    return run("redis", "redis-cli", "--raw", *args)


def request(path, body=None, port=28480, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST" if body else "GET", path, json.dumps(body) if body else None,
                     {"Content-Type": "application/json", **(headers or {})})
        response = conn.getresponse()
        assert response.status == 200, (path, response.status)
        return json.loads(response.read())
    finally:
        conn.close()


def queue():
    password = run("rabbitmq", "printenv", "RABBITMQ_DEFAULT_PASS")
    auth = base64.b64encode(("week1:" + password).encode()).decode()
    return request("/api/queues/%2F/coupon.claim.queue", port=25774,
                   headers={"Authorization": "Basic " + auth})


def wait_for(predicate, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.1)
    raise TimeoutError("Expected state not observed. Inspect this isolated project before retrying.")


def claim():
    result = request("/api/coupon/claim", {"templateNo": "T202601", "userId": 1001})
    assert result["code"] == 0, result["code"]
    return "coupon:compensation:" + result["data"]["couponNo"]


def exercise():
    sql("""INSERT INTO coupon_template
        (id,template_no,name,total_quantity,issued_quantity,valid_start,valid_end)
        VALUES(1,'T202601','lab',100,0,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 7 DAY);""")
    assert redis("MSETNX", STOCK, "100", "coupon:stock:epoch:1", "lab") == "1"
    assert redis("HSET", "coupon:pending:1", "epoch", "lab", "rev", "0") == "2"
    first = claim()
    wait_for(lambda: redis("HGET", first, "state") == "COMPLETED")
    time.sleep(3)  # allow the first message to be acknowledged
    assert redis("SREM", USERS, "1001") == "1"
    second = claim()
    wait_for(lambda: redis("HGET", second, "state") == "COMPENSATED")
    sp.check_call(["docker", "kill", JAVA])
    try:
        wait_for(lambda: queue().get("messages_ready") == 1, timeout=18)
    finally:
        sp.check_call(["docker", "start", JAVA])
    wait_for(lambda: queue().get("message_stats", {}).get("redeliver", 0) >= 1, timeout=90)
    wait_for(lambda: queue().get("messages") == 0)
    assert redis("GET", STOCK) == "99"
    assert redis("HLEN", "coupon:pending:1") == "2"
    assert redis("SISMEMBER", USERS, "1001") == "1"
    assert sql("SELECT issued_quantity,(SELECT COUNT(*) FROM user_coupon) FROM coupon_template WHERE id=1;") == "1\t1"
    result = request("/api/agent/invariants/verify/T202601?samples=3&intervalMs=100",
                     headers={"X-Agent-Api-Key": run("campus-coupon", "printenv", "APP_AGENT_API_KEY"),
                              "X-Trace-Id": PROJECT})
    assert result["overallStatus"] == "PASS", result["overallStatus"]
    print("PASS: confirmed RabbitMQ redelivery, Redis 99, issued 1, rows 1")


def main():
    env = os.environ.copy()
    for key in ("MYSQL_ROOT_PASSWORD", "AGENT_API_KEY", "ADMIN_API_KEY", "INVARIANTOPS_API_KEY", "RABBITMQ_PASS"):
        env[key] = secrets.token_hex(20)
    env.update(RABBITMQ_USER="week1", ALERT_ENABLED="false")
    for key, port in zip(("JAVA", "MYSQL", "REDIS", "RABBITMQ", "RABBITMQ_MGMT"),
                         (28480, 23406, 26479, 25773, 25774)):
        env[key + "_PORT"] = "127.0.0.1:" + str(port)
    override = {"services": {"campus-coupon": {"image": PROJECT + ":test", "environment": {
        "APP_CLAIM_ASYNC_ENABLED": "true", "SPRING_RABBITMQ_USERNAME": "week1",
        "SPRING_RABBITMQ_PASSWORD": env["RABBITMQ_PASS"], "SPRING_RABBITMQ_LISTENER_SIMPLE_BATCH_SIZE": "10"}}}}
    cmd = ["docker", "compose", "-p", PROJECT, "--env-file", ".env.example", "-f", "docker-compose.yml", "-f", "-"]
    print("Isolated project", PROJECT, flush=True)
    try:
        sp.run(cmd + ["up", "--build", "-d", "--wait", "--wait-timeout", "150", "campus-coupon"],
               cwd=ROOT, env=env, text=True, input=json.dumps(override), check=True)
        exercise()
    finally:
        sp.run(cmd + ["stop"], cwd=ROOT, env=env, text=True, input=json.dumps(override), check=True)


if __name__ == "__main__":
    main()
