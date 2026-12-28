"""Isolated startup delay. No repair or approval requests."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
import time

import day1
import replay_claim as lab

N = 1000


def claim(uid):
    result = lab.request("/api/coupon/claim", {"templateNo": "T202601", "userId": uid})
    assert result["code"] == 0, result["code"]
    return uid, result["data"]["couponNo"]


def counts():
    return tuple(map(int, lab.sql("SELECT issued_quantity,(SELECT COUNT(*) FROM user_coupon),"
                                  "(SELECT COUNT(*) FROM claim_review) FROM coupon_template WHERE id=1;").split()))


def diagnose(key):
    verify = lab.request("/api/agent/invariants/verify/T202601?samples=3&intervalMs=100",
                         headers={"X-Agent-Api-Key": lab.run("campus-coupon", "printenv", "APP_AGENT_API_KEY"),
                                  "X-Trace-Id": lab.PROJECT})
    print("verify", verify["overallStatus"], verify["rootCauseCodes"],
          [s["difference"] for s in verify["samplesDetail"]])
    res = lab.request("/investigations", {"templateNo": "T202601", "userRequest": "排查 T202601 库存"},
                      28481, {"X-Api-Key": key})
    print("diagnosis", res["status"], res.get("finalStatus"), res.get("proposalStatus"))
    print("proposals", lab.sql("SELECT action_type,status,observed_redis_remaining,"
                               "recommended_target_value FROM repair_proposal;"))
    return res.get("finalStatus")


def recovery():
    start = time.monotonic()
    first = None
    while time.monotonic() - start < 180:
        issued, rows, reviews = counts()
        elapsed = time.monotonic() - start
        if rows and first is None:
            first = elapsed
        if rows:
            stock = int(lab.redis("GET", lab.STOCK))
            print("sample", round(elapsed, 3), issued, rows, stock, "gap", stock-(10000-rows), "reviews", reviews)
        if rows == N:
            print("observed first-to-last seconds", round(elapsed-first, 3))
            return
        time.sleep(0.25)
    raise TimeoutError("DB did not converge")


def exercise(key, compose):
    lab.sql("""INSERT INTO coupon_template
        (id,template_no,name,total_quantity,issued_quantity,valid_start,valid_end)
        VALUES(1,'T202601','day2',10000,0,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 7 DAY);""")
    assert lab.redis("MSETNX", lab.STOCK, "10000", "coupon:stock:epoch:1", "day2") == "1"
    assert lab.redis("HSET", "coupon:pending:1", "epoch", "day2", "rev", "0") == "2"
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=8) as pool:
        expected = dict(pool.map(claim, range(1001, 1001+N)))
    print("accepted", len(expected), "seconds", round(time.monotonic()-start, 3))
    assert len(set(expected.values())) == N
    lab.wait_for(lambda: lab.queue().get("messages_ready") == N)
    q = lab.queue()
    print("paused", q["consumers"], q["messages_ready"], q["messages_unacknowledged"], counts())
    assert q["consumers"] == q["messages_unacknowledged"] == 0
    assert counts() == (0, 0, 0) and lab.redis("GET", lab.STOCK) == "9000"
    assert lab.redis("HLEN", "coupon:pending:1") == str(N + 2)
    assert diagnose(key) == "INCONCLUSIVE"
    assert lab.sql("SELECT COUNT(*) FROM repair_proposal;") == "0"
    assert lab.redis("GET", lab.STOCK) == "9000" and counts() == (0, 0, 0)
    worker = lab.PREFIX + "consumer"
    compose("run", "-d", "--no-deps", "--name", worker, "-e",
            "SPRING_RABBITMQ_LISTENER_SIMPLE_AUTO_STARTUP=true", "campus-coupon")
    try:
        recovery()
        def drained():
            nonlocal q
            q = lab.queue()
            return (q.get("message_stats", {}).get("ack", 0) >= N
                    and q.get("messages") == q.get("messages_ready") == q.get("messages_unacknowledged") == 0)

        lab.wait_for(drained)
        print("queue", {k: q["message_stats"].get(k) for k in ("publish", "deliver", "ack")}, q["messages"])
        assert q["messages"] == 0 and all(q["message_stats"][k] == N for k in ("publish", "deliver", "ack"))
        actual = lab.sql("SELECT user_id,coupon_no FROM user_coupon WHERE template_id=1;")
        assert counts() == (N, N, 0)
        assert {int(uid): code for uid, code in (line.split() for line in actual.splitlines())} == expected
        assert lab.redis("GET", lab.STOCK) == "9000"
        assert lab.redis("SCARD", lab.USERS) == str(N)
        assert lab.redis("HLEN", "coupon:pending:1") == "2"
        assert diagnose(key) == "HEALTHY"
        print("PASS 1000 matching user/coupon pairs, stock 9000")
    finally:
        subprocess.run(["docker", "stop", worker], check=True)


if __name__ == "__main__":
    day1.main(exercise)
