"""Snapshots shared by the optional literature sources."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Lock

import httpx


@dataclass(frozen=True)
class SourceResponse:
    source: str
    url: str
    status: str
    retrieved_at: str = ""
    sha256: str = ""
    text: str = ""
    version: str = ""
    request_key: str = ""

    def json(self) -> dict:
        try:
            data = json.loads(self.text) if self.status == "ok" else {}
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def provenance(self) -> dict:
        return {k: v for k, v in vars(self).items() if k != "text"}


class SourceCache:
    """Reuse a public response across claims and preserve earlier daily snapshots."""

    def __init__(self, root: Path, client: httpx.Client | None):
        self.root, self.client = root, client
        self.today = datetime.now(timezone.utc).date()
        self._lock = Lock()
        self._requests: dict[str, Lock] = {}
        self._failed: dict[str, SourceResponse] = {}

    def get(self, source: str, url: str, *, params: dict | None = None,
            payload: dict | None = None, cutoff: date | None = None,
            allow_newer_snapshot: bool = False) -> SourceResponse:
        request = str(httpx.URL(url, params=params))
        key = hashlib.sha256(json.dumps([source, request, payload], sort_keys=True).encode()).hexdigest()
        with self._lock:
            lock = self._requests.setdefault(key, Lock())
        with lock:
            directory = self.root / source / key
            last_day = min(self.today, cutoff) if cutoff else self.today
            for previous in sorted(directory.glob("*.json"), reverse=True):
                if previous.stem > last_day.isoformat():
                    continue
                if self.client is not None and last_day == self.today and previous.stem != self.today.isoformat():
                    break
                cached = self._load(previous)
                if cached is not None and (self.client is None or cached.status in ("ok", "not_found")):
                    return cached
            if cutoff is not None and cutoff < self.today and allow_newer_snapshot:
                cached = self._load(directory / f"{self.today.isoformat()}.json")
                if cached is not None and (self.client is None or cached.status in ("ok", "not_found")):
                    return cached
            elif cutoff is not None and cutoff < self.today:
                return SourceResponse(source, request, "historical_snapshot_required", request_key=key)
            if self.client is None:
                return SourceResponse(source, request, "not_cached", request_key=key)
            if key in self._failed:
                return self._failed[key]
            retrieved_at = datetime.now(timezone.utc).isoformat()
            try:
                response = (self.client.post(request, json=payload) if payload is not None else self.client.get(request))
                status = "ok" if response.is_success else ("not_found" if response.status_code == 404
                                                             else f"http_{response.status_code}")
                body = response.text if status == "ok" else ""
                version = response.headers.get("x-uniprot-release") or response.headers.get("etag", "")
            except httpx.HTTPError as error:
                status, body, version = type(error).__name__, "", ""
            result = SourceResponse(source, request, status, retrieved_at, hashlib.sha256(body.encode()).hexdigest(),
                                    body, version, key)
            if status not in ("ok", "not_found"):
                self._failed[key] = result
            directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as file:
                json.dump(vars(result), file, ensure_ascii=False)
            os.replace(file.name, directory / f"{self.today.isoformat()}.json")
            return result

    @staticmethod
    def _load(path: Path) -> SourceResponse | None:
        try:
            cached = SourceResponse(**json.loads(path.read_text()))
        except (OSError, ValueError, TypeError):
            return None
        return cached if cached.sha256 == hashlib.sha256(cached.text.encode()).hexdigest() else None
