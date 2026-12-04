"""Proposed changes and their human approval.

The agent can propose a change and apply an approved one. Approval only
happens through the CLI (`ops-agent-mcp approve <id>`), which the MCP server
does not expose as a tool, so a model cannot approve its own change.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PENDING, APPROVED, REJECTED, APPLIED, FAILED, EXPIRED = (
    "pending", "approved", "rejected", "applied", "failed", "expired")


class ChangeError(RuntimeError):
    pass


@dataclass
class Change:
    id: str
    action: str
    params: dict[str, Any]
    reason: str
    status: str
    created_at: float
    decided_at: float | None = None
    decided_by: str | None = None
    result: str | None = None

    def summary(self) -> str:
        args = ", ".join(f"{k}={v}" for k, v in self.params.items())
        return f"{self.id}: {self.action}({args}) - {self.reason} [{self.status}]"


class ChangeStore:
    def __init__(self, state_dir: Path, ttl_seconds: int, clock=time.time):
        self.dir = state_dir
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.ttl = ttl_seconds
        self.clock = clock
        self._db = self.dir / "changes.json"
        self._audit = self.dir / "audit.jsonl"

    @contextmanager
    def _locked(self) -> Iterator[dict[str, dict[str, Any]]]:
        with open(self.dir / ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = json.loads(self._db.read_text()) if self._db.exists() else {}
            yield data
            tmp = self._db.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2))
            os.replace(tmp, self._db)

    def audit(self, event: str, **fields: Any) -> None:
        with open(self._audit, "a") as f:
            f.write(json.dumps({"ts": self.clock(), "event": event, **fields}) + "\n")

    def _expire(self, c: Change) -> Change:
        if c.status in (PENDING, APPROVED) and self.clock() - c.created_at > self.ttl:
            c.status = EXPIRED
        return c

    def propose(self, action: str, params: dict[str, Any], reason: str) -> Change:
        if not reason.strip():
            raise ChangeError("a reason is required")
        c = Change(id=secrets.token_hex(4), action=action, params=params, reason=reason.strip(),
                   status=PENDING, created_at=self.clock())
        with self._locked() as data:
            data[c.id] = asdict(c)
        self.audit("proposed", change=asdict(c))
        return c

    def get(self, change_id: str) -> Change:
        with self._locked() as data:
            if change_id not in data:
                raise ChangeError(f"unknown change {change_id!r}")
            c = self._expire(Change(**data[change_id]))
            data[change_id] = asdict(c)
            return c

    def list(self, status: str | None = None) -> list[Change]:
        with self._locked() as data:
            out = []
            for k, v in data.items():
                c = self._expire(Change(**v))
                data[k] = asdict(c)
                if status is None or c.status == status:
                    out.append(c)
        return sorted(out, key=lambda c: c.created_at, reverse=True)

    def decide(self, change_id: str, approve: bool, by: str) -> Change:
        with self._locked() as data:
            if change_id not in data:
                raise ChangeError(f"unknown change {change_id!r}")
            c = self._expire(Change(**data[change_id]))
            if c.status != PENDING:
                raise ChangeError(f"change {change_id} is {c.status}, not pending")
            c.status = APPROVED if approve else REJECTED
            c.decided_at, c.decided_by = self.clock(), by
            data[change_id] = asdict(c)
        self.audit(c.status, id=change_id, by=by)
        return c

    def claim_for_apply(self, change_id: str) -> Change:
        """Mark an approved change as being applied, so it can run only once."""
        with self._locked() as data:
            if change_id not in data:
                raise ChangeError(f"unknown change {change_id!r}")
            c = self._expire(Change(**data[change_id]))
            if c.status != APPROVED:
                data[change_id] = asdict(c)
                if c.status == PENDING:
                    raise ChangeError(f"change {change_id} is pending; a human must approve it first "
                                      f"with: ops-agent-mcp approve {change_id}")
                raise ChangeError(f"change {change_id} is {c.status} and cannot be applied; propose a new change")
            c.status = APPLIED
            data[change_id] = asdict(c)
        return c

    def record_result(self, change_id: str, ok: bool, result: str) -> None:
        with self._locked() as data:
            c = Change(**data[change_id])
            c.status = APPLIED if ok else FAILED
            c.result = result[:2000]
            data[change_id] = asdict(c)
        self.audit("applied" if ok else "failed", id=change_id, result=result[:2000])
