"""Synthetic proposals and stale execution checks, isolated Compose only."""
import json
import time
from http.client import HTTPConnection

import day1
import replay_claim as lab


def exercise(key, compose):
    lab.sql("""INSERT INTO coupon_template
        (id,template_no,name,total_quantity,issued_quantity,valid_start,valid_end)
        VALUES(1,'T202601','guard',100,0,NOW()-INTERVAL 1 DAY,NOW()+INTERVAL 7 DAY);""")
    epoch = "coupon:stock:epoch:1"
    pending = "coupon:pending:1"
    root = lab.ROOT
    stock_script = (root / "campus-coupon/src/main/resources/lua/claim_stock.lua").read_text()
    align = (root / "docs/runbooks/align_stock.lua").read_text()
    assert lab.redis("EVAL", stock_script, "2", lab.STOCK, epoch, "INIT", "95", "first") == "1"
    assert lab.redis("EVAL", stock_script, "2", lab.STOCK, epoch, "RESET", "100", "oops") == "0"

    def diagnose():
        return lab.request("/investigations", {"templateNo": "T202601", "userRequest": "check T202601"},
                           28481, {"X-Api-Key": key})

    res = diagnose()
    print("stable gap", res["status"], res.get("proposalStatus"))
    assert res["proposalStatus"] == "PENDING_REVIEW"
    binding = "STOCK_GUARD:1:first:0"
    assert binding in json.loads(lab.sql("SELECT precheck_checklist_json FROM repair_proposal;"))
    admin = lab.run("campus-coupon", "printenv", "APP_ADMIN_API_KEY")

    def approve(proposal, expected):
        conn = HTTPConnection("127.0.0.1", 28480, timeout=10)
        try:
            body = dict(idempotencyKey="apr-" + proposal["proposalId"], decision="APPROVE",
                        expectedProposalHash=proposal["proposalHash"], approver="isolated-test")
            conn.request("POST", "/api/admin/repairs/proposals/" + proposal["proposalId"] + "/decision",
                         json.dumps(body), {"Content-Type": "application/json", "X-Admin-Api-Key": admin})
            response = conn.getresponse()
            print("decision", response.status)
            assert response.status == expected
        finally:
            conn.close()

    def adjust(n):
        assert lab.redis("EVAL", stock_script, "2", lab.STOCK, epoch, "ADJUST", str(n), "first") == "1"

    def check(guard, deadline):
        return lab.redis("EVAL", align, "3", lab.STOCK, epoch, pending, guard, "95", "100", "fresh", deadline)

    adjust(1)
    adjust(-1)
    approve(res, 409)
    fresh = diagnose()
    approve(fresh, 200)
    deadline = str(int(time.time()) + 120)
    guard = "STOCK_GUARD:1:first:2"
    assert check(binding, deadline) == "0" and check(guard, "1") == "0"
    lab.redis("HSET", pending, "C001", "1")
    assert check(guard, deadline) == "0"
    lab.redis("HDEL", pending, "C001")
    adjust(5)
    assert check(guard, deadline) == "0" and lab.redis("GET", lab.STOCK) == "100"
    adjust(-5)
    assert check(guard, deadline) == "0"
    lab.redis("HDEL", pending, "rev")
    assert diagnose()["finalStatus"] == "INCONCLUSIVE"
    assert check(guard, deadline) == "0" and lab.redis("GET", lab.STOCK) == "95"
    rebuild = (root / "docs/runbooks/rebuild_pending.lua").read_text()
    assert lab.redis("EVAL", rebuild, "3", lab.STOCK, epoch, pending, "first", "95", "rebuilt") == "1"
    assert check(guard, deadline) == "0"
    # Only this synthetic, isolated fixture has no producers or pending requests.
    valid = diagnose()
    approve(valid, 200)
    row = lab.sql("SELECT precheck_checklist_json,observed_redis_remaining,recommended_target_value,"
                  "UNIX_TIMESTAMP(expires_at) FROM repair_proposal WHERE status='APPROVED_AWAITING_EXECUTION' "
                  "AND expires_at>UTC_TIMESTAMP() ORDER BY id DESC LIMIT 1;")
    checks, before, target, expires = row.split("\t")
    binding, = [v for v in json.loads(checks) if v.startswith("STOCK_GUARD:")]
    assert (before, target) == ("95", "100") and binding == "STOCK_GUARD:1:rebuilt:0"
    assert check(binding, expires.split(".")[0]) == "1"
    assert check(binding, deadline) == "0" and lab.redis("GET", lab.STOCK) == "100"
    assert diagnose()["finalStatus"] == "HEALTHY"
    print("PASS stale approval, expired/in-flight/changed execution, missing index, rebuild and guarded alignment")


if __name__ == "__main__":
    day1.main(exercise)
