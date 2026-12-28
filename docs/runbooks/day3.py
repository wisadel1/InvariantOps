"""Three independent templates on a fresh private Docker Compose stack."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import time

import httpx

import day1
import replay_claim as lab


def template(tid):
    return f"T20260{tid}"


def seed(tid, total):
    lab.sql(f"""INSERT INTO coupon_template
        (id,template_no,name,total_quantity,issued_quantity,valid_start,valid_end)
        VALUES({tid},'{template(tid)}','day3',{total},0,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 7 DAY);""")
    change(tid, "INIT", total)


def change(tid, op, value):
    script = lab.ROOT / "campus-coupon/src/main/resources/lua/claim_stock.lua"
    assert lab.redis("EVAL", script.read_text(encoding="utf8"), "2", f"coupon:stock:{tid}",
                     f"coupon:stock:epoch:{tid}", op, str(value), f"day3-{tid}") == "1"


def diagnose(tid, key):
    name = template(tid)
    r = lab.request("/investigations", {"templateNo": name, "userRequest": "排查库存 " + name},
                    28481, {"X-Api-Key": key})
    print(name, r["status"], r.get("finalStatus"), r.get("proposalStatus"))
    return r


def burst(tid, users, workers, expected):
    gate = Barrier(workers, timeout=30)
    with httpx.Client(base_url="http://127.0.0.1:28480", timeout=30, trust_env=False,
                      limits=httpx.Limits(max_connections=workers, max_keepalive_connections=workers)) as client:
        def send(batch):
            gate.wait()
            results = []
            for uid in batch:
                resp = client.post("/api/coupon/claim", json={"templateNo": template(tid), "userId": uid})
                resp.raise_for_status()
                data = resp.json()
                results.append((uid, data["code"], data["data"]["couponNo"] if data["code"] == 0 else None))
            return results

        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows = [row for batch in pool.map(send, [users[i::workers] for i in range(workers)]) for row in batch]
        codes = Counter(code for _, code, _ in rows)
        print(template(tid), "workers", workers, "seconds", round(time.monotonic()-start, 3), dict(codes))
        assert codes == expected
        accepted = {uid: no for uid, code, no in rows if code == 0}
        assert len(accepted) == len(set(accepted.values())) == expected[0]
        return accepted


def reconcile(tid, accepted, remaining, cumulative):
    def drained():
        q = lab.queue()
        return (q.get("messages") == q.get("messages_ready") == q.get("messages_unacknowledged") == 0
                and all(q.get("message_stats", {}).get(k) == cumulative for k in ("publish", "deliver", "ack")))

    lab.wait_for(drained, timeout=90)
    check_rows(tid, accepted, remaining, cumulative)


def check_rows(tid, accepted, remaining, cumulative):
    actual = lab.sql(f"SELECT user_id,coupon_no FROM user_coupon WHERE template_id={tid};").splitlines()
    assert len(actual) == len(accepted)
    assert {int(uid): no for uid, no in (r.split() for r in actual)} == accepted
    assert lab.sql(f"SELECT issued_quantity FROM coupon_template WHERE id={tid};") == str(len(accepted))
    assert lab.sql("SELECT COUNT(*) FROM claim_review;") == "0"
    assert lab.redis("GET", f"coupon:stock:{tid}") == str(remaining)
    assert lab.redis("HLEN", f"coupon:pending:{tid}") == "2"
    assert set(map(int, lab.redis("SMEMBERS", f"coupon:claimed:users:{tid}").split())) == set(accepted)
    print("matched", len(actual), "stock", remaining, "cumulative ack", cumulative)


def exercise(key, compose):
    seed(1, 100)
    first = burst(1, [1001]*100, 100, {0: 1, 2003: 99})
    reconcile(1, first, 99, 1)
    assert diagnose(1, key)["finalStatus"] == "HEALTHY"

    seed(2, 1000)
    second = burst(2, range(10001, 20001), 32, {0: 1000, 2002: 9000})
    reconcile(2, second, 0, 1001)
    assert diagnose(2, key)["finalStatus"] == "HEALTHY"

    seed(3, 100)
    change(3, "ADJUST", 5)
    check = lab.request("/api/agent/invariants/verify/T202603?samples=3&intervalMs=100",
                        headers={"X-Agent-Api-Key": lab.run("campus-coupon", "printenv", "APP_AGENT_API_KEY"),
                                 "X-Trace-Id": lab.PROJECT})
    print(check["overallStatus"], check["rootCauseCodes"], [s["difference"] for s in check["samplesDetail"]])
    assert check["overallStatus"] == "FAIL" and "REDIS_OVER_ALLOCATED_RISK" in check["rootCauseCodes"]
    assert [s["difference"] for s in check["samplesDetail"]] == [5]*3
    result = diagnose(3, key)
    proposal = lab.sql("SELECT template_no,action_type,risk_level,status FROM repair_proposal;")
    print("proposal", proposal)
    assert result["status"] == "WAITING_FOR_HUMAN_REVIEW"
    assert proposal.split() == ["T202603", "NO_ACTION", "CRITICAL", "PENDING_REVIEW"]
    assert lab.redis("GET", "coupon:stock:3") == "105"
    assert lab.sql("SELECT COUNT(*) FROM user_coupon WHERE template_id=3;") == "0"
    print("PASS all three cases")


if __name__ == "__main__":
    day1.main(exercise, pause_consumer=False)
