"""Settings, read from environment variables so MCP clients can pass them."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _list(name: str, default: str = "") -> tuple[str, ...]:
    return tuple(x.strip() for x in os.environ.get(name, default).split(",") if x.strip())


@dataclass(frozen=True)
class Settings:
    prometheus_url: str = "http://127.0.0.1:9090"
    kubeconfig: str | None = None
    kube_context: str | None = None
    # Namespaces the agent may read. Empty means all.
    read_namespaces: tuple[str, ...] = ()
    # Namespaces the agent may propose changes in. Empty means none.
    write_namespaces: tuple[str, ...] = ()
    max_replicas: int = 10
    approval_ttl_seconds: int = 900
    max_output_chars: int = 20_000
    state_dir: Path = field(default_factory=lambda: Path.home() / ".local/state/ops-agent-mcp")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            prometheus_url=os.environ.get("OPS_AGENT_PROMETHEUS_URL", cls.prometheus_url),
            kubeconfig=os.environ.get("OPS_AGENT_KUBECONFIG") or os.environ.get("KUBECONFIG"),
            kube_context=os.environ.get("OPS_AGENT_KUBE_CONTEXT"),
            read_namespaces=_list("OPS_AGENT_READ_NAMESPACES"),
            write_namespaces=_list("OPS_AGENT_WRITE_NAMESPACES"),
            max_replicas=int(os.environ.get("OPS_AGENT_MAX_REPLICAS", "10")),
            approval_ttl_seconds=int(os.environ.get("OPS_AGENT_APPROVAL_TTL", "900")),
            state_dir=Path(os.environ.get("OPS_AGENT_STATE_DIR", str(Path.home() / ".local/state/ops-agent-mcp"))),
        )
