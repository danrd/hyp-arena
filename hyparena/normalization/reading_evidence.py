"""Offline checks for a paper-task/1 reply, before import or reference matching."""
from collections import Counter
import json

from .evidence import Window, digest
from .numeric_evidence import dose_check, magnitude, numbers, numeric_status

VERSION = "paper-evidence-1"
_FIELDS = {"studies": ("n_total",), "arms": ("n", "dose"),
           "meta_analysis_extra": ("k_trials", "participants", "i2"),
           "outcomes": (), "results": ("effect_reported",),
           "mechanistic_findings": (), "abstract_vs_results": ()}
_QUOTES = {"results", "mechanistic_findings", "abstract_vs_results"}


def fingerprint(obj):
    return digest(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _sections(task):
    text, paper = task["text"], task["paper"]
    marker = {"full_text": "\n\nFull text:\n", "abstract+results_excerpt": "\n\nResults and tables:\n"}.get(
        paper["text_used"])
    if marker and text.count(marker) != 1:
        raise ValueError("Missing or ambiguous snapshot marker")
    head = text.index(marker) if marker else len(text)
    title = paper.get("title") or ""
    start = len(title) if title and (text.startswith(title + "\n") or text[:head] == title) else 0
    return (start, head), (head + len(marker or ""), len(text))


def audit(task, reply):
    """Report each supplied value once, including rows that never find a benchmark pair."""
    text, tid = task["text"], task["task_id"]
    if (task["format"] != "paper-task/1" or task["paper"].get("retracted")
            or digest(text) != task["text_hash"]
            or fingerprint({k: v for k, v in task.items() if k != "task_id"}) != tid
            or reply.get("task_id") != tid or reply.get("coverage") != "complete"):
        raise ValueError("Ineligible snapshot, changed task or incomplete/mismatched reply")
    body = reply["skeleton"]
    if not (body.get("results") or body.get("mechanistic_findings")) and not (
            body.get("results") == [] and body.get("mechanistic_findings") == []
            and str(reply.get("no_findings_reason") or "").strip()):
        raise ValueError("Empty reading needs an explicit reason")
    abstract, full = _sections(task)
    source = Counter(map(magnitude, numbers(text)))
    whole = Window((0, len(text)), (0, len(text)))
    quotes, fields, doses = Counter(), Counter(), Counter()
    entries = []
    for kind, names in _FIELDS.items():
        seen = set()
        for row in body.get(kind, []):
            rid = row["id"]
            if not isinstance(rid, str) or not rid.strip() or rid in seen:
                raise ValueError(f"Missing or duplicate id in {kind}")
            seen.add(rid)
            if kind in _QUOTES:
                section = abstract if row.get("location", "abstract") == "abstract" else full
                bound = Window(section, section).locate(text, row.get("quote"))
                quotes[bound["status"]] += 1
                entries.append(dict(kind=kind, id=rid, field="quote", **bound))
            for name in names:
                value = row.get(name)
                if value is None:
                    fields["missing"] += 1
                    continue
                if kind == "results":
                    # Never borrow a number from the support of a different field.
                    quote, support = row.get("quote"), bound
                else:
                    quote = (row.get("support") or {}).get(name)
                    support = whole.locate(text, quote)
                local = quote if support["status"] == "local" else ""
                tokens = numbers(str(value))
                status = numeric_status(tokens, Counter(map(magnitude, numbers(local))), source)
                if status == "absent" and all(n in source for n in map(magnitude, tokens)):
                    status = "ambiguous"
                if status == "elsewhere" and not local:
                    status = "unbound"
                entry = dict(kind=kind, id=rid, field=name, status=status, support=support)
                if name == "dose":
                    dose = dose_check(value, local, text, source)
                    doses[dose["status"]] += 1
                    entry["dose"] = dose
                if name == "effect_reported":
                    # Repetition alone does not make an effect a fabricated number.
                    entry["absent_token"] = any(n is not None and n not in source for n in map(magnitude, tokens))
                fields[status] += 1
                entries.append(entry)
    return dict(version=VERSION, task_id=tid, text_hash=task["text_hash"], reply_sha256=fingerprint(reply),
                summary=dict(quotes=dict(quotes), numbers=dict(fields), doses=dict(doses),
                             scale_warnings=sum(bool(e.get("dose", {}).get("same_digits_other_scale"))
                                                for e in entries)),
                entries=entries)
