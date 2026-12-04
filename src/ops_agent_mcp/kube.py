"""Kubernetes access through kubectl, with an allowlist and no Secret contents."""
from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from .config import Settings

Runner = Callable[[Sequence[str]], str]

READABLE_KINDS = frozenset({
    "pods", "deployments", "statefulsets", "daemonsets", "replicasets", "jobs", "cronjobs",
    "services", "endpoints", "ingresses", "configmaps", "nodes", "namespaces", "events",
    "persistentvolumeclaims", "persistentvolumes", "storageclasses", "horizontalpodautoscalers",
    "poddisruptionbudgets", "applications",
})
CLUSTER_SCOPED = frozenset({"nodes", "namespaces", "persistentvolumes", "storageclasses"})


class KubeError(RuntimeError):
    pass


def default_runner(argv: Sequence[str]) -> str:
    p = subprocess.run(list(argv), capture_output=True, text=True, timeout=60, check=False)
    if p.returncode != 0:
        raise KubeError(p.stderr.strip() or f"kubectl exited {p.returncode}")
    return p.stdout


def _slim(obj: dict[str, Any]) -> dict[str, Any]:
    md = obj.get("metadata", {})
    md.pop("managedFields", None)
    md.get("annotations", {}).pop("kubectl.kubernetes.io/last-applied-configuration", None)
    return obj


class Kube:
    def __init__(self, settings: Settings, runner: Runner = default_runner):
        self.s = settings
        self._run = runner

    def _kubectl(self, *args: str) -> str:
        argv = ["kubectl"]
        if self.s.kubeconfig:
            argv += ["--kubeconfig", self.s.kubeconfig]
        if self.s.kube_context:
            argv += ["--context", self.s.kube_context]
        return self._run([*argv, *args])

    def _check_read_ns(self, namespace: str | None) -> None:
        if self.s.read_namespaces and namespace not in self.s.read_namespaces:
            raise KubeError(f"namespace {namespace!r} is not in the read allowlist {list(self.s.read_namespaces)}")

    def check_write_ns(self, namespace: str) -> None:
        if namespace not in self.s.write_namespaces:
            raise KubeError(f"namespace {namespace!r} is not in the write allowlist {list(self.s.write_namespaces)}")

    def _truncate(self, text: str) -> str:
        cap = self.s.max_output_chars
        return text if len(text) <= cap else text[:cap] + f"\n... truncated {len(text) - cap} characters"

    def get(self, kind: str, namespace: str | None = None, name: str | None = None,
            selector: str | None = None) -> Any:
        kind = kind.lower()
        if kind in ("secret", "secrets"):
            raise KubeError("reading Secrets is not allowed")
        if kind not in READABLE_KINDS:
            raise KubeError(f"kind {kind!r} is not readable; allowed: {sorted(READABLE_KINDS)}")
        args = ["get", kind]
        if name:
            args.append(name)
        if kind not in CLUSTER_SCOPED:
            self._check_read_ns(namespace)
            args += ["-n", namespace] if namespace else ["-A"]
        if selector:
            args += ["-l", selector]
        out = json.loads(self._kubectl(*args, "-o", "json"))
        if "items" in out:
            out["items"] = [_slim(i) for i in out["items"]]
        else:
            out = _slim(out)
        text = json.dumps(out)
        return out if len(text) <= self.s.max_output_chars else {"truncated": True, "json": self._truncate(text)}

    def summary(self, namespace: str) -> list[dict[str, Any]]:
        """One line per pod: phase, readiness, restarts, node. Cheaper than full pod JSON."""
        self._check_read_ns(namespace)
        pods = json.loads(self._kubectl("get", "pods", "-n", namespace, "-o", "json"))["items"]
        rows = []
        for p in pods:
            cs = p.get("status", {}).get("containerStatuses", [])
            rows.append({
                "pod": p["metadata"]["name"],
                "phase": p.get("status", {}).get("phase"),
                "ready": f"{sum(c.get('ready', False) for c in cs)}/{len(cs)}",
                "restarts": sum(c.get("restartCount", 0) for c in cs),
                "waiting": [c["state"]["waiting"].get("reason") for c in cs if "waiting" in c.get("state", {})],
                "node": p.get("spec", {}).get("nodeName"),
            })
        return rows

    def logs(self, namespace: str, pod: str, container: str | None = None, tail: int = 200,
             previous: bool = False) -> str:
        self._check_read_ns(namespace)
        args = ["logs", pod, "-n", namespace, f"--tail={min(tail, 2000)}"]
        if container:
            args += ["-c", container]
        if previous:
            args.append("--previous")
        return self._truncate(self._kubectl(*args))

    def events(self, namespace: str, limit: int = 50) -> list[dict[str, Any]]:
        self._check_read_ns(namespace)
        items = json.loads(self._kubectl("get", "events", "-n", namespace, "-o", "json"))["items"]
        items.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "", reverse=True)
        return [{"type": e.get("type"), "reason": e.get("reason"), "object":
                 f"{e['involvedObject'].get('kind')}/{e['involvedObject'].get('name')}",
                 "message": e.get("message"), "count": e.get("count"),
                 "last": e.get("lastTimestamp") or e.get("eventTime")} for e in items[:limit]]

    def rollout_restart(self, namespace: str, deployment: str) -> str:
        self.check_write_ns(namespace)
        return self._kubectl("rollout", "restart", f"deployment/{deployment}", "-n", namespace)

    def scale(self, namespace: str, deployment: str, replicas: int) -> str:
        self.check_write_ns(namespace)
        if not 0 <= replicas <= self.s.max_replicas:
            raise KubeError(f"replicas must be between 0 and {self.s.max_replicas}")
        return self._kubectl("scale", f"deployment/{deployment}", f"--replicas={replicas}", "-n", namespace)
