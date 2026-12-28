import json
from hashlib import sha256
from unittest.mock import Mock

import pytest

from app.claim_knowledge import Bundle, load_context
from app.evaluation.claim_build import build, digest, SOURCES, ROOT, MANUAL, read_release


def sample():
    files = {name: (ROOT / path).read_text(encoding="utf8") for name, path in SOURCES.items()}
    files[MANUAL] = (ROOT / MANUAL).read_text(encoding="utf8")
    facts = json.loads(files[MANUAL])
    old = Bundle(commit="a"*40, fingerprint=digest(files), facts=facts)
    return files, old


def test_reuse_and_log_only():
    files, old = sample()
    ask = Mock(return_value={"flow":[], "evidence":[]})
    assert build(old, files, files, "b"*40, ask)[0] == "reuse"
    ask.assert_not_called()
    files["CouponClaimConsumer.java"] += '\nlog.info("started")\n'
    old.fingerprint = digest(files)
    changed = dict(files, **{"CouponClaimConsumer.java":files["CouponClaimConsumer.java"].replace("started","started.")})
    status, result = build(old, files, changed, "b"*40, ask)
    assert status == "review" and result.facts == old.facts
    assert result.fingerprint == digest(changed)
    assert '+log.info("started.")' in ask.call_args.args[0]["diff"]


def test_missed_new_log_requires_review():
    files, old = sample()
    changed = dict(files, **{"CouponClaimConsumer.java":files["CouponClaimConsumer.java"]+'\nlog.info("applied")\n'})
    ask = Mock(return_value={"flow":[], "evidence":[]})
    assert build(old, files, changed, "b"*40, ask)[0] == "review"
    assert ask.call_count == 1


def test_git_manifest_and_no_unrelated_content(tmp_path):
    import subprocess
    from app.evaluation.claim_build import snapshot

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path)
    git("init", "-q")
    git("config", "core.longpaths", "true")
    for name, rel in SOURCES.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(name)
    (tmp_path / ".env").write_text("not for inference")
    git("add", "--", "campus-coupon")
    tree = git("write-tree").decode().strip()
    commit = git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit-tree", tree, "-m", "fixture").decode().strip()
    _, files = snapshot(commit, tmp_path)
    assert files == {n:n for n in SOURCES}
    with pytest.raises(ValueError):
        digest({**files, ".env":"excluded"})
    with pytest.raises(ValueError):
        read_release(commit, tmp_path)
    manual = tmp_path / MANUAL
    manual.parent.mkdir(parents=True, exist_ok=True)
    manual.write_bytes((ROOT / MANUAL).read_bytes())
    for rel in SOURCES.values():
        (tmp_path / rel).write_bytes((ROOT / rel).read_bytes())
    git("add", "--", "campus-coupon", MANUAL)
    tree = git("write-tree").decode().strip()
    ref = git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
              "commit-tree", tree, "-m", "manual").decode().strip()
    _, release = read_release(ref, tmp_path)
    model = Mock()
    status, bundle = build(None, {}, release, ref, model)
    assert status == "review"
    model.assert_not_called()
    artifact = tmp_path / "candidate.json"
    artifact.write_bytes(bundle.model_dump_json().encode())
    approved = sha256(artifact.read_bytes()).hexdigest()
    context = load_context(artifact, digest(release), approved)
    moves = {f["event"]: f["redis"] - f["actual"] for f in context if isinstance(f["redis"], int)}
    assert moves["reserve"] == -1 and moves["publish"] == 0
    assert moves["reserve"] + moves["consume_commit"] == 0
    assert moves["reserve"] + moves["sync_commit"] == 0
    assert moves["compensate"] == 1 and moves["duplicate"] == 0
    assert "anchor" not in json.dumps(context)


def test_missing_anchor_and_bad_baseline():
    files, old = sample()
    changed = dict(files, **{"coupon_deduct.lua":"no anchor"})
    with pytest.raises(ValueError, match="anchor"):
        build(None, {}, changed, "b"*40, Mock(return_value={"facts":old.model_dump()["facts"]}))
    with pytest.raises(ValueError, match="baseline"):
        build(old, changed, files, "b"*40, Mock())


@pytest.mark.asyncio
async def test_prompt_boundaries():
    from unittest.mock import AsyncMock
    from langchain_core.messages import AIMessage
    from app.agent.nodes.plan import make_plan_investigation_node
    from app.agent.nodes.inconclusive import make_inconclusive_node
    from test_terminal_summary import state, snapshot

    model = Mock()
    model.invoke.return_value = AIMessage(content='{"next_tools":[]}')
    model.ainvoke = AsyncMock(return_value=AIMessage(content='{"hypotheses":[]}'))
    data = state(snapshot(101))
    facts = [{"event":"reserve","redis":-1,"actual":0,"evidence":"none"}]
    for context in (facts, []):
        make_plan_investigation_node(model, claim_facts=context)(data)
        await make_inconclusive_node(model, claim_facts=context)(data)
        for call in (model.invoke, model.ainvoke):
            message = json.loads(call.call_args.args[0][-1].content)
            if context:
                flow = message["claim_flow"]
                assert flow["facts"] == [{"event": "reserve", "delta_redis_remaining": -1,
                                          "delta_db_remaining": 0, "available_log_type": "none"}]
                assert flow["direction_check"]["compatible_with_pending_reservations_alone"] is False
            else:
                assert "claim_flow" not in message


@pytest.mark.parametrize("kind", ["flow","evidence"])
def test_semantic_change(kind, capsys):
    files, old = sample()
    changed = dict(files, **{"CouponClaimConsumer.java":files["CouponClaimConsumer.java"]+"\n// changed"})
    ask = Mock(return_value={"flow":[], "evidence":[], kind:["consume_commit"]})
    assert build(old, files, changed, "b"*40, ask)[0] == "review"
    assert ask.call_count == 1
    assert "sources" not in ask.call_args.args[0]
    assert "consume_commit" in capsys.readouterr().out


def test_manual_only_change_and_advisory_failure():
    files, old = sample()
    changed = {**files, MANUAL:files[MANUAL]+"\n"}
    status, candidate = build(old, files, changed, "b"*40, Mock(side_effect=TimeoutError))
    assert status == "review" and candidate.fingerprint != old.fingerprint
    assert candidate.facts == old.facts
    with pytest.raises(ValueError, match="baseline"):
        build(old.model_copy(update={"facts": old.facts[:-1]}), files, changed, "b"*40, None)


def test_model_cannot_write_facts():
    files, old = sample()
    changed = {**files, "claim_stock.lua":files["claim_stock.lua"]+"\n-- changed"}
    ask = Mock(return_value={"facts": [], "approved": True})
    status, candidate = build(old, files, changed, "b"*40, ask)
    assert status == "review" and candidate.facts == old.facts


def test_missing_or_duplicate_event():
    files, old = sample()
    facts = old.model_dump()["facts"]
    for bad in [facts[:-1], facts+[facts[0]]]:
        with pytest.raises(ValueError, match="events"):
            build(None, {}, {**files, MANUAL:json.dumps(bad)}, "a"*40, None)


def test_runtime_double_binding(tmp_path):
    files, old = sample()
    path = tmp_path/"artifact.json"
    path.write_bytes(old.model_dump_json().encode())
    approved = sha256(path.read_bytes()).hexdigest()
    ctx = load_context(path, digest(files), approved)
    assert ctx[0]["redis"] == -1 and "DECR" not in json.dumps(ctx)
    assert not load_context(path, "0"*64, approved)
    path.write_bytes(path.read_bytes()+b" ")
    assert not load_context(path, digest(files), approved)
    assert not load_context(path, None, None)
