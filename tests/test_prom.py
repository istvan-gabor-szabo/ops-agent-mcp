import httpx
import pytest

from ops_agent_mcp.prom import Prometheus, PrometheusError


def client(handler):
    return httpx.Client(base_url="http://prom", transport=httpx.MockTransport(handler))


def test_query_is_capped():
    def handler(req):
        assert req.url.params["query"] == "up"
        result = [{"metric": {"job": f"j{i}"}, "value": [1, "1"]} for i in range(80)]
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})

    out = Prometheus("http://prom", client(handler)).query("up", limit=10)
    assert out["series"] == 80 and out["truncated"] and len(out["result"]) == 10


def test_bad_query_raises():
    def handler(req):
        return httpx.Response(400, json={"status": "error", "errorType": "bad_data", "error": "parse error"})

    with pytest.raises(PrometheusError, match="bad_data: parse error"):
        Prometheus("http://prom", client(handler)).query("up{")


def test_alerts_newest_first():
    def handler(req):
        return httpx.Response(200, json={"status": "success", "data": {"alerts": [
            {"labels": {"alertname": "Old", "severity": "ticket"}, "state": "firing",
             "activeAt": "2026-12-04T01:00:00Z"},
            {"labels": {"alertname": "New", "severity": "page"}, "state": "firing", "activeAt": "2026-12-04T02:00:00Z",
             "annotations": {"summary": "burning budget"}},
        ]}})

    alerts = Prometheus("http://prom", client(handler)).alerts()
    assert [a["name"] for a in alerts] == ["New", "Old"]
    assert alerts[0]["summary"] == "burning budget"
