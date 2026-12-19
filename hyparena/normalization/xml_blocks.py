"""Conservative whole-block check on one already parsed JATS fragment, for audit only."""
from hashlib import sha256

from hyparena.tools.jats import norm

# Deliberately narrow: a line break, a reference or a superscript can change a reading.
_INLINE = {"italic", "bold", "underline", "monospace"}
_CONTAINERS = {"tr": {"th", "td"}, "caption": {"title", "p"}, "th": {"p"}, "td": {"p"}}
_BLOCKS = {"p", "title", "th", "td", "caption"}


def _blocks(node, path):
    children = list(node)
    allowed = _CONTAINERS.get(node.tag, set())
    if children and all(child.tag in allowed for child in children):
        if norm(node.text) or any(norm(child.tail) for child in children):
            raise ValueError("unassigned text outside block")
        for i, child in enumerate(children):
            yield from _blocks(child, [*path, i])
        return
    if node.tag not in _BLOCKS or any(el is not node and el.tag not in _INLINE for el in node.iter()):
        raise ValueError("unsupported block or markup")
    # itertext includes inline tails and excludes the tail of the block itself.
    text = norm("".join(node.itertext()))
    if text:
        yield path, text


def audit(node, quote):
    """Paths are zero-based child indices relative to node. Never infer a table relation."""
    if not isinstance(quote, str) or not norm(quote):
        return dict(status="missing", matches=[])
    try:
        blocks = list(_blocks(node, []))
    except ValueError:
        return dict(status="unsupported", matches=[])
    matches = [dict(path=path, sha256=sha256(text.encode()).hexdigest())
               for path, text in blocks if text == norm(quote)]
    return dict(status="ambiguous" if len(matches) > 1 else "exact" if matches else "missing", matches=matches)
