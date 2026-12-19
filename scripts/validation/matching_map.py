"""Index matching expressions and validate the proposed normalization review routes.

Run as a module. No source under audit is imported or evaluated.
"""
import argparse
import ast
import csv
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import jinja2
import yaml

from scripts.validation import text_joins
from scripts.validation.lexical_inventory import ROOT, categories, eligible, literal

SPEC = ROOT / "specs/whole-system/normalization-2026-12-17.yaml"
DIRECT = {"derived_text_membership", "regex_or_match", "literal_membership", "substring", "literal_case",
          "sql_pattern", "ascii_range_candidate", "template_compare", "shell_js_pattern", "text_membership"}
INDIRECT = {"membership", "lexical_helper", "literal_equality", "other_equality",
            "template_condition", "template_filter", "lookup", "index", "similarity"}
LOOKUP = {"get", "setdefault", "getattr", "hasattr", "pop"}
SIMILARITY = {"ratio", "SequenceMatcher", "cosine_similarity", "intersection", "issubset",
              "isdisjoint", "difference", "distance", "contains", "isin"}
SUBSTRING = {"find", "rfind", "startswith", "endswith", "index", "rindex", "removeprefix",
             "removesuffix", "count", "partition", "rpartition"}
HEAD = ["key", "path", "line", "scope", "layer", "operation", "topics", "expression"]


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def validate(spec):
    dev = read_yaml(ROOT / spec["inputs"]["development"])
    scripts = read_yaml(ROOT / spec["inputs"]["scripts"])
    expected = dict(pilot=range(1, 40), cases=[c[0] for c in dev["cases"]],
                    paths=scripts["paths"], extra=range(len(dev["extra"])),
                    queries=range(len(dev["queries"])))
    topics = spec["topics"]
    for field, universe in expected.items():
        refs = [ref for r in topics.values() for ref in r.get(field, [])]
        if Counter(refs) != Counter(universe):
            raise ValueError(f"{field} coverage differs: {Counter(universe) - Counter(refs)}, "
                             f"extra: {Counter(refs) - Counter(universe)}")
    for a, b in dev["contrasts"]:
        if not any({a, b} <= set(r.get("cases", [])) for r in topics.values()):
            raise ValueError(f"unmapped contrast: {a}, {b}")
    seen = set()
    for topic, relation, left, right, check in spec["obligations"]:
        if topic not in topics or relation not in {"same", "distinct", "reject", "conflict"}:
            raise ValueError((topic, relation))
        if not all(isinstance(s, str) and s for s in [left, right, check]) or left == right:
            raise ValueError((left, right, check))
        seen.add(topic)
    if seen != set(topics):
        raise ValueError(f"missing obligations: {set(topics) - seen}")


def vocabulary_links(sources):
    """Static name references only. Include module aliases such as ec._MCIDS."""
    definitions, uses = {}, defaultdict(list)
    for name, source in sources.items():
        tree = ast.parse(source)
        module = name[:-3].replace("/", ".")
        for node in tree.body:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(literal(x) for x in ast.walk(node.value)):
                continue
            for target in targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    definitions[module + "." + target.id] = (name, node.lineno, node.end_lineno)

        def visit(n, scope, aliases):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                scope = (*scope, n.name)
                aliases = aliases.copy()
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.asname:
                        aliases[a.asname] = a.name
            if isinstance(n, ast.ImportFrom) and n.module and not n.level:
                for a in n.names:
                    aliases[a.asname or a.name] = n.module + "." + a.name
            symbol = None
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                symbol = aliases.get(n.id, module + "." + n.id)
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in aliases:
                symbol = aliases[n.value.id] + "." + n.attr
            if symbol and symbol.rsplit(".", 1)[-1].isupper():
                uses[symbol].append((name, n.lineno, ".".join(scope) or "<module>"))
            for child in ast.iter_child_nodes(n):
                visit(child, scope, aliases)
        visit(tree, (), {})
    for symbol, location in sorted(definitions.items()):
        for ref in sorted(set(uses.get(symbol, []))) or [("-", "-", "-")]:
            yield [symbol, *location, *ref]


def _str_annotation(node):
    return ((isinstance(node, ast.Name) and node.id == "str")
            or (literal(node) and node.value == "str"))


def _text_bindings(scope, returns_text):
    """Single local definitions only. This is a review hint, not type inference."""
    definitions = {}
    writes = Counter()

    def assign(target, value):
        if isinstance(target, ast.Name):
            definitions[target.id] = value
        elif (isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List))
              and len(target.elts) == len(value.elts)):
            for left, right in zip(target.elts, value.elts):
                assign(left, right)

    def visit(node):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            writes[node.name] += 1
            return
        if isinstance(node, ast.Lambda):
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            writes[node.id] += 1
        elif isinstance(node, ast.arg):
            writes[node.arg] += 1
            if _str_annotation(node.annotation):
                definitions[node.arg] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                assign(target, node.value)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            assign(node.target, node.value)
        for child in ast.iter_child_nodes(node):
            visit(child)

    for child in ast.iter_child_nodes(scope):
        visit(child)

    def is_text(node, depth=0):
        if depth > 8:
            return False
        if isinstance(node, ast.Name):
            value = definitions.get(node.id)
            return (writes[node.id] == 1 and value is not None and value.lineno < node.lineno
                    and is_text(value, depth + 1))
        if isinstance(node, (ast.JoinedStr, ast.arg)) or literal(node):
            return True
        if not isinstance(node, ast.Call):
            return False
        f = node.func
        if isinstance(f, ast.Name):
            return f.id in (returns_text | {"str"}) and not writes[f.id]
        if isinstance(f, ast.Attribute):
            if f.attr in ("lower", "casefold", "upper", "strip", "lstrip", "rstrip", "join"):
                return True
            return f.attr == "sub" and isinstance(f.value, ast.Name) and f.value.id == "re"
        return False

    return is_text


def python_sites(source, scopes, *, with_flow=False):
    tree = ast.parse(source)
    if with_flow:
        from scripts.validation.vocabulary_flow import trace
        flows = trace(tree)
    returns_text = {node.name for node in tree.body
                    if isinstance(node, ast.FunctionDef) and _str_annotation(node.returns)}

    def walk(n, scope, is_text):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            is_text = _text_bindings(n, returns_text)
        elif isinstance(n, (ast.ClassDef, ast.Lambda)):
            is_text = None
        if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = (*scope, n.name)
            scopes[".".join(scope)] = n.lineno
        kinds = set(categories(n))
        if isinstance(n, ast.Call):
            name = getattr(n.func, "attr", getattr(n.func, "id", ""))
            if name in SUBSTRING:
                kinds.discard("string_op")
                kinds.add("substring")
            if name in SIMILARITY:
                kinds.add("similarity")
            if name in LOOKUP:
                kinds.add("lookup")
        if isinstance(n, ast.Compare) and "membership" in kinds:
            # Include "any(tok in text.lower() for tok in vocabulary)".
            for op, rhs in zip(n.ops, n.comparators):
                if not isinstance(op, (ast.In, ast.NotIn)):
                    continue
                method = getattr(getattr(rhs, "func", None), "attr", "")
                field = getattr(rhs, "id", getattr(rhs, "attr", ""))
                if method in {"lower", "casefold", "upper", "strip"} or re.search(
                    r"(?:^|_)(?:txt|text|quote|span|label|abstract|title|hay)$", field
                ):
                    kinds.discard("membership")
                    kinds.add("text_membership")
                elif is_text and is_text(rhs):
                    kinds.discard("membership")
                    kinds.add("derived_text_membership")
        if isinstance(n, ast.Subscript) and not isinstance(n.slice, ast.Slice):
            kinds.add("index")
        if literal(n) and re.search(r"\b(?:LIKE|GLOB|REGEXP|ILIKE)\s+['?:%$]", n.value, re.I):
            kinds.add("sql_pattern")
        if kinds:
            expr = ast.unparse(n)
            for op in sorted(kinds):
                hit = n.lineno, ".".join(scope) or "<module>", op, expr
                yield (*hit, sorted(flows.get(n, ()))) if with_flow else hit
        for child in ast.iter_child_nodes(n):
            yield from walk(child, scope, is_text)
    yield from walk(tree, (), None)


def other_sites(path, source):
    lines = source.splitlines()
    if path.suffix in {".j2", ".html"}:
        tree = jinja2.Environment().parse(source)
        nodes = jinja2.nodes
        for node in tree.find_all((nodes.If, nodes.CondExpr, nodes.Compare, nodes.Filter, nodes.Test)):
            kind = ("template_compare" if isinstance(node, nodes.Compare) else
                    "template_filter" if isinstance(node, (nodes.Filter, nodes.Test)) else
                    "template_condition")
            yield node.lineno, "<template>", kind, lines[node.lineno-1]
    elif path.suffix in {".js", ".sh"}:
        for i, line in enumerate(lines, 1):
            if re.search(r"\b(?:grep|sed|awk|case|match|test|includes|replace|startsWith|endsWith)\b|=~|==|!=", line):
                yield i, "<line>", "shell_js_pattern", line
    elif path.suffix in {".yaml", ".yml", ".json"}:
        # Resource keys only, never export contents or interpret them as runtime rules.
        tree = yaml.compose(source, Loader=yaml.SafeLoader)
        if isinstance(tree, yaml.MappingNode):
            for key, _ in tree.value:
                yield key.start_mark.line + 1, "<resource>", "resource_key", str(key.value)


def layer(op):
    if op in DIRECT:
        return "pattern"
    if op in INDIRECT:
        return "indirect"
    return "context"


def routes_for(topics, prefix):
    routes = defaultdict(lambda: defaultdict(list))
    for topic, policy in topics.items():
        for module, names in policy["selectors"].items():
            # Public data and validation scripts live outside the package.
            path = module if module.startswith("scripts/") else prefix + module
            for name in names:
                routes[path + ".py"][name].append(topic)
    return routes


def scan_tree(root, sources, routes, *, flows=None, joins=None):
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *sources], cwd=root).decode()
    files, rows, links, sources_py = {}, [], [], {}
    for path in sorted(Path(s) for s in tracked.split("\0") if s):
        if not eligible(path):
            continue
        p = root / path
        if not p.is_file() or p.is_symlink() or not p.resolve().is_relative_to(root):
            raise ValueError(f"Missing or unsafe source: {path}")
        data = p.read_bytes()
        source = data.decode("utf-8-sig")
        scopes = {}
        name = path.as_posix()
        rules = routes.get(name, {})
        if path.suffix == ".py":
            sources_py[name] = source
            if joins is not None:
                joins.extend(text_joins.inventory(source, name))
        hits = (python_sites(source, scopes, with_flow=flows is not None) if path.suffix == ".py"
                else other_sites(path, source))
        counts, instances = Counter(), Counter()
        for line, scope, op, expr, *refs in hits:
            topics = sorted({t for fn in rules if scope == fn or scope.startswith(fn + ".")
                             for t in rules[fn]})
            key = hashlib.sha256(json.dumps([name, scope, op, expr]).encode()).hexdigest()[:24]
            instances[key] += 1
            snippet = " ".join(expr.split())[:220].strip()
            if re.search(r"api[_-]?key|password|bearer |secret|access_token|refresh_token", expr, re.I):
                snippet = "[omitted]"
            rows.append([f"{key}-{instances[key]}", name, line, scope, layer(op), op,
                         ",".join(topics) or "-", snippet])
            if refs:
                for symbol, definition, route in refs[0]:
                    flows.append([*rows[-1][:7], symbol, definition, route])
            counts[layer(op)] += 1
        for fn, topics in rules.items():
            if fn not in scopes:
                raise ValueError(f"stale selector: {name}:{fn}")
            links.append([name, scopes[fn], fn, ",".join(sorted(topics))])
        files[name] = dict(sha256=hashlib.sha256(data).hexdigest(), counts=dict(counts))
    if missing := set(routes) - files.keys():
        raise ValueError(f"missing modules: {missing}")
    return files, sorted(rows, key=lambda x: (x[1], x[2], x[3], x[5], x[0])), sorted(links), list(vocabulary_links(sources_py))


def write_tsv(path, head, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        writer.writerow(head)
        writer.writerows(rows)


def write_index(out, files, rows, links):
    """Provide a compact view, preserving all other candidates in sites.tsv."""
    summary = defaultdict(Counter)
    scopes = defaultdict(list)
    for _, name, line, scope, group, op, topics, _ in rows:
        summary[name][group] += 1
        if group == "pattern":
            scopes[name, scope, topics].append(line)
    write_tsv(out / "patterns.tsv", HEAD, (r for r in rows if r[4] == "pattern"))
    write_tsv(out / "functions.tsv", ["path", "scope", "topics", "pattern_lines"],
              ([name, scope, topics, ",".join(map(str, sorted(set(lines))))]
               for (name, scope, topics), lines in scopes.items()))
    doc = ["# Указатель по модулям", "",
           "[Связи словарей с операциями](vocabulary-flow.tsv) · [Объявления и ссылки](vocabulary.tsv) · [Функции и строки](functions.tsv) · [Прямые кандидаты](patterns.tsv) · "
           "[Все операции](sites.tsv) · [Сборка текста](text-joins.tsv) · [Привязка функций к спецификации](routes.tsv)", "",
           "Числа обозначают операции. Одна строка может содержать несколько операций. "
           "Привязка к теме указывает, что проверять в функции. "
           "Отсутствие темы означает, что требуется разбор.", "",
           "| Файл | Шаблоны | Косвенные | Контекст | Темы функций |",
           "|---|---:|---:|---:|---|"]
    topics_by_file = defaultdict(set)
    for name, _, _, topics in links:
        topics_by_file[name].update(topics.split(","))
    for name in files:
        counts = summary[name]
        topics = ", ".join(sorted(topics_by_file[name])) or "—"
        doc.append(f"| {name} | {counts['pattern']} | {counts['indirect']} | {counts['context']} | {topics} |")
    (out / "INDEX.md").write_text("\n".join(doc) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kg-dir", type=Path)
    parser.add_argument("--kg-routes", type=Path)
    parser.add_argument("--previous", type=Path, help="Previous directory for this project")
    args = parser.parse_args()
    spec = read_yaml(SPEC)
    validate(spec)
    if bool(args.kg_dir) != bool(args.kg_routes):
        parser.error("--kg-dir and --kg-routes must be used together")
    if args.kg_dir:
        root, sources = args.kg_dir.resolve(), ["tools", "validate.py"]
        topics = read_yaml(args.kg_routes)["topics"]
        if not set(topics) <= spec["topics"].keys():
            raise ValueError("unknown companion topic")
        routes = routes_for(topics, "")
    else:
        root, sources = ROOT, ["hyparena", "configs", "scripts"]
        routes = routes_for(spec["topics"], "hyparena/")
    flows, joins = [], []
    files, rows, links, vocabulary = scan_tree(root, sources, routes, flows=flows, joins=joins)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.previous:
        if args.previous.resolve() == args.out.resolve():
            parser.error("keep previous results separate")
        with (args.previous / "sites.tsv").open(encoding="utf-8", newline="") as f:
            old = {r[0]: r for r in list(csv.reader(f, delimiter="\t"))[1:]}
        current = {r[0]: r for r in rows}
        delta = []
        for key in sorted(old.keys() | current.keys()):
            if key not in old:
                delta.append(["added", *current[key]])
            elif key not in current:
                delta.append(["removed", *old[key]])
            elif old[key][6] != current[key][6]:
                delta.append(["rerouted", *current[key]])
        write_tsv(args.out / "changes.tsv", ["change", *HEAD], delta)
        before = json.loads((args.previous / "manifest.json").read_text())
        if before["summary"]["project"] != ("longevity-kg" if args.kg_dir else "hyp-arena"):
            raise ValueError("previous inventory belongs to another project")
        old_files = before["files"]
        write_tsv(args.out / "changed-files.tsv", ["path", "before", "after"],
                  ([p, old_files.get(p, {}).get("sha256", "-"), files.get(p, {}).get("sha256", "-")]
                   for p in sorted(old_files.keys() | files.keys())
                   if old_files.get(p, {}).get("sha256") != files.get(p, {}).get("sha256")))
    write_tsv(args.out / "text-joins.tsv", text_joins.HEADER, sorted(joins, key=lambda row: row[1:4]))
    write_tsv(args.out / "sites.tsv", HEAD, rows)
    write_tsv(args.out / "vocabulary-flow.tsv", [*HEAD[:7], "symbol", "definition_line", "route"], sorted(flows))
    write_tsv(args.out / "routes.tsv", ["path", "line", "function", "topics"], links)
    write_tsv(args.out / "vocabulary.tsv",
              ["symbol", "definition", "start", "end", "used_in", "line", "scope"], vocabulary)
    write_index(args.out, files, rows, links)
    summary = dict(join_candidates=len(joins), joins_with_consumers=sum(row[-1] != "-" for row in joins),
                   vocabulary_paths=len(flows), vocabulary_sites=len({r[0] for r in flows}),
                   project="longevity-kg" if args.kg_dir else "hyp-arena", files=len(files),
                   selectors=len(links), layers=Counter(r[4] for r in rows),
                   operations=Counter(r[5] for r in rows), routed=Counter(r[4] for r in rows if r[6] != "-"))
    (args.out / "manifest.json").write_text(json.dumps(dict(summary=summary, files=files),
                                                      indent=2, sort_keys=True) + "\n")
    print(summary)


if __name__ == "__main__":
    main()
