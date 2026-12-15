"""Deterministic rendering of open JATS articles and verification of source identity."""

from difflib import SequenceMatcher
from hashlib import sha256
import re
import unicodedata
import xml.etree.ElementTree as ET

VERSION = "jats2text-0.1"
MULTIPART_VERSION = "jats2text-0.2"
FIGURE_STATEMENTS_VERSION = "jats2text-0.3"
QUOTE_BLOCKS_VERSION = "jats2text-0.4"
LICENSES = frozenset("cc-by cc-by-sa cc-by-nc cc-by-nc-sa cc-by-nd cc-by-nc-nd cc0 pd".split())
FLOATS = {"supplementary-material", "fig", "table-wrap"}
SECTIONS = {
    "intro": r"intro|background",
    "methods": r"method|material|patient|procedure|experimental",
    "results": r"result|finding",
    "discussion": r"discussion|interpretation",
    "conclusions": r"conclusion",
}


class Rejected(ValueError):
    def __init__(self, outcome, reason):
        super().__init__(reason)
        self.outcome = outcome


def digest(data):
    return sha256(data).hexdigest()


def xml(data):
    # JATS declares an external DTD, but processing only needs the XML document.
    if re.search(rb"<!ENTITY\b", data, re.I):
        raise ValueError("custom XML entity declarations")
    root = ET.fromstring(data)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    return root


def norm(value):
    return " ".join(unicodedata.normalize("NFC", value or "").split())


def inline(node, *, refs=True, omit=()):
    if node is None:
        return ""
    def render(element):
        parts = [element.text or ""]
        for child in element:
            if child.tag in omit:
                value = ""
            elif child.tag == "xref" and child.get("ref-type") == "bibr" and refs:
                label = norm("".join(child.itertext())) or child.get("rid", "")
                value = f"[ref:{label}]" if label else ""
            elif child.tag == "alternatives":
                preferred = next((child.find(name) for name in ("math", "tex-math", "textual-form")
                                  if child.find(name) is not None), None)
                value = render(preferred) if preferred is not None else ""
            elif child.tag == "break":
                value = " "
            else:
                value = render(child)
                if child.tag == "sup" and re.fullmatch(r"[−+-]?\d+", value.strip()):
                    value = "^" + value
                if child.tag in {"p", "list-item", "title", "tex-math"}:
                    value = " " + value + " "
            parts.extend((value, child.tail or ""))
        return "".join(parts)
    return norm(render(node))


def license_code(value):
    value = norm(value).lower().rstrip(".")
    url = re.search(r"creativecommons\.org/(licenses/([a-z-]+)|publicdomain/(zero|mark))/", value)
    if url:
        code = ("cc-" + url[2]) if url[2] else ("cc0" if url[3] == "zero" else "pd")
        return code if code in LICENSES else None
    short = re.sub(r"\s+", "-", value)
    if short in LICENSES:
        return short
    if value == "public domain":
        return "pd"
    for label, code in (
        ("attribution non-commercial no derivatives", "cc-by-nc-nd"),
        ("attribution noncommercial noderivatives", "cc-by-nc-nd"),
        ("attribution non-commercial share alike", "cc-by-nc-sa"),
        ("attribution noncommercial sharealike", "cc-by-nc-sa"),
        ("attribution non-commercial", "cc-by-nc"), ("attribution noncommercial", "cc-by-nc"),
        ("attribution no derivatives", "cc-by-nd"), ("attribution noderivatives", "cc-by-nd"),
        ("attribution share alike", "cc-by-sa"), ("attribution sharealike", "cc-by-sa"),
        ("attribution", "cc-by"),
    ):
        phrase = re.escape(label).replace(r"\ ", r"[- ]+")
        if re.search(r"creative commons[- ]+" + phrase +
                     r"(?:\s*\(cc[- ][a-z -]+\))?\s*(?:\d\.\d|international|unported|license|licence|$)", value):
            return code
    return None


def jats_ids(meta):
    data = {}
    for element in meta.findall("article-id"):
        kind = element.get("pub-id-type")
        value = inline(element)
        if kind in {"pmc", "pmcid"} and re.fullmatch(r"(?:PMC)?[1-9]\d*", value, re.I):
            data["pmcid"] = "PMC" + value.upper().removeprefix("PMC")
        elif kind in {"pmid", "doi"} and value:
            data[kind] = value.lower().removeprefix("https://doi.org/")
    return data


def similar(a, b):
    def normalized(value):
        return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))
    left, right = normalized(a), normalized(b)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left.split(), right.split(), autojunk=False).ratio()


def table_rows(table):
    """Expand spans within each HTML row group and keep cell order and units."""
    if table is None:
        return []
    output = []
    for group in [table, *[x for x in table if x.tag in {"thead", "tbody", "tfoot"}]]:
        spans = {}
        for row in group.findall("tr"):
            cells = {}
            next_spans = {}
            for column, (remaining, value) in spans.items():
                cells[column] = value
                if remaining > 1:
                    next_spans[column] = (remaining - 1, value)
            column = 0
            for element in row:
                if element.tag not in {"th", "td"}:
                    continue
                while column in cells:
                    column += 1
                width = int(element.get("colspan", "1"))
                height = int(element.get("rowspan", "1"))
                if not 1 <= width <= 250 or not 1 <= height <= 2000:
                    raise ValueError("unsupported table span")
                value = inline(element)
                for offset in range(width):
                    if column + offset in cells:
                        raise ValueError("overlapping table spans")
                    cells[column + offset] = value
                    if height > 1:
                        next_spans[column + offset] = (height - 1, value)
                column += width
            output.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
            spans = next_spans
    return output


def parse(data, expected, pubmed, license_name, version, *, minimum_body=5000, parser_version=VERSION):
    if parser_version not in {VERSION, MULTIPART_VERSION, FIGURE_STATEMENTS_VERSION, QUOTE_BLOCKS_VERSION}:
        raise ValueError("unsupported parser version")
    multipart = parser_version != VERSION
    figure_statements = parser_version in {FIGURE_STATEMENTS_VERSION, QUOTE_BLOCKS_VERSION}
    structured_quotes = parser_version == QUOTE_BLOCKS_VERSION
    floats = FLOATS | {"fig-group"} if multipart else FLOATS
    root = xml(data)
    article = root if root.tag == "article" else root.find("./article")
    if article is None:
        raise Rejected("parse_fail", "missing_jats_article")
    meta = article.find("front/article-meta")
    if meta is None:
        raise Rejected("parse_fail", "missing_article_meta")
    ids = jats_ids(meta)
    if any(ids.get(key) != value for key, value in expected.items() if value):
        raise Rejected("identity_mismatch", "jats_identifier")
    if "retract" in article.get("article-type", "").lower() or any(
        item.get("related-article-type") == "retracted-article" for item in meta.iter("related-article")
    ):
        raise Rejected("retracted", "jats_retraction_notice")
    declared = set()
    for element in meta.findall("permissions/license"):
        for target in (*element.attrib.values(), inline(element)):
            if code := license_code(target):
                declared.add(code)
    if declared and declared != {license_name}:
        raise Rejected("license_blocked", "jats_license_conflict")

    title_group = meta.find("title-group")
    title = norm(" : ".join(inline(node) for node in title_group
                           if node.tag in {"article-title", "subtitle"})) if title_group is not None else ""
    abstracts = [x for x in meta.findall("abstract") if not x.get("abstract-type")]
    # Some deposits use a single typed abstract as the only abstract.
    abstracts = abstracts or meta.findall("abstract")[:1]
    abstract_parts = []
    if abstracts:
        for part in abstracts[0]:
            heading = inline(part.find("title"))
            if (part.get("sec-type") == "highlights"
                or re.fullmatch(r"highlights|electronic supplementary material|supplementary information", heading, re.I)):
                continue
            if value := inline(part, refs=False):
                abstract_parts.append(dict(heading=heading, text=value))
    abstract = norm(" ".join(part["text"] for part in abstract_parts))
    if not abstract and abstracts and not len(abstracts[0]):
        abstract = inline(abstracts[0], refs=False)
    if similar(title, pubmed["title"]) < 0.9:
        raise Rejected("identity_mismatch", "pubmed_title")
    warnings = []
    if abstract and pubmed["abstract"]:
        if similar(abstract, pubmed["abstract"]) < 0.9:
            raise Rejected("identity_mismatch", "pubmed_abstract")
    else:
        warnings.append("abstract_comparison_unavailable")

    body = article.find("body")
    if body is None:
        raise Rejected("abstract_only", "missing_body")

    blocks = []
    identifiers = set()
    section_types = set()

    def add(node, path, kind, value, **details):
        if not value:
            return
        fingerprint = digest(value.encode())
        identifier = node.get("id") or path
        if identifier in identifiers:
            identifier = path
        identifiers.add(identifier)
        blocks.append(dict(block_id=f"{identifier}#h:{fingerprint[:8]}", type=kind, text=value, **details))

    def embedded(node, extra=frozenset()):
        for child in node:
            if child.tag in floats | {"disp-formula"} | extra:
                yield child
            else:
                yield from embedded(child, extra)

    def visit(parent, path, level):
        sections = []
        for index, node in enumerate(parent, 1):
            child_path = f"{path}/{node.tag}{index}"
            tag = node.tag
            if tag == "sec":
                heading = inline(node.find("title"))
                hint = node.get("sec-type", "") + " " + heading
                kind = next((name for name, pattern in SECTIONS.items() if re.search(pattern, hint, re.I)), "other")
                if re.search(r"\bresults?\b", hint, re.I):
                    section_types.add("results")
                section_types.add(kind)
                add(node, child_path, "heading", heading, section_type=kind, level=level)
                sections.append(dict(title=heading, type=kind, children=visit(node, child_path, min(level+1, 6))))
            elif tag == "table-wrap":
                label, caption = map(lambda name: inline(node.find(name)), ("label", "caption"))
                notes = [inline(x) for x in node.findall("table-wrap-foot")]
                try:
                    tables = node.findall(".//table") if multipart else [node.find(".//table")]
                    panels = [table_rows(table) for table in tables]
                    rows = [row for panel in panels for row in panel]
                except ValueError:
                    panels, rows = [], []
                    warnings.append("invalid_table_spans")
                if not rows:
                    warnings.append("table_without_text_rows")
                serial = "\n".join(filter(None, (label, caption, "\n".join("\t".join(row) for row in rows), *notes)))
                details = {"panel_row_counts": [len(panel) for panel in panels]} if len(panels) > 1 else {}
                add(node, child_path, "table", serial or "[Table without textual representation]",
                    label=label, caption=caption, rows=rows, notes=notes, **details)
            elif tag in {"fig", "supplementary-material"} or (multipart and tag == "fig-group"):
                caption = inline(node.find("caption"))
                label = inline(node.find("label"))
                add(node, child_path, tag, norm(" ".join((label, caption))), label=label, caption=caption)
                if multipart and tag in {"fig", "fig-group"}:
                    extra = {"statement"} if figure_statements else set()
                    if structured_quotes:
                        extra.add("abstract")
                    visit(list(embedded(node, extra)), child_path, level)
            elif tag in {"p", "list", "disp-formula", "boxed-text", "def-list", "statement", "preformat", "verse-group"} or (
                structured_quotes and tag in {"disp-quote", "abstract"}
            ):
                value = inline(node, omit=floats | {"disp-formula"})
                if tag == "disp-formula" and not value:
                    value = "[Formula]"
                add(node, child_path, tag, value)
                # Floats can be embedded inside paragraphs and list items.
                contained = list(embedded(node))
                if contained:
                    visit(contained, child_path, level)
            elif tag in {"ack", "app", "app-group", "table-wrap-group", "fig-group", "floats-group"}:
                visit(node, child_path, level)
        return sections

    sections = visit(body, "body", 2)
    for parent_name in ("floats-group", "back"):
        if (parent := article.find(parent_name)) is not None:
            visit(parent, parent_name, 2)
    tables = [block for block in blocks if block["type"] == "table"]
    expected_tables = sum(len(parent.findall(".//table-wrap")) for parent in
                          (body, article.find("floats-group"), article.find("back")) if parent is not None)
    if len(tables) != expected_tables:
        warnings.append("table_count_mismatch")
    body_chars = sum(len(b["text"]) for b in blocks if b["type"] in {"p", "list", "boxed-text"})
    if body_chars < minimum_body:
        raise Rejected("abstract_only", "body_below_minimum")
    paragraphs = [b["text"] for b in blocks if b["type"] == "p" and len(b["text"]) > 120]
    if len(paragraphs) != len(set(paragraphs)):
        warnings.append("duplicate_paragraphs")
    article_type = article.get("article-type", "")
    research = article_type in {"research-article", "clinical-trial"}
    combined = "\n".join(b["text"] for b in blocks)
    if combined.count("\ufffd") > max(2, len(combined) // 1000):
        warnings.append("excess_replacement_characters")
    if research and "results" not in section_types:
        warnings.append("research_results_heading_missing")
    critical = {"table_count_mismatch", "table_without_text_rows", "excess_replacement_characters"}
    qc = "fail" if critical.intersection(warnings) else "warn" if warnings else "pass"
    refs = [jats_ids_for_reference(x) for x in article.findall("back//ref")]
    front = dict(title=title, abstract=abstract, abstract_parts=abstract_parts, license=license_name, license_in_xml=sorted(declared),
                 pub_dates=[dict(kind=x.get("date-type") or x.get("pub-type"), year=x.findtext("year"),
                                 month=x.findtext("month"), day=x.findtext("day")) for x in meta.findall("pub-date")])
    pieces = ["# " + title, abstract]
    for b in blocks:
        value = b["text"]
        if b["type"] == "heading":
            value = "#" * b["level"] + " " + value
        elif b["type"] == "table":
            # Use an adaptive fence so the article cannot terminate its own table.
            fence = "`" * max(3, max((len(x) + 1 for x in re.findall(r"`+", value)), default=0))
            value = f"{fence}tsv\n{value}\n{fence}"
        pieces.append(value)
    text = "\n\n".join(filter(None, pieces)) + "\n"
    doc = dict(ids=ids, version=version, parser_version=parser_version, article_type=article_type, front=front,
               sections=sections, blocks=blocks, references=[ref for ref in refs if ref],
               qc=qc, qc_reasons=sorted(set(warnings)), body_chars=body_chars,
               source_table_count=expected_tables, text_sha256=digest(text.encode()))
    return doc, text


def jats_ids_for_reference(node):
    return {element.get("pub-id-type"): inline(element) for element in node.iter("pub-id")
            if element.get("pub-id-type") in {"pmid", "doi"} and inline(element)}
