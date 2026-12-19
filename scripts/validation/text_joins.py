"""Static inventory of possible text assembly, with conservative local consumers."""
import ast
from collections import Counter, defaultdict
from hashlib import sha256
import json

HEADER = ["key", "path", "line", "column", "scope", "kind", "consumers"]
SCOPES = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
TRANSFORMS = {"casefold", "lower", "upper", "strip", "lstrip", "rstrip", "replace", "removeprefix", "removesuffix"}
REGEX = {"search", "findall", "match", "fullmatch", "finditer", "split", "sub", "subn"}
SUBSTRING = {"find", "rfind", "startswith", "endswith", "index", "rindex", "count", "partition", "rpartition"}


def kind(node):
    if isinstance(node, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) for v in node.values):
        return "fstring"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in {"join", "format", "format_map"}:
            return node.func.attr
    if isinstance(node, (ast.BinOp, ast.AugAssign)):
        left = node.left if isinstance(node, ast.BinOp) else node.target
        right = node.right if isinstance(node, ast.BinOp) else node.value
        known = any(isinstance(n, ast.JoinedStr) or (isinstance(n, ast.Constant) and isinstance(n.value, str))
                    for n in (left, right))
        if isinstance(node.op, (ast.Add, ast.Mod)):
            op = "add" if isinstance(node.op, ast.Add) else "percent"
            if isinstance(node, ast.AugAssign):
                op += "_assign"
            return op if known else op + "_uncertain"


def inventory(source, path):
    """Emit every construction, including unresolved arithmetic and output formatting."""
    instances = Counter()

    def scan(scope, prefix):
        nodes, inner = [], []
        writes, defs = Counter(), {}

        def visit(n):
            if isinstance(n, SCOPES):
                inner.append(n)
                if hasattr(n, "name"):
                    writes[n.name] += 1
                return
            nodes.append(n)
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                writes[n.id] += 1
            if isinstance(n, ast.arg):
                writes[n.arg] += 1
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                    if isinstance(t, ast.Name) and n.value is not None:
                        defs[t.id] = n.value
            for child in ast.iter_child_nodes(n):
                visit(child)

        for child in ast.iter_child_nodes(scope):
            visit(child)
        sites = {n: k for n in nodes if (k := kind(n))}
        used = defaultdict(set)

        def origins(n, bindings, seen):
            if n is None or n in seen or isinstance(n, SCOPES):
                return set()
            seen = seen | {n}
            hits = {n} if n in sites else set()
            if isinstance(n, ast.Name):
                if n.id in bindings:
                    return bindings[n.id]
                value = defs.get(n.id)
                if (writes[n.id] == 1 and value is not None and
                        (value.end_lineno, value.end_col_offset) <= (n.lineno, n.col_offset)):
                    return origins(value, bindings, seen)
            if isinstance(n, ast.Call) and n not in sites:
                if isinstance(n.func, ast.Attribute) and n.func.attr in TRANSFORMS:
                    return origins(n.func.value, bindings, seen)
                if isinstance(n.func, ast.Name) and n.func.id == "str" and n.args:
                    return origins(n.args[0], bindings, seen)
                return hits
            if isinstance(n, ast.IfExp):
                return origins(n.body, bindings, seen) | origins(n.orelse, bindings, seen)
            if isinstance(n, ast.Subscript):
                return origins(n.value, bindings, seen)
            if n in sites or isinstance(n, (ast.BoolOp, ast.FormattedValue, ast.Attribute, ast.Tuple, ast.List)):
                for child in ast.iter_child_nodes(n):
                    hits.update(origins(child, bindings, seen))
            return hits

        def walk(n, bindings):
            if isinstance(n, SCOPES):
                return
            if isinstance(n, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
                bindings = bindings.copy()
                for gen in n.generators:
                    walk(gen.iter, bindings)
                    sources = origins(gen.iter, bindings, set())
                    for var in ast.walk(gen.target):
                        if isinstance(var, ast.Name):
                            bindings[var.id] = sources
                    for test in gen.ifs:
                        walk(test, bindings)
                for child in ([n.key, n.value] if isinstance(n, ast.DictComp) else [n.elt]):
                    walk(child, bindings)
                return

            def mark(expr, op):
                for site in origins(expr, bindings, set()):
                    used[site].add(f"{op}@{n.lineno}")

            if isinstance(n, ast.Compare):
                lhs = n.left
                for op, rhs in zip(n.ops, n.comparators):
                    if isinstance(op, (ast.In, ast.NotIn)):
                        mark(rhs, "membership")
                    elif isinstance(op, (ast.Eq, ast.NotEq)):
                        mark(lhs, "equality")
                        mark(rhs, "equality")
                    lhs = rhs
            if isinstance(n, ast.Call):
                fn = n.func
                name = getattr(fn, "attr", getattr(fn, "id", ""))
                if name in REGEX:
                    module = isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id in {"re", "regex"}
                    pos = int(module) + int(name in ("sub", "subn"))
                    if module and n.args:
                        mark(n.args[0], "pattern")
                    if len(n.args) > pos:
                        mark(n.args[pos], name if module else "possible_" + name)
                    for kw in n.keywords:
                        if kw.arg in ("pattern", "string"):
                            mark(kw.value, "pattern" if kw.arg == "pattern" else name)
                    if name == "split" and isinstance(fn, ast.Attribute) and not module:
                        mark(fn.value, "split")
                if isinstance(fn, ast.Attribute) and name in SUBSTRING:
                    mark(fn.value, name)
            for child in ast.iter_child_nodes(n):
                walk(child, bindings)

        for child in ast.iter_child_nodes(scope):
            walk(child, {})
        label = ".".join(prefix) or "<module>"
        for node, op in sites.items():
            raw = json.dumps([path, label, op, ast.dump(node)])
            key = sha256(raw.encode()).hexdigest()[:24]
            instances[key] += 1
            yield [f"{key}-{instances[key]}", path, node.lineno, node.col_offset, label, op,
                   ",".join(sorted(used[node])) or "-"]
        for child in inner:
            yield from scan(child, (*prefix, getattr(child, "name", "<lambda>")))

    yield from scan(ast.parse(source), ())
