from scripts.validation import claim_grid as G


def test_expected_rules():
    assert G.expected("exact", "same", "same_positive", "match", "unstated", "finding")[0] == "direct_support"
    assert G.expected("synonym", "same", "same_negative", "null", "same", "finding")[0] == "direct_contradiction"
    assert G.expected("exact", "other", "same_positive", "match", "unstated", "finding")[0] == "related"
    assert G.expected("exact", "same", "same_positive", "match", "other", "finding")[0] == "related"
    assert G.expected("analog", "same", "same_positive", "match", "unstated", "finding")[0] == "related"
    assert G.expected("unrelated", "same", "other", "null", "unstated", "finding")[0] == "irrelevant"
    assert "direct_support" in G.expected("exact", "same", "same_positive", "match", "unstated", "background")[2]


def test_build_is_deterministic_and_unique():
    a, b = G.build(), G.build()
    assert a == b
    assert len({c["case_id"] for c in a}) == len(a)
    assert all(c["claim_text"].startswith(G.DRUG) for c in a)
    perfect = [{"case_id": c["case_id"], "relation_to_claim": c["expected_relation"]} for c in a]
    s = G.score(a, perfect)
    assert s["all=all"]["exact"] == 1.0 and s["all=all"]["forbidden"] == 0.0
