"""Conservative source inventory, not a classifier of errors. Never imports scanned modules."""
import argparse
import ast
import csv
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGEX = set("compile search match fullmatch findall finditer sub subn escape scanner".split())
TEXT = set(("lower upper casefold title capitalize strip lstrip rstrip split splitlines rsplit "
            "partition rpartition replace translate startswith endswith removesuffix removeprefix "
            "find rfind count isdigit isalpha isnumeric isalnum normalize encode decode").split())
FIELDS = set(("span text claim_plain label quote title abstract rationale description notes "
              "subject object primary_outcome actual_outcome outcome name intervention "
              "n_per_contrast duration experimental_unit precision_basis effect_reported "
              "cohort_or_trial_id source_id experiment_text source_text control_span").split())
HELPER = re.compile(r"norm|parse|token|alias|synonym|jaccard|overlap|similar|match|canon|vocab|fuzzy|levenshtein", re.I)
MODEL = re.compile(r"prompt|llm|complete|invoke|generate|chat|ask_json|call_json|embed", re.I)
RESOURCES = {".yaml", ".yml", ".json", ".j2", ".js", ".sh", ".html"}


def literal(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def categories(n):
    if isinstance(n, ast.Call):
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        if name in REGEX or (name == "split" and isinstance(f, ast.Attribute)
                             and getattr(f.value, "id", "") in {"re", "regex"}):
            yield "regex_or_match"
        elif name in TEXT:
            yield "string_op"
        elif HELPER.search(name):
            yield "lexical_helper"
        if name != "fullmatch" and MODEL.search(name):  # fullmatch contains the substring "llm"
            yield "model_or_prompt"
        if name == "get" and n.args and literal(n.args[0]) and n.args[0].value in FIELDS:
            yield "field"
    elif isinstance(n, ast.Compare):
        if any(isinstance(op, (ast.In, ast.NotIn)) for op in n.ops):
            yield "literal_membership" if literal(n.left) else "membership"
        if any(isinstance(op, (ast.Eq, ast.NotEq)) for op in n.ops):
            yield "literal_equality" if any(map(literal, [n.left, *n.comparators])) else "other_equality"
    elif isinstance(n, ast.Constant) and literal(n) and re.search(r"[aA]-[zZ]", n.value):
        yield "ascii_range_candidate"
    elif isinstance(n, ast.MatchValue) and literal(n.value):
        yield "literal_case"
    elif isinstance(n, (ast.List, ast.Set, ast.Tuple, ast.Dict)):
        if any(literal(x) for x in ast.iter_child_nodes(n)):
            yield "mapping_or_vocabulary"
    elif isinstance(n, (ast.Assign, ast.AnnAssign)) and literal(n.value):
        yield "string_assignment"
    elif isinstance(n, ast.Attribute) and n.attr in FIELDS:
        yield "field"
    elif isinstance(n, ast.Subscript) and literal(n.slice) and n.slice.value in FIELDS:
        yield "field"
    elif isinstance(n, ast.Name) and n.id in FIELDS and isinstance(n.ctx, ast.Load):
        yield "field"


def scan(source):
    lines = source.splitlines()

    def walk(n, scope):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = (*scope, n.name)
        for tag in categories(n):
            line = " ".join(lines[n.lineno-1].split())
            if re.search(r"api[_-]?key|password|bearer |secret|access_token|refresh_token", line, re.I):
                line = "[omitted]"
            yield n.lineno, n.col_offset, ".".join(scope) or "<module>", tag, line[:160]
        for child in ast.iter_child_nodes(n):
            yield from walk(child, scope)

    return sorted(walk(ast.parse(source), ()))


def eligible(path):
    name = path.as_posix().lower()
    return not any(x in name for x in ("holdout", "gold")) and path.suffix in RESOURCES | {".py"}


def inventory(root, sources, trace, writer):
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *sources], cwd=root).decode()
    files = {}
    counts = Counter()
    for path in sorted(Path(s) for s in tracked.split("\0") if s):
        if not eligible(path):
            continue
        p = root / path
        if not p.is_file() or p.is_symlink() or not p.resolve().is_relative_to(root):
            raise ValueError(f"Missing or unsafe tracked source: {path}")
        data = p.read_bytes()
        name = path.as_posix()
        info = files[name] = dict(sha256=hashlib.sha256(data).hexdigest())
        if path.suffix != ".py":
            info["scope"] = "manifest_only"
            continue
        info["scope"] = "ast"
        hits = scan(data.decode("utf-8-sig"))
        seen = set(trace.get(name, []))
        info["hits"] = len(hits)
        info["categories"] = Counter(hit[3] for hit in hits)
        info["visited_sites"] = sum(line in seen for line, *_ in hits) if trace else None
        for line, col, scope, kind, excerpt in hits:
            counts[kind] += 1
            visited = int(line in seen) if trace else ""
            writer.writerow([name, line, col, scope, kind, visited, excerpt])
    return dict(python=sum(i["scope"] == "ast" for i in files.values()),
                sites=sum(counts.values()), categories=counts, files=files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Output directory")
    parser.add_argument("--trace", type=Path, help="Same checkout, from wording_invariance")
    parser.add_argument("--kg-dir", type=Path, help="Optional companion checkout. Keep outputs private.")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    trace = json.loads(args.trace.read_text()) if args.trace else {}
    repos = [("hyp-arena", ROOT, ["hyparena", "scripts", "configs"], trace)]
    if args.kg_dir:
        repos.append(("longevity-kg", args.kg_dir.resolve(), ["tools", "validate.py"], {}))
    for repo, root, paths, lines in repos:
        with (args.out / (repo + ".tsv")).open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, delimiter="\t", lineterminator="\n")
            writer.writerow(["path", "line", "byte_offset", "scope", "category", "line_visited", "source"])
            report = inventory(root, paths, lines, writer)
        (args.out / (repo + ".json")).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(repo, report["python"], report["sites"], "sites")


if __name__ == "__main__":
    main()
