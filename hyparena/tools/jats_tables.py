"""Read-only, source-addressed projection of a narrow JATS XHTML table profile."""
from collections import Counter
import re
from xml.etree.ElementTree import ParseError

from . import jats

VERSION = "jats-cell-links-1"


class TableError(ValueError):
    """Stable reason for withholding a cell comparison."""


def _check(condition, reason):
    if not condition:
        raise TableError(reason)


def _article(data, pmid, pmcid, license_name):
    _check(len(data) <= 8 * 1024 * 1024 and b"\0" not in data, "invalid_xml")
    try:
        root = jats.xml(data)
    except (ValueError, ParseError, LookupError):
        raise TableError("invalid_xml") from None
    articles = [root] if root.tag == "article" else root.findall("article")
    _check(len(articles) == 1, "identity_mismatch")
    article = articles[0]
    meta = article.find("front/article-meta")
    _check(meta is not None, "identity_mismatch")
    ids = jats.jats_ids(meta)
    kinds = Counter(e.get("pub-id-type") for e in meta.findall("article-id"))
    _check(kinds["pmid"] == kinds["pmc"] + kinds["pmcid"] == 1
           and isinstance(pmid, str) and re.fullmatch("[1-9][0-9]*", pmid)
           and ids.get("pmid") == pmid and pmcid and ids.get("pmcid") == pmcid, "identity_mismatch")
    _check("retract" not in article.get("article-type", "").lower() and not any(
        x.get("related-article-type") == "retracted-article" for x in meta.iter()), "retracted")
    declared = set()
    for entry in meta.findall("permissions/license"):
        codes = {c for s in (*entry.attrib.values(), jats.inline(entry)) if (c := jats.license_code(s))}
        _check(codes, "license_blocked")
        declared.update(codes)
    _check(isinstance(license_name, str) and license_name in jats.LICENSES
           and declared == {license_name}, "license_blocked")
    return article


def _find_table(article, table_id):
    _check(isinstance(table_id, str) and table_id.strip(), "table_missing")
    candidates = []
    stack = [x for x in article if x.tag in {"body", "back", "floats-group"}]
    while stack:
        node = stack.pop()
        if node.tag == "table-wrap" and node.get("id") == table_id:
            candidates.append(node)
        elif node.tag not in {"ref-list", "supplementary-material", "sub-article", "table-wrap"}:
            stack.extend(node)
    _check(candidates, "table_missing")
    _check(len(candidates) == 1, "duplicate_id")
    wrap = candidates[0]
    _check(len(list(wrap.iter("table"))) == 1 and wrap.find("table") is not None, "unsupported_table")
    ids = Counter(e.get("id") for e in article.iter() if e.get("id"))
    _check(all(ids[e.get("id")] == 1 for e in wrap.iter() if e.get("id")), "duplicate_id")
    return wrap


def _span(node, key, limit):
    value = node.get(key, "1")
    _check(re.fullmatch(r"[1-9][0-9]{0,3}", value) and int(value) <= limit, "invalid_grid")
    return int(value)


def _expand(section, section_path, source_headers):
    """Grid slots point to original XML nodes, including repeated header slots."""
    rows = list(section)
    _check(0 < len(rows) <= 2000, "invalid_grid")
    grid = [{} for _ in rows]
    items = {}
    for r, tr in enumerate(rows):
        _check(tr.tag == "tr", "unsupported_table")
        col = 0
        counts = Counter()
        for cell in tr:
            tag = cell.tag
            _check(tag in {"td", "th"}, "unsupported_table")
            counts[tag] += 1
            while col in grid[r]:
                col += 1
            width = _span(cell, "colspan", 250)
            height = _span(cell, "rowspan", 2000)
            _check(r + height <= len(rows) and col + width <= 250, "invalid_grid")
            _check(tag != "td" or width == height == 1, "merged_data")
            if section.tag == "thead":
                _check(tag == "th" and cell.get("scope") in (None, "col", "colgroup"), "unsupported_table")
            elif tag == "th":
                _check(cell.get("scope") in (None, "row", "rowgroup"), "unsupported_table")
            else:
                _check("scope" not in cell.attrib, "unsupported_table")
            path = f"{section_path}/tr[{r+1}]/{tag}[{counts[tag]}]"
            items[cell] = dict(path=path, id=cell.get("id"), text=jats.inline(cell, omit={"xref"}),
                               row=r, column=col, rowspan=height, colspan=width,
                               notes=[n.get("rid") for n in cell.iter("xref")])
            if source_headers and tag == "th":
                # Never interpret a flattened subscript or an omitted child as a label.
                _check(not len(cell), "header_markup")
                items[cell]["source_text"] = cell.text or ""
            for rr in range(r, r + height):
                for cc in range(col, col + width):
                    _check(cc not in grid[rr], "invalid_grid")
                    grid[rr][cc] = cell
            col += width
    width = len(grid[0])
    _check(width and all(len(row) == width and max(row) < width for row in grid), "invalid_grid")
    return [[row[c] for c in range(width)] for row in grid], items


def _project(table, source_headers):
    _check(len(table.findall("thead")) == 1 and len(table.findall("tbody")) == 1
           and all(c.tag in {"col", "colgroup", "thead", "tbody"} for c in table), "unsupported_table")
    top, headers = _expand(table.find("thead"), "table/thead", source_headers)
    body, cells = _expand(table.find("tbody"), "table/tbody", source_headers)
    _check(len(top[0]) == len(body[0]), "invalid_grid")
    # Bound expanded header references as well as the raw grid size.
    _check(len(body) * len(top[0]) * (len(top) + len(top[0])) <= 2_000_000, "unsupported_table")
    _check(not any("headers" in c.attrib for c in (*headers, *cells) if c.tag == "th"),
           "unsupported_table")
    links = []
    stub = None
    for row in body:
        start = next((i for i, c in enumerate(row) if c.tag == "td"), len(row))
        _check(0 < start < len(row) and all(c.tag == "td" for c in row[start:]), "unsupported_table")
        if stub is None:
            stub = start
        _check(start == stub, "invalid_grid")
        left = [cells[c] for c in dict.fromkeys(row[:start])]
        for col, node in enumerate(row[start:], start):
            above = [headers[c] for c in dict.fromkeys(t[col] for t in top)]
            _check(all(h["text"] for h in left + above), "empty_header")
            _check(all(h["column"] >= start for h in above), "invalid_grid")
            if "headers" in node.attrib:
                supplied = node.get("headers").split()
                expected = [h["id"] for h in left + above]
                _check(all(expected) and Counter(expected) == Counter(supplied), "header_conflict")
            links.append(dict(row_headers=left, column_headers=above, cell=cells[node],
                              plain=not len(node), explicit="headers" in node.attrib))
    return links


def project(data, *, expected_sha256, pmid, pmcid, license_name, table_id, source_headers=False):
    """Paths use ElementTree syntax relative to the uniquely selected table-wrap."""
    _check(isinstance(data, bytes) and jats.digest(data) == expected_sha256, "unverified")
    article = _article(data, pmid, pmcid, license_name)
    wrap = _find_table(article, table_id)
    notes = wrap.findall("table-wrap-foot")
    note_ids = {n.get("id") for foot in notes for n in foot.iter("fn") if n.get("id")}
    for xref in wrap.iter("xref"):
        _check(xref.get("ref-type") in {"fn", "table-fn"} and xref.get("rid") in note_ids,
               "unresolved_note")
    table = wrap.find("table")
    _check(table.find("tfoot") is None, "notes_require_review")
    rows = _project(table, source_headers)
    return dict(version=VERSION, sha256=expected_sha256, pmid=pmid, pmcid=pmcid, license=license_name,
                table_id=table_id, caption=jats.inline(wrap.find("caption")), links=rows,
                notes=[jats.inline(foot) for foot in notes],
                review_required=bool(notes) or any(t.tag in {"sup", "fn"} for t in wrap.iter()))
