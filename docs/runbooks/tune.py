"""Run only in the isolated stack created by day1.main."""
from collections import Counter
import json
import re
import subprocess
import time

import day1
import day3
import day4
import replay_claim as lab

GROUPS = {"base": (2, 8, 10, 10), "A1": (4, 4, 10, 10), "A2": (8, 8, 10, 10),
          "A3": (8, 8, 30, 10), "A4": (16, 16, 30, 10), "A5": (16, 16, 30, 50)}


def counters():
    status = lab.sql("""SHOW GLOBAL STATUS WHERE Variable_name IN
        ('Innodb_row_lock_waits','Innodb_row_lock_time','Innodb_deadlocks');
        SELECT 'rw_count', COUNT_READ_WRITE FROM performance_schema.events_transactions_summary_global_by_event_name
        WHERE EVENT_NAME='transaction';
        SELECT 'rw_ps', SUM_TIMER_READ_WRITE FROM performance_schema.events_transactions_summary_global_by_event_name
        WHERE EVENT_NAME='transaction';""")
    return {k: int(v) for k, v in (row.split() for row in status.splitlines())}


def pool_stats(since):
    # Only retain numeric Hikari pool samples. Do not print application logs.
    log = subprocess.check_output(["docker", "logs", "--since", str(since), lab.JAVA],
                                  stderr=subprocess.STDOUT)
    return [list(map(int, row)) for row in re.findall(
        rb"total=(\d+).*?active=(\d+).*?idle=(\d+).*?waiting=(\d+)", log)]


def measure(name, config, accepted):
    low, high, pool, prefetch = config
    observed = []
    def sample(q):
        waits = lab.sql("""SELECT COALESCE(OBJECT_NAME,'unknown'),COUNT(*)
            FROM performance_schema.data_locks WHERE OBJECT_SCHEMA='campus_coupon'
            AND LOCK_STATUS='WAITING' GROUP BY OBJECT_NAME;""")
        observed.append([q["consumers"], sorted({c["prefetch_count"] for c in q.get("consumer_details", [])}),
                         {k: int(v) for k, v in (line.split() for line in waits.splitlines())}])

    start = time.time()
    before = counters()
    record = day4.stage(32, 5000, accepted, sample)
    after = counters()
    delta = {k: after[k]-v for k, v in before.items()}
    pools = pool_stats(int(start))
    print(name, "MySQL", delta, "observations", len(observed), "pool samples", len(pools),
          "consumers", sorted(set(x[0] for x in observed)), "prefetch", observed[-1][1], flush=True)
    return dict(group=name, config=config, mysql=delta, pool=pools, observations=observed, **record)


def exercise(key, compose):
    day3.seed(1, 100000)
    accepted = {}
    out = lab.ROOT / "docs" / "reports" / ("W03-06-" + lab.PROJECT + ".jsonl")
    with out.open("x", encoding="utf8") as log:
        for name, config in GROUPS.items():
            print("Starting", name, config, flush=True)
            low, high, pool, prefetch = config
            opts = {
                "SPRING_RABBITMQ_LISTENER_SIMPLE_CONCURRENCY": str(low),
                "SPRING_RABBITMQ_LISTENER_SIMPLE_MAXCONCURRENCY": str(high),
                "SPRING_RABBITMQ_LISTENER_SIMPLE_PREFETCH": str(prefetch),
                "SPRING_DATASOURCE_HIKARI_MAXIMUMPOOLSIZE": str(pool),
                "JAVA_TOOL_OPTIONS": "-Dcom.zaxxer.hikari.housekeeping.periodMs=1000 "
                                     "-Dlogging.level.com.zaxxer.hikari.pool=DEBUG",
            }
            compose("up", "-d", "--wait", "--wait-timeout", "120", "--no-deps", "campus-coupon", java_env=opts)
            warm = day4.burst(32, 1000, 10001+len(accepted), [])
            assert Counter(r[1] for r in warm) == {"0": 1000}
            accepted.update({r[0]: r[2] for r in warm})
            lab.wait_for(lambda: lab.queue().get("message_stats", {}).get("ack") == len(accepted), timeout=90)
            day3.check_rows(1, accepted, 100000-len(accepted), len(accepted))
            record = measure(name, config, accepted)
            log.write(json.dumps(record, separators=(",", ":")) + "\n")
            log.flush()
            assert record["metrics"]["p99_ms"] < 5000
            assert record["resources"]
            assert all(low <= c <= high and (not p or p == [prefetch]) for c, p, _ in record["observations"])
    assert day3.diagnose(1, key)["finalStatus"] == "HEALTHY"
    print("PASS", len(accepted), flush=True)


if __name__ == "__main__":
    day1.main(exercise, pause_consumer=False)
