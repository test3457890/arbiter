"""Decide yes or no on a requested action.

Order (first match wins):
  unknown action, hard block, role not allowed, no authorizer, outside window,
  offensive without lab mode, target out of scope, path outside read_roots.
  Otherwise allowed.

The engine never resolves DNS and never reads message prose. It only compares
structured fields against what a human wrote in scope.yaml and actions.yaml.
"""

from __future__ import annotations

import ipaddress
import os
import posixpath
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    needs_approval: bool = False
    needs_second_confirm: bool = False


def _deny(reason: str) -> Decision:
    return Decision(False, reason)


def _to_utc(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def normalize_path(p: str) -> str:
    """Lowercase, forward slashes, resolve '..'. Case-insensitive on purpose (Windows)."""
    s = p.replace("\\", "/").strip().lower()
    s = posixpath.normpath(s) if s else s
    return s.rstrip("/") or "/"


def normalize_allowed_path(p: str) -> str:
    """Like normalize_path for allow lists, but keeps case where the OS is case-sensitive.

    Case folding is safe for block lists (it blocks more). For allow lists it would
    allow more on Linux, so case is kept there. For the same reason a backslash is
    a separator only on Windows; on POSIX it is part of a file name.
    """
    s = p.strip()
    if os.name == "nt":
        s = s.replace("\\", "/").lower()
    s = posixpath.normpath(s) if s else s
    return s.rstrip("/") or "/"


class PolicyEngine:
    def __init__(self, scope: dict[str, Any] | None, actions: dict[str, Any] | None):
        scope = scope or {}
        actions = actions or {}
        self.authorized_by = str(scope.get("authorized_by") or "").strip()
        window = scope.get("window") or {}
        self.start = _to_utc(window.get("start"))
        self.end = _to_utc(window.get("end"))
        self.lab_mode = bool(scope.get("lab_mode", False))
        self.roles: dict[str, set[str]] = {
            str(r): set(a or []) for r, a in (scope.get("roles") or {}).items()
        }
        self.networks: list[ipaddress._BaseNetwork] = []
        self.hosts: set[str] = set()
        for t in scope.get("targets") or []:
            if "cidr" in t:
                self.networks.append(ipaddress.ip_network(str(t["cidr"]), strict=False))
            elif "host" in t:
                self.hosts.add(str(t["host"]).strip().lower())
        self.read_roots = [
            normalize_allowed_path(str(p)) for p in scope.get("read_roots") or [] if str(p).strip()
        ]
        self.actions: dict[str, dict[str, Any]] = dict(actions.get("actions") or {})
        blocks = actions.get("hard_blocks") or {}
        self.blocked_services = {str(s).lower() for s in blocks.get("services") or []}
        self.blocked_paths = [normalize_path(str(p)) for p in blocks.get("paths") or []]

    @classmethod
    def from_files(cls, scope_path: str | Path, actions_path: str | Path) -> PolicyEngine:
        with open(scope_path, encoding="utf-8") as f:
            scope = yaml.safe_load(f)
        with open(actions_path, encoding="utf-8") as f:
            actions = yaml.safe_load(f)
        return cls(scope, actions)

    def target_in_scope(self, target: str) -> bool:
        t = target.strip().lower()
        if not t:
            return False
        try:
            if "/" in t:
                net = ipaddress.ip_network(t, strict=False)
                return any(
                    net.version == n.version and net.subnet_of(n) for n in self.networks
                )
            ip = ipaddress.ip_address(t)
            return any(ip in n for n in self.networks)
        except ValueError:
            return t in self.hosts

    def path_blocked(self, path: str) -> bool:
        p = normalize_path(path)
        return any(p == b or p.startswith(b + "/") for b in self.blocked_paths)

    def path_readable(self, path: str) -> bool:
        p = normalize_allowed_path(path)
        return any(p == r or p.startswith(r.rstrip("/") + "/") for r in self.read_roots)

    def check(
        self,
        role: str,
        action: str,
        target: str | None = None,
        paths: Iterable[str] = (),
        services: Iterable[str] = (),
        now: datetime | None = None,
    ) -> Decision:
        spec = self.actions.get(action)
        if spec is None:
            return _deny(f"action '{action}' is not in the allowlist")
        paths = [str(p) for p in paths]  # used twice below, so never a one-shot iterator
        services = [str(s) for s in services]

        for s in services:
            if str(s).lower() in self.blocked_services:
                return _deny(f"service '{s}' is hard-blocked")
        for p in paths:
            if self.path_blocked(str(p)):
                return _deny(f"path '{p}' is hard-blocked")

        if action not in self.roles.get(role, set()):
            return _deny(f"role '{role}' may not use '{action}'")
        if not self.authorized_by:
            return _deny("scope has no authorized_by")

        if self.start is None or self.end is None:
            return _deny("scope has no time window")
        now = (now or datetime.now(UTC)).astimezone(UTC)
        if not (self.start <= now <= self.end):
            return _deny("outside the authorized time window")

        if spec.get("category") == "offensive" and not self.lab_mode:
            return _deny("offensive actions need lab_mode: true")

        if spec.get("needs_target"):
            if not target:
                return _deny("action needs a target")
            if not self.target_in_scope(target):
                return _deny(f"target '{target}' is out of scope")

        if spec.get("needs_path"):
            if not paths:
                return _deny("action needs a path")
            for p in paths:
                if not self.path_readable(p):
                    return _deny(f"path '{p}' is outside read_roots")

        risk = spec.get("risk", "high")
        return Decision(
            allowed=True,
            reason="in scope",
            needs_approval=risk in ("low", "high"),
            needs_second_confirm=risk == "high",
        )
