import json
from collections.abc import Sequence

import pytest

from ops_agent_mcp.changes import ChangeStore
from ops_agent_mcp.config import Settings
from ops_agent_mcp.kube import Kube


class FakeKubectl:
    """Records argv and answers like kubectl would."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> str:
        argv = list(argv)
        self.calls.append(argv)
        verb = argv[argv.index("kubectl") + 1 + (2 if "--kubeconfig" in argv else 0)]
        if verb == "get" and "pods" in argv:
            return json.dumps({"items": [
                {"metadata": {"name": "api-1", "managedFields": [{"x": 1}]},
                 "spec": {"nodeName": "n1"},
                 "status": {"phase": "Running",
                            "containerStatuses": [{"ready": True, "restartCount": 0, "state": {}}]}},
                {"metadata": {"name": "api-2"}, "spec": {"nodeName": "n2"},
                 "status": {"phase": "Running", "containerStatuses": [
                     {"ready": False, "restartCount": 7, "state": {"waiting": {"reason": "CrashLoopBackOff"}}}]}},
            ]})
        if verb == "get" and "events" in argv:
            return json.dumps({"items": [
                {"type": "Warning", "reason": "BackOff", "message": "Back-off restarting", "count": 7,
                 "lastTimestamp": "2026-12-04T10:00:00Z", "involvedObject": {"kind": "Pod", "name": "api-2"}},
                {"type": "Normal", "reason": "Pulled", "message": "pulled", "count": 1,
                 "lastTimestamp": "2026-12-04T09:00:00Z", "involvedObject": {"kind": "Pod", "name": "api-1"}},
            ]})
        if verb == "get":
            return json.dumps({"metadata": {"name": "x", "managedFields": []}, "kind": "Deployment"})
        if verb == "logs":
            return "line\n" * 10
        return f"{verb} ok\n"


@pytest.fixture
def settings(tmp_path):
    return Settings(read_namespaces=("shop", "kube-system"), write_namespaces=("shop",), max_replicas=5,
                    approval_ttl_seconds=60, state_dir=tmp_path / "state", max_output_chars=5000)


@pytest.fixture
def kubectl():
    return FakeKubectl()


@pytest.fixture
def kube(settings, kubectl):
    return Kube(settings, runner=kubectl)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(settings, clock):
    return ChangeStore(settings.state_dir, settings.approval_ttl_seconds, clock=clock)
