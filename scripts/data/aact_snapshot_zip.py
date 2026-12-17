"""Read single tables of AACT flat-file snapshots by HTTP byte ranges, without downloading the whole archive.

    AACT_USER=... AACT_PASSWORD=... python -m scripts.data.aact_snapshot_zip \
        --pick pick.json --tables design_outcomes,design_groups --out DIR [--workers 3]
    python -m scripts.data.aact_snapshot_zip --snapshot ID --ncts ncts.txt --tables outcomes,result_groups --out DIR

AACT (aact.ctti-clinicaltrials.org, free account) serves each snapshot as a ZIP of pipe-delimited tables (0.7-2.5 GB).
The download link redirects to object storage that honours Range requests, so the ZIP's central directory (end of the
file) and then only the wanted members are read and inflated as a stream; rows are kept for the requested trials only.

--pick: {nct: [snapshot_date, snapshot_id]} (the snapshot chosen per trial) -> DIR/<date>.jsonl.gz with rows
        {"t": table, "h": header, "v": values, "ok": len(v) == len(h)} (input of ctgov_aact_versions).
--snapshot: one snapshot for a list of trials -> DIR/<table>.jsonl.gz, first row {"header": [...]}, then
        {"v": values, "ok": bool} (input of ctgov_group_estimate).
Credentials come from the environment and are never printed. Output is registry data: keep it out of this repository.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import gzip
import http.cookiejar
import json
import os
import re
import struct
import time
import urllib.parse
import urllib.request
import zlib

BASE = "https://aact.ctti-clinicaltrials.org"


def opener():
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    op.addheaders = [("User-Agent", "research client (aact flat files)")]
    page = op.open(BASE + "/session/new", timeout=30).read().decode()
    tok = re.search(r'name="authenticity_token" value="([^"]+)"', page).group(1)
    data = urllib.parse.urlencode({"authenticity_token": tok, "email_address": os.environ["AACT_USER"],
                                   "password": os.environ["AACT_PASSWORD"]}).encode()
    op.open(BASE + "/session", data=data, timeout=30).read()
    return op


def signed_url(snapshot_id: int | str) -> str:
    r = opener().open(f"{BASE}/snapshots/flat/{snapshot_id}/download", timeout=60)
    url = r.geturl()
    r.close()
    return url


def byte_range(url: str, a: int, b: int) -> bytes:
    req = urllib.request.Request(url, headers={"Range": f"bytes={a}-{b}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def central_directory(url: str) -> dict[str, dict]:
    req = urllib.request.Request(url, headers={"Range": "bytes=0-0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        size = int(r.headers["Content-Range"].split("/")[1])
    tail = byte_range(url, max(0, size - 70000), size - 1)
    i = tail.rfind(b"PK\x05\x06")
    cd_size, cd_off = struct.unpack("<II", tail[i + 12:i + 20])
    j = tail.rfind(b"PK\x06\x06")
    if j >= 0:                                     # ZIP64 end record
        _, cd_size, cd_off = struct.unpack("<QQQ", tail[j + 32:j + 56])
    cd = byte_range(url, cd_off, cd_off + cd_size - 1)
    out, p = {}, 0
    while p < len(cd) and cd[p:p + 4] == b"PK\x01\x02":
        method, = struct.unpack("<H", cd[p + 10:p + 12])
        csize, usize = struct.unpack("<II", cd[p + 20:p + 28])
        fl, el, cl = struct.unpack("<HHH", cd[p + 28:p + 34])
        off, = struct.unpack("<I", cd[p + 42:p + 46])
        name = cd[p + 46:p + 46 + fl].decode()
        extra = cd[p + 46 + fl:p + 46 + fl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[q:q + 4])
            if hid == 1:                           # ZIP64 sizes/offset, in this order when the 32-bit field is full
                vals = list(struct.unpack("<" + "Q" * (hl // 8), extra[q + 4:q + 4 + 8 * (hl // 8)]))
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if off == 0xFFFFFFFF:
                    off = vals.pop(0)
            q += 4 + hl
        out[name.split("/")[-1]] = {"method": method, "csize": csize, "usize": usize, "offset": off}
        p += 46 + fl + el + cl
    return out


def member_lines(url: str, m: dict, chunk: int = 8 << 20):
    head = byte_range(url, m["offset"], m["offset"] + 29)
    fl, el = struct.unpack("<HH", head[26:30])
    start = m["offset"] + 30 + fl + el
    end = start + m["csize"] - 1
    d = zlib.decompressobj(-15) if m["method"] == 8 else None
    buf, pos = b"", start
    while pos <= end:
        part = byte_range(url, pos, min(end, pos + chunk - 1))
        pos += len(part)
        buf += d.decompress(part) if d else part
        *lines, buf = buf.split(b"\n")
        for ln in lines:
            yield ln.decode("utf-8", "replace")
    if d:
        buf += d.flush()
    if buf:
        yield buf.decode("utf-8", "replace")


def table_rows(url: str, cd: dict, table: str, ncts: set) -> tuple[list[str], object]:
    """(header, generator of the value lists of the rows of these trials)."""
    it = member_lines(url, cd[table + ".txt"])
    head = next(it).split("|")
    ni = head.index("nct_id")
    return head, (v for v in (ln.split("|") for ln in it) if len(v) > ni and v[ni] in ncts)


def by_pick(pick: dict, tables: list[str], out: str, workers: int = 3):
    groups = {}
    for nct, (d, i) in pick.items():
        groups.setdefault((d, i), set()).add(nct)

    def one(key):
        d, i = key
        path = f"{out}/{d}.jsonl.gz"
        if os.path.exists(path):
            return d, "skip"
        err = None
        for attempt in range(4):
            try:
                url = signed_url(i)
                cd = central_directory(url)
                cnt = {}
                with gzip.open(path + ".part", "wt", encoding="utf-8") as f:
                    for t in tables:
                        if t + ".txt" not in cd:
                            cnt[t] = None
                            continue
                        k = 0
                        head, rows = table_rows(url, cd, t, groups[key])
                        for v in rows:
                            f.write(json.dumps({"t": t, "h": head, "v": v, "ok": len(v) == len(head)}, ensure_ascii=False) + "\n")
                            k += 1
                        cnt[t] = k
                os.replace(path + ".part", path)
                return d, cnt
            except Exception as e:           # network: retry with a fresh signed link
                err = repr(e)
                time.sleep(20 * (attempt + 1))
        return d, "FAILED " + (err or "")

    with cf.ThreadPoolExecutor(workers) as ex:
        for d, r in ex.map(one, sorted(groups)):
            print(time.strftime("%H:%M:%S"), d, r, flush=True)


def by_snapshot(snapshot_id: str, ncts: set, tables: list[str], out: str):
    for t in tables:
        path = f"{out}/{t}.jsonl.gz"
        if os.path.exists(path):
            continue
        url = signed_url(snapshot_id)
        cd = central_directory(url)
        k = bad = 0
        head, rows = table_rows(url, cd, t, ncts)
        with gzip.open(path + ".part", "wt", encoding="utf-8") as f:
            f.write(json.dumps({"header": head}) + "\n")
            for v in rows:
                ok = len(v) == len(head)
                bad += not ok
                f.write(json.dumps({"v": v, "ok": ok}, ensure_ascii=False) + "\n")
                k += 1
        os.replace(path + ".part", path)
        print(t, k, "rows", bad, "ambiguous", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pick", help="{nct: [date, snapshot_id]}")
    ap.add_argument("--snapshot", help="one snapshot id (with --ncts)")
    ap.add_argument("--ncts")
    ap.add_argument("--tables", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    tables = a.tables.split(",")
    if a.pick:
        by_pick(json.load(open(a.pick)), tables, a.out, a.workers)
    else:
        by_snapshot(a.snapshot, set(open(a.ncts).read().split()), tables, a.out)


if __name__ == "__main__":
    main()
