"""Read-only Prometheus access."""
from __future__ import annotations

from typing import Any

import httpx


class PrometheusError(RuntimeError):
    pass


class Prometheus:
    def __init__(self, base_url: str, client: httpx.Client | None = None, timeout: float = 15.0):
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        r = self._client.get(path, params=params)
        try:
            body = r.json()
        except ValueError as e:
            raise PrometheusError(f"{path}: HTTP {r.status_code}, not JSON") from e
        if body.get("status") != "success":
            raise PrometheusError(f"{path}: {body.get('errorType', 'error')}: {body.get('error', r.text[:200])}")
        return body["data"]

    def query(self, promql: str, limit: int = 50) -> dict[str, Any]:
        """Instant query. Returns at most `limit` series so a broad query cannot flood the model."""
        data = self._get("/api/v1/query", {"query": promql})
        result = data.get("result", [])
        if data.get("resultType") in ("vector", "matrix"):
            return {
                "resultType": data["resultType"],
                "series": len(result),
                "truncated": len(result) > limit,
                "result": [{"metric": s.get("metric", {}), "value": s.get("value") or s.get("values", [])[-1:]}
                           for s in result[:limit]],
            }
        return {"resultType": data.get("resultType"), "result": result}

    def alerts(self) -> list[dict[str, Any]]:
        """Firing and pending alerts, newest first."""
        alerts = self._get("/api/v1/alerts").get("alerts", [])
        slim = [{"name": a["labels"].get("alertname"), "state": a.get("state"),
                 "severity": a["labels"].get("severity"), "labels": a["labels"],
                 "summary": a.get("annotations", {}).get("summary"), "activeAt": a.get("activeAt")}
                for a in alerts]
        return sorted(slim, key=lambda a: a.get("activeAt") or "", reverse=True)
