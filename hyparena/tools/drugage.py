"""DrugAge (HAGR, CC BY 3.0; de Magalhães et al. 2024): all rows of the current release, with the last good download kept."""
from __future__ import annotations

import csv
import functools
import io
import zipfile
from pathlib import Path

import httpx

DRUGAGE_URL = "https://genomics.senescence.info/drugs/dataset.zip"
DRUGAGE_CACHE = Path("data/cache/drugage.zip")      # the last good download (the site sometimes answers with a bot-check page)


@functools.lru_cache(maxsize=1)
def _cached_rows() -> tuple[dict, ...]:
    raw = DRUGAGE_CACHE.read_bytes() if DRUGAGE_CACHE.exists() else b""
    if raw[:2] != b"PK":
        try:
            raw = httpx.get(DRUGAGE_URL, timeout=30, follow_redirects=True).content
        except httpx.HTTPError:
            raw = b""
        if raw[:2] == b"PK":
            DRUGAGE_CACHE.parent.mkdir(parents=True, exist_ok=True)
            DRUGAGE_CACHE.write_bytes(raw)
        elif DRUGAGE_CACHE.exists():
            raw = DRUGAGE_CACHE.read_bytes()
        else:
            raise RuntimeError("DrugAge: the download is not a zip archive and there is no cached copy (data/cache/drugage.zip)")
    z = zipfile.ZipFile(io.BytesIO(raw))
    return tuple(csv.DictReader(io.TextIOWrapper(z.open("drugage.csv"), encoding="utf-8", errors="replace")))


def rows(*, refresh: bool = False) -> list[dict]:
    """All rows of the current DrugAge release (cached in memory and on disk in `data/cache/drugage.zip`).
    Pass `refresh=True` to force a fresh download from HAGR."""
    if refresh:
        try:
            raw = httpx.get(DRUGAGE_URL, timeout=30, follow_redirects=True).content
            if raw[:2] == b"PK":
                DRUGAGE_CACHE.parent.mkdir(parents=True, exist_ok=True)
                DRUGAGE_CACHE.write_bytes(raw)
        except httpx.HTTPError:
            pass
        _cached_rows.cache_clear()
    return list(_cached_rows())
