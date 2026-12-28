"""Stock-sufficient closed-loop load test on the disposable Day 1 stack."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import math
from pathlib import Path
from statistics import mean
import subprocess
from threading import Barrier, Event, Thread
from time import perf_counter, sleep

import day1
import day3
import replay_claim as lab

STAGES = [(8, 1000), (16, 5000), (32, 10000), (64, 15000), (128, 20000)]
SERVICES = ("campus-coupon", "mysql", "rabbitmq", "redis", "invariant-ops")


def burst(workers, size, base, start):
    gate = Barrier(workers, action=lambda: start.append(perf_counter()), timeout=30)

    def send(offset):
        conn = HTTPConnection("127.0.0.1", 28480, timeout=30)
        rows = []
        try:
            gate.wait()
            for i in range(offset, size, workers):
                uid = base + i
                body = json.dumps({"templateNo": "T202601", "userId": uid})
                begin = perf_counter()
                try:
                    conn.request("POST", "/api/coupon/claim", body, {"Content-Type": "application/json"})
                    response = conn.getresponse()
                    payload = response.read()
                    end = perf_counter()
                    if response.status != 200:
                        raise ValueError("HTTP failure")
                    obj = json.loads(payload)
                    code = str(obj["code"])
                    coupon = obj["data"]["couponNo"] if code == "0" else None
                except Exception as exc:
                    end = perf_counter()
                    code, coupon = type(exc).__name__, None
                    conn.close()
                rows.append((uid, code, coupon, (end-begin)*1000, end))
        finally:
            conn.close()
        return rows

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [r for batch in pool.map(send, range(workers)) for r in batch]


def resources(stop, samples, start):
    while not stop.is_set():
        output = subprocess.check_output(["docker", "stats", "--no-stream", "--format",
                                          "{{.Name}} {{.CPUPerc}} {{.MemUsage}}",
                                          *[lab.PREFIX+s+"-1" for s in SERVICES]], text=True, timeout=25)
        data = {}
        for line in output.splitlines():
            name, cpu, mem, *_ = line.split()
            data[name[len(lab.PREFIX):-2]] = [float(cpu.rstrip("%")), mem]
        if start:
            samples.append([round(perf_counter()-start[0], 3), data])


def monitor(stop, samples, start, observe=None):
    while not stop.wait(0.45):
        if not start:
            continue
        issued = int(lab.sql("SELECT issued_quantity FROM coupon_template WHERE id=1;"))
        at = perf_counter()-start[0]
        pending = int(lab.redis("HLEN", "coupon:pending:1")) - 2
        q = lab.queue()
        if observe:
            observe(q)
        samples.append([round(at, 3), issued, round(perf_counter()-start[0], 3),
                        q["messages_ready"], q["messages_unacknowledged"], q["messages"],
                        q.get("message_stats", {}).get("ack", 0), pending])


def stage(workers, size, accepted, observe=None):
    start, samples, stats = [], [], []
    stop = Event()
    threads = [Thread(target=f, args=(stop, data, start, observe) if f is monitor else (stop, data, start), daemon=True)
               for f, data in ((monitor, samples), (resources, stats))]
    for th in threads:
        th.start()
    total = len(accepted)+size
    try:
        rows = burst(workers, size, 10001+len(accepted), start)
        elapsed = max(r[4] for r in rows)-start[0]
        codes = Counter(r[1] for r in rows)
        print("requests", workers, codes, round(elapsed, 3), flush=True)
        assert codes == {"0": size}, codes
        accepted.update({r[0]: r[2] for r in rows})
        assert len(accepted) == len(set(accepted.values())) == total
        while True:
            if samples:
                _, issued, _, ready, unacked, messages, ack, pending = samples[-1]
                if issued == total and ready == unacked == messages == 0 and ack == total and pending == 0:
                    break
            if not threads[0].is_alive() or perf_counter()-start[0] > 360:
                raise TimeoutError("Could not confirm queue drainage")
            sleep(0.2)
    finally:
        stop.set()
        for th in threads:
            th.join(30)
    q = lab.queue()
    counters = {k: q["message_stats"].get(k) for k in ("publish", "deliver", "ack", "redeliver")}
    print("management counters", counters, flush=True)
    assert q["messages"] == q["messages_ready"] == q["messages_unacknowledged"] == 0
    assert counters["deliver"] == counters["ack"] == total
    if counters["publish"] != total:
        print("WARNING: management publish count mismatch", counters["publish"], total, flush=True)
    day3.check_rows(1, accepted, 100000-total, total)
    lat = sorted(r[3] for r in rows)
    db = next(s[0] for s in samples if s[1] == total)
    drained = next(s[2] for s in samples if s[1] == total and s[3:6] == [0, 0, 0] and s[6] == total and s[7] == 0)
    metrics = dict(workers=workers, requests=size, seconds=elapsed, qps=size/elapsed, avg_ms=mean(lat),
                   p95_ms=lat[math.ceil(.95*size)-1], p99_ms=lat[math.ceil(.99*size)-1],
                   db_seconds=db, db_rate=size/db, peak_messages=max(s[5] for s in samples),
                   peak_pending=max(s[7] for s in samples), peak_ready=max(s[3] for s in samples), drain_tail=max(0, drained-elapsed),
                   stock=100000-total)
    print("stage", {k: round(v, 2) for k, v in metrics.items()}, flush=True)
    return dict(timer="perf_counter", counters=counters, metrics=metrics, codes=codes, samples=samples, resources=stats,
                latency_ms=[round(v, 3) for v in lat])


def exercise(key, compose):
    day3.seed(1, 100000)
    accepted = {}
    out = Path(__file__).resolve().parents[1] / "reports" / ("W03-05-" + lab.PROJECT + ".jsonl")
    print(out, flush=True)
    with out.open("x", encoding="utf8") as log:
        for workers, size in STAGES:
            record = stage(workers, size, accepted)
            log.write(json.dumps(record, separators=(",", ":")) + "\n")
            log.flush()
            assert record["metrics"]["p99_ms"] < 5000, "latency safety stop"
            assert record["resources"], "resource sampling failed"
            peak_cpu = max(sum(x[0] for x in group.values()) for _, group in record["resources"])
            print("peak sampled CPU %", round(peak_cpu, 2), flush=True)
            units = {"KiB": 1/1024, "MiB": 1, "GiB": 1024}
            peak_mib = max(sum(float(m[:-3])*units[m[-3:]] for _, m in group.values())
                           for _, group in record["resources"])
            if peak_mib > 11000:
                raise RuntimeError("memory safety stop")
            if peak_cpu > 1500:
                raise RuntimeError("CPU safety stop")
    assert day3.diagnose(1, key)["finalStatus"] == "HEALTHY"
    print("PASS", len(accepted), "matched, remaining", 100000-len(accepted))


if __name__ == "__main__":
    day1.main(exercise, pause_consumer=False)
