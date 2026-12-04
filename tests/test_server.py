import asyncio
import json

import httpx

from ops_agent_mcp.prom import Prometheus
from ops_agent_mcp.server import build_server, main


def _server(settings, kube, store):
    prom = Prometheus("http://prom", httpx.Client(base_url="http://prom", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": []}}))))
    return build_server(settings, kube=kube, prom=prom, store=store)


def _call(server, name, **args):
    res = asyncio.run(server.call_tool(name, args))
    blocks = res.content if hasattr(res, "content") else res
    return json.loads(blocks[0].text)


def test_no_tool_can_approve(settings, kube, store):
    names = {t.name for t in asyncio.run(_server(settings, kube, store).list_tools())}
    assert "apply_change" in names and "propose_change" in names
    assert not any("approve" in n or "reject" in n for n in names)


def test_read_tools_are_marked_read_only(settings, kube, store):
    tools = {t.name: t for t in asyncio.run(_server(settings, kube, store).list_tools())}
    assert tools["pod_summary"].annotations.read_only_hint is True
    assert tools["apply_change"].annotations.destructive_hint is True


def test_propose_then_human_approve_then_apply(settings, kube, kubectl, store, monkeypatch, capsys):
    server = _server(settings, kube, store)
    proposed = _call(server, "propose_change", action="rollout_restart", namespace="shop", deployment="api",
                     reason="workers stuck after config reload")
    assert proposed["ask_human_to_run"] == f"ops-agent-mcp approve {proposed['id']}"

    early = _call(server, "apply_change", change_id=proposed["id"])
    assert "must approve" in early["error"]
    assert not any("rollout" in c for c in kubectl.calls)

    monkeypatch.setenv("OPS_AGENT_STATE_DIR", str(settings.state_dir))
    monkeypatch.setenv("OPS_AGENT_APPROVAL_TTL", "100000000000")
    assert main(["approve", proposed["id"]]) == 0
    assert "approved by" in capsys.readouterr().out

    applied = _call(server, "apply_change", change_id=proposed["id"])
    assert applied["status"] == "applied"
    assert kubectl.calls[-1][-4:] == ["restart", "deployment/api", "-n", "shop"]


def test_propose_outside_write_allowlist_is_refused(settings, kube, store):
    out = _call(_server(settings, kube, store), "propose_change", action="scale", namespace="kube-system",
                deployment="coredns", replicas=1, reason="x")
    assert "write allowlist" in out["error"]


def test_errors_are_returned_not_raised(settings, kube, store):
    out = _call(_server(settings, kube, store), "kube_get", kind="secrets", namespace="shop")
    assert out == {"error": "reading Secrets is not allowed"}
