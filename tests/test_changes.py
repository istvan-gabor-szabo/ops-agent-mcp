import json

import pytest

from ops_agent_mcp.changes import ChangeError


def test_lifecycle_and_audit(store, settings):
    c = store.propose("scale", {"namespace": "shop", "deployment": "api", "replicas": 3}, "p99 over SLO")
    assert c.status == "pending"
    with pytest.raises(ChangeError, match="must approve"):
        store.claim_for_apply(c.id)
    store.decide(c.id, True, by="istvan")
    store.claim_for_apply(c.id)
    store.record_result(c.id, True, "scaled")
    assert store.get(c.id).status == "applied"
    events = [json.loads(line)["event"] for line in (settings.state_dir / "audit.jsonl").read_text().splitlines()]
    assert events == ["proposed", "approved", "applied"]


def test_an_approval_runs_once(store):
    c = store.propose("rollout_restart", {"namespace": "shop", "deployment": "api"}, "stuck workers")
    store.decide(c.id, True, by="istvan")
    store.claim_for_apply(c.id)
    with pytest.raises(ChangeError, match="applied and cannot be applied"):
        store.claim_for_apply(c.id)


def test_rejected_changes_cannot_run(store):
    c = store.propose("rollout_restart", {"namespace": "shop", "deployment": "api"}, "try it")
    store.decide(c.id, False, by="istvan")
    with pytest.raises(ChangeError, match="rejected"):
        store.claim_for_apply(c.id)


def test_approvals_expire(store, clock):
    c = store.propose("rollout_restart", {"namespace": "shop", "deployment": "api"}, "stuck workers")
    store.decide(c.id, True, by="istvan")
    clock.now += 61
    with pytest.raises(ChangeError, match="expired"):
        store.claim_for_apply(c.id)


def test_cannot_decide_twice(store):
    c = store.propose("rollout_restart", {"namespace": "shop", "deployment": "api"}, "x")
    store.decide(c.id, True, by="a")
    with pytest.raises(ChangeError, match="not pending"):
        store.decide(c.id, False, by="b")


def test_reason_is_required(store):
    with pytest.raises(ChangeError, match="reason"):
        store.propose("scale", {}, "  ")
