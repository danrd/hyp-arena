"""Intra-file candidates for vocabulary dependencies, without executing source.

Keep the existing site IDs. Follow syntactic aliases only, not control flow,
runtime mutations, arbitrary function results or inter-module calls.
"""
import ast
from collections import Counter

_COLLECTION = (ast.Dict, ast.List, ast.Set, ast.Tuple)
_VIEWS = {"items", "keys", "values", "get"}
_TESTS = {"startswith", "endswith", "find", "rfind", "count", "index", "partition", "split"}
_REGEX = {"search", "match", "fullmatch", "findall", "finditer", "split", "sub", "subn", "compile"}


def _strings(node):
    if isinstance(node, _COLLECTION):
        return any(isinstance(n, ast.Constant) and isinstance(n.value, str) for n in ast.walk(node))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("set", "frozenset"):
        return len(node.args) == 1 and _strings(node.args[0])
    return False


def _direct_nodes(scope):
    """Find bindings in one lexical scope, excluding loop variables of comprehensions."""
    children = list(ast.iter_child_nodes(scope))
    while children:
        node = children.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                                 ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            children.extend(ast.iter_child_nodes(node))


def _bindings(scope):
    writes = Counter()
    for node in _direct_nodes(scope):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            writes[node.id] += 1
        elif isinstance(node, ast.arg):
            writes[node.arg] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            writes[node.name] += 1
        elif isinstance(node, ast.alias):
            writes[node.asname or node.name.split(".")[0]] += 1
    return writes


class _Visitor(ast.NodeVisitor):
    def __init__(self, tree):
        self.scope = ()
        self.names = {}
        self.writes = _bindings(tree)
        self.hits = {}

    def origin(self, node):
        if isinstance(node, ast.Name):
            return self.names.get(node.id, set())
        if isinstance(node, ast.Subscript):
            return self.origin(node.value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in _VIEWS:
                return self.origin(node.func.value)
            if node.func.attr == "escape" and node.args:
                return self.origin(node.args[0])
        if isinstance(node, (ast.BinOp, ast.JoinedStr, ast.FormattedValue, ast.Tuple, ast.List)):
            return set().union(*(self.origin(c) for c in ast.iter_child_nodes(node)))
        return set()

    def bind(self, target, origins, *, temporary=False):
        if isinstance(target, ast.Name):
            if not temporary and self.writes[target.id] != 1:
                self.names.pop(target.id, None)
                return
            self.names[target.id] = origins
        elif isinstance(target, (ast.Tuple, ast.List)):
            for i, child in enumerate(target.elts):
                self.bind(child, self.step(origins, f"[{i}]"), temporary=temporary)

    @staticmethod
    def step(origins, label):
        return {(name, line, route + "/" + label) for name, line, route in origins}

    def definition(self, target, value):
        if isinstance(target, ast.Name) and _strings(value):
            symbol = ".".join((*self.scope, target.id))
            self.bind(target, {(symbol, target.lineno, "literal")})
        elif (isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List))
              and len(target.elts) == len(value.elts)):
            for left, right in zip(target.elts, value.elts):
                self.definition(left, right)
        else:
            self.bind(target, self.step(self.origin(value), "assign"))

    def visit_Assign(self, node):
        self.visit(node.value)
        for target in node.targets:
            self.visit(target)
            self.definition(target, node.value)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit(node.value)
            self.definition(node.target, node.value)

    def visit_FunctionDef(self, node):
        old = self.names, self.writes, self.scope
        self.writes = _bindings(node)
        self.names = {k: v for k, v in self.names.items() if k not in self.writes}
        self.scope += (getattr(node, "name", "<lambda>"),)
        if isinstance(node, ast.Lambda):
            self.visit(node.body)
        else:
            for child in node.body:
                self.visit(child)
        self.names, self.writes, self.scope = old

    visit_AsyncFunctionDef = visit_ClassDef = visit_Lambda = visit_FunctionDef

    def loop(self, target, iterable, temporary):
        self.visit(iterable)
        step = "iterate"
        if isinstance(iterable, ast.Call) and isinstance(iterable.func, ast.Attribute):
            step = iterable.func.attr
        self.bind(target, self.step(self.origin(iterable), step), temporary=temporary)

    def visit_For(self, node):
        saved = self.names.copy()
        self.loop(node.target, node.iter, False)
        for child in node.body:
            self.visit(child)
        self.names = saved
        for child in node.orelse:
            self.visit(child)

    def visit_ListComp(self, node):
        saved = self.names.copy()
        for gen in node.generators:
            self.loop(gen.target, gen.iter, True)
            for test in gen.ifs:
                self.visit(test)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self.names = saved

    visit_GeneratorExp = visit_SetComp = visit_DictComp = visit_ListComp

    def record(self, node, value, label):
        if origins := self.origin(value):
            self.hits.setdefault(node, set()).update(self.step(origins, label))

    def visit_Compare(self, node):
        left = node.left
        for op, right in zip(node.ops, node.comparators):
            if isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)):
                self.record(node, left, "left")
                self.record(node, right, "right")
            left = right
        self.generic_visit(node)

    def visit_Subscript(self, node):
        if isinstance(node.ctx, ast.Load) and not isinstance(node.slice, ast.Slice):
            self.record(node, node.value, "index")
        self.generic_visit(node)

    def visit_Call(self, node):
        f = node.func
        if isinstance(f, ast.Attribute):
            if f.attr == "get":
                self.record(node, f.value, "get")
            if node.args and (f.attr in _TESTS or f.attr in _REGEX):
                self.record(node, node.args[0], "argument")
        self.generic_visit(node)


def trace(tree):
    visitor = _Visitor(tree)
    visitor.visit(tree)
    return visitor.hits
