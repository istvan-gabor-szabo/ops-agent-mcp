import pytest

from ops_agent_mcp.kube import KubeError


def test_secrets_are_never_read(kube, kubectl):
    for kind in ("secret", "secrets", "Secrets"):
        with pytest.raises(KubeError, match="Secrets"):
            kube.get(kind, namespace="shop")
    assert kubectl.calls == []


def test_unknown_kinds_are_refused(kube):
    with pytest.raises(KubeError, match="not readable"):
        kube.get("clusterrolebindings")


def test_read_allowlist(kube):
    with pytest.raises(KubeError, match="read allowlist"):
        kube.summary("payments")


def test_managed_fields_are_stripped(kube):
    out = kube.get("pods", namespace="shop")
    assert "managedFields" not in out["items"][0]["metadata"]


def test_pod_summary_shows_crashloop(kube):
    rows = {r["pod"]: r for r in kube.summary("shop")}
    assert rows["api-2"] == {"pod": "api-2", "phase": "Running", "ready": "0/1", "restarts": 7,
                             "waiting": ["CrashLoopBackOff"], "node": "n2"}


def test_events_newest_first(kube):
    assert [e["reason"] for e in kube.events("shop")] == ["BackOff", "Pulled"]


def test_logs_tail_is_capped(kube, kubectl):
    kube.logs("shop", "api-2", tail=100_000)
    assert "--tail=2000" in kubectl.calls[-1]


def test_writes_need_the_write_allowlist(kube):
    with pytest.raises(KubeError, match="write allowlist"):
        kube.rollout_restart("kube-system", "coredns")


def test_scale_bounds(kube):
    with pytest.raises(KubeError, match="between 0 and 5"):
        kube.scale("shop", "api", 50)
    assert kube.scale("shop", "api", 3).startswith("scale ok")


def test_kubeconfig_and_context_are_passed(settings, kubectl):
    from dataclasses import replace

    from ops_agent_mcp.kube import Kube
    k = Kube(replace(settings, kubeconfig="/etc/kc", kube_context="lab"), runner=kubectl)
    k.logs("shop", "api-1")
    assert kubectl.calls[-1][:5] == ["kubectl", "--kubeconfig", "/etc/kc", "--context", "lab"]
