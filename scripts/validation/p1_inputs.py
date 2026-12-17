"""Generate development inputs without importing or calling the system under test."""
import hashlib
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "specs/whole-system/normalization-p1-2026-12-17.yaml"
LOCK = SPEC.with_suffix(".lock.json")
PROTOCOL = ROOT / "specs/whole-system/normalization-benchmark-2026-12-17.yaml"


def clean(text):
    return text.replace("[", "").replace("]", "")


def edit(text, swap):
    m = re.fullmatch(r"([^\[\]]*)\[([^\[\]]+)\]([^\[\]]*)", text)
    if not m:
        if clean(text) != text:
            raise ValueError(text)
        return None
    prefix, word, suffix = m.groups()
    if not word.isalpha():
        raise ValueError(word)
    if swap:
        i = next((i for i in range(1, len(word)-2) if word[i] != word[i+1]), None)
        if i is None:
            return None
        new = word[:i] + word[i+1] + word[i] + word[i+2:]
    else:
        new = word[1:]
    return prefix + new + suffix


def build(spec, protocol):
    pilot = protocol["pilot"]["P1"]
    if set(spec["families"]) != set(pilot["families"]) or spec["families"].keys() != spec["probes"].keys():
        raise ValueError("incomplete family coverage")
    langs = pilot["languages"]
    for family, case in spec["families"].items():
        positive, negative = case["expected"]
        if positive == negative or not protocol["minimal_change"][family]["protected"]:
            raise ValueError(family)
        for lang in langs:
            anchor, alias, restatement, contrast = case[lang]
            source = clean(anchor)
            translation = clean(case["en" if lang != "en" else "ru"][0])
            variants = [alias, "\u00a0" + source + " ", translation, restatement,
                        edit(anchor, False), edit(anchor, True), clean(contrast), edit(contrast, False)]
            for variant, target in zip(pilot["per_anchor_variants"], variants, strict=True):
                control = variant in {"contrast", "contrast_with_typo"}
                if control and source == target:
                    raise ValueError("collapsed contrast")
                if target is None:
                    skip = "no_editable_token"
                elif "typo" in variant and set(re.findall(r"\w+", target.casefold())).intersection(
                        spec["possible_collisions"][lang]):
                    skip = "possible_real_word"
                elif source == target:
                    skip = "identical_surface"
                else:
                    skip = None
                # A translation is tested in the language of the variant.
                left, right = (target, source) if variant == "translation" else (source, target)
                yield dict(family=family, lang=lang, field=case["field"], variant=variant,
                           probe=spec["probes"][family], left=left, right=right,
                           relation="distinct" if control else "same", skip=skip,
                           expected=[positive, negative if control else positive])
    for relation in ("reject", "conflict"):
        for name, (left, right) in protocol["guards"][relation].items():
            registry = name in {"invalid_digit", "mixed_script"}
            yield dict(family=name, lang="shared", field="guard", variant=relation,
                       probe="registry" if registry else "unavailable", left=left, right=right,
                       relation=relation, skip=None, expected=[left, None if registry else relation])
    for lang in langs:
        a, b = spec["collisions"][lang]
        yield dict(family="collision", lang=lang, field="literal", variant="collision",
                   probe="unavailable", left=a, right=b, relation="collision", skip=None, expected=[a, b])
        yield dict(family="prose_swap", lang=lang, field="diagnostics", variant="prose_swap",
                   probe="background", left="", right=spec["prose_swap"][lang],
                   relation="same", skip=None, expected=None)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs():
    spec = yaml.safe_load(SPEC.read_bytes())
    rows = list(build(spec, yaml.safe_load(PROTOCOL.read_bytes())))
    hashes = {p.name: digest(p.read_bytes()) for p in (SPEC, PROTOCOL, Path(__file__))}
    hashes["expanded"] = digest(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode())
    return spec, rows, hashes


def verified():
    spec, rows, hashes = inputs()
    if hashes != json.loads(LOCK.read_bytes()):
        raise ValueError("frozen input mismatch")
    return spec, rows, hashes
