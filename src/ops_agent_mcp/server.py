"""MCP server exposing read-only ops tools and approval-gated changes."""
from __future__ import annotations

import argparse
import getpass
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from .changes import ChangeError, ChangeStore
from .config import Settings
from .kube import Kube, KubeError
from .prom import Prometheus, PrometheusError

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
PROPOSE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False)
APPLY = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)

INSTRUCTIONS = """\
You are helping an on-call engineer. Investigate with the read-only tools first:
alerts, then metrics, then pod status, events and logs. State the cause with the
evidence (query, pod, log line). To change anything, call propose_change with a
clear reason, tell the human the change id and the exact approve command, and wait.
Only call apply_change after the human says it is approved. Never guess at fixes."""

ACTIONS = {"rollout_restart": ("namespace", "deployment"), "scale": ("namespace", "deployment", "replicas")}


def build_server(settings: Settings, kube: Kube | None = None, prom: Prometheus | None = None,
                 store: ChangeStore | None = None) -> MCPServer:
    kube = kube or Kube(settings)
    prom = prom or Prometheus(settings.prometheus_url)
    store = store or ChangeStore(settings.state_dir, settings.approval_ttl_seconds)
    mcp = MCPServer("ops-agent-mcp", instructions=INSTRUCTIONS)

    def guarded(tool: str, fn, **kwargs: Any) -> Any:
        store.audit("tool", tool=tool, args=kwargs)
        try:
            return fn(**kwargs)
        except (KubeError, PrometheusError, ChangeError) as e:
            return {"error": str(e)}

    @mcp.tool(annotations=READ)
    def prometheus_query(promql: str, limit: int = 50) -> Any:
        """Run an instant PromQL query. Returns at most `limit` series."""
        return guarded("prometheus_query", prom.query, promql=promql, limit=limit)

    @mcp.tool(annotations=READ)
    def firing_alerts() -> Any:
        """List firing and pending Prometheus alerts, newest first."""
        return guarded("firing_alerts", lambda: {"alerts": prom.alerts()})

    @mcp.tool(annotations=READ)
    def kube_get(kind: str, namespace: str | None = None, name: str | None = None,
                 selector: str | None = None) -> Any:
        """Get Kubernetes objects as JSON. Secrets cannot be read."""
        return guarded("kube_get", kube.get, kind=kind, namespace=namespace, name=name, selector=selector)

    @mcp.tool(annotations=READ)
    def pod_summary(namespace: str) -> Any:
        """One line per pod: phase, ready containers, restarts, waiting reason, node."""
        return guarded("pod_summary", lambda namespace: {"pods": kube.summary(namespace)}, namespace=namespace)

    @mcp.tool(annotations=READ)
    def pod_logs(namespace: str, pod: str, container: str | None = None, tail: int = 200,
                 previous: bool = False) -> Any:
        """Tail a pod's logs. previous=true reads the last crashed container."""
        return guarded("pod_logs", lambda **kw: {"logs": kube.logs(**kw)}, namespace=namespace, pod=pod,
                       container=container, tail=tail, previous=previous)

    @mcp.tool(annotations=READ)
    def recent_events(namespace: str, limit: int = 50) -> Any:
        """Kubernetes events in a namespace, newest first."""
        return guarded("recent_events", lambda namespace, limit: {"events": kube.events(namespace, limit)},
                       namespace=namespace, limit=limit)

    @mcp.tool(annotations=PROPOSE)
    def propose_change(action: str, namespace: str, deployment: str, reason: str,
                       replicas: int | None = None) -> Any:
        """Propose rollout_restart or scale. Nothing runs until a human approves it from the CLI."""
        def _propose() -> Any:
            if action not in ACTIONS:
                raise ChangeError(f"action must be one of {sorted(ACTIONS)}")
            kube.check_write_ns(namespace)
            params: dict[str, Any] = {"namespace": namespace, "deployment": deployment}
            if action == "scale":
                if replicas is None or not 0 <= replicas <= settings.max_replicas:
                    raise ChangeError(f"scale needs replicas between 0 and {settings.max_replicas}")
                params["replicas"] = replicas
            c = store.propose(action, params, reason)
            return {"id": c.id, "status": c.status, "summary": c.summary(),
                    "expires_in_seconds": settings.approval_ttl_seconds,
                    "ask_human_to_run": f"ops-agent-mcp approve {c.id}"}
        return guarded("propose_change", _propose)

    @mcp.tool(annotations=READ)
    def change_status(change_id: str) -> Any:
        """Status of a proposed change."""
        return guarded("change_status", lambda: store.get(change_id).__dict__)

    @mcp.tool(annotations=APPLY)
    def apply_change(change_id: str) -> Any:
        """Apply a change a human has approved. Each approval runs once."""
        def _apply() -> Any:
            c = store.claim_for_apply(change_id)
            try:
                out = kube.rollout_restart(**c.params) if c.action == "rollout_restart" else kube.scale(**c.params)
            except KubeError as e:
                store.record_result(change_id, False, str(e))
                raise
            store.record_result(change_id, True, out)
            return {"id": change_id, "status": "applied", "output": out.strip()}
        return guarded("apply_change", _apply)

    return mcp


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ops-agent-mcp", description="Ops MCP server with human-approved changes")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the MCP server on stdio")
    sub.add_parser("pending", help="list changes waiting for approval")
    for verb in ("approve", "reject"):
        p = sub.add_parser(verb, help=f"{verb} a proposed change")
        p.add_argument("change_id")
    sub.add_parser("audit", help="print the audit log")
    args = ap.parse_args(argv)

    settings = Settings.from_env()
    if args.cmd == "serve":
        build_server(settings).run()
        return 0

    store = ChangeStore(settings.state_dir, settings.approval_ttl_seconds)
    try:
        if args.cmd == "pending":
            for c in store.list("pending"):
                print(c.summary())
        elif args.cmd in ("approve", "reject"):
            c = store.get(args.change_id)
            print(c.summary())
            c = store.decide(args.change_id, args.cmd == "approve", by=getpass.getuser())
            print(f"{c.status} by {c.decided_by}")
        elif args.cmd == "audit":
            log = settings.state_dir / "audit.jsonl"
            print(log.read_text() if log.exists() else "", end="")
    except ChangeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
