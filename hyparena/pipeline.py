"""The method end to end: texts → card → search and reading → records → the rules of the config's method (`method: v3` in
the working configs; v2 kept for old runs) → indicators → aggregation under each preference profile.

    ALLOW_PAID=1 python -m hyparena.pipeline --paste hypotheses.txt --writer openai --out runs/v2.json
    python -m hyparena.pipeline --paste hypotheses.txt --fake --out runs/v2.json        # no model calls
    ... --expert expert.yaml      # expert layer (card spec 7a): sources, opinions, pairwise choices, own hypotheses"""
from __future__ import annotations

import argparse
import json
import re
import time

import yaml
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from hyparena import METHOD_V4_VERSION, METHOD_V5_VERSION, METHOD_VERSION
from hyparena.scoring.aspid import InfeasiblePreferences, load_profiles
from hyparena.reports import diagnostics, diversity
from hyparena.alternatives import alternatives
from hyparena.card import entities
from hyparena.novelty import proximity
from hyparena.scoring import expert as ex
from hyparena.scoring import indicators as ind
from hyparena.card.models import HypothesisCard, Verification
from hyparena.card.normalizer import normalize, normalize_union
from hyparena.card.lifespan import late_start
from hyparena.rank import rank
from hyparena.scoring.rules import STRAIN_ANALOG, add_disease_analogs, add_strain_analogs, admit, finalize
from hyparena.reading.verifier import verify
from hyparena.llm.fake import FakeLLMClient
from hyparena.llm.providers import DEFAULT_CONFIG, GuardedClient, build_client, load_config


def _client(config: str, fake: bool, max_calls: int):
    if fake:
        fams = [s.family for s in load_config(config).models if s.enabled]
        return GuardedClient(FakeLLMClient(0), rpm=0, max_calls=max_calls), fams
    client, pool, _ = build_client(config, max_calls=max_calls)
    return client, [j.family for j in pool]


def _record_indicator_set(res: dict) -> None:
    """A recomputed result carries the indicator set it was computed with (saved runs list their own)."""
    res["meta"]["indicators"] = [{"id": s.id, "kind": s.kind, "levels": list(s.levels), "bounds": list(s.bounds), "note": s.note}
                                 for s in ind.INDICATORS]
    res["meta"]["indicator_set"] = {"sha256": ind.set_hash(ind.INDICATORS, load_profiles()), "ids": [s.id for s in ind.INDICATORS]}


def reapply_rules(res: dict, K: int = 10000, k_top: int = 3, new_rules: bool = True, ex_restore: Optional[dict] = None) -> dict:
    """A saved v2 result with the rules applied again, without model calls and without touching the sources: the
    records, the cards and the saved `extra` stay as they were; `sex_scope` is read from the hypothesis text, the
    protocol strata are marked, statuses, profiles, indicators and the ranking are recomputed. `new_rules=False`
    leaves out the scope and the strata: it reproduces a run made before them (a check of this function)."""
    import copy
    from hyparena.card import contexts
    from hyparena.scoring.rules import mark_strata, set_sex_scope
    from hyparena.tools import pubmed
    res = copy.deepcopy(res)
    ex_restore = ex_restore or {}
    triples = []
    for x in res["items"]:
        if not x.get("verification"):
            continue
        card = HypothesisCard.model_validate(x["card"])
        ver = Verification.model_validate(x["verification"])
        if new_rules:
            set_sex_scope(card, x["text"])
            for cv in ver.claims:
                mark_strata(cv.evidence + cv.counterevidence)
                for r in cv.evidence + cv.counterevidence:      # the context labels again, abstracts from the cache
                    pm = r.record_id.replace("PMID:", "") if r.record_id.startswith("PMID:") else ""
                    f = pubmed.CACHE / f"{pm}.json"
                    a = json.loads(f.read_text()) if pm and f.exists() else {}
                    contexts.flag(r, (a.get("title", "") + " " + a.get("abstract", "")).strip(), r.strain if r.source != "PubMed" else "")
            ver = add_disease_analogs(card, ver, ex_restore.get(card.id, frozenset()))
        ver = finalize(card, ver)
        x["card"], x["verification"] = card.model_dump(by_alias=True), ver.model_dump(by_alias=True)
        triples.append((card, ver, x.get("extra") or {}))
    ranking = rank(triples, K=K, k_top=k_top) if triples else None
    for x in res["items"]:
        if not x.get("verification") or ranking is None:
            continue
        cid = x["card"]["id"]
        x["outcome"] = ("filtered" if cid in ranking.filtered else "known_result" if cid in ranking.known_results else "ranked")
        x["indicators"] = ranking.values.get(cid)
    view = lambda r: {"order": r.order, "expected": r.expected, "std": r.std, "quantiles": r.quantiles,
                      "p_topk": r.p_topk, "p_best": r.p_best, "pairwise": r.pairwise,
                      "rank_acceptability": r.rank_acceptability, "central_weights": r.central_weights,
                      "confidence": r.confidence, "meta": r.meta}
    res["ranking"] = {n: view(r) for n, r in ranking.by_profile.items()} if ranking else {}
    res["robust"] = ranking.robust if ranking else []
    res["filtered"] = ranking.filtered if ranking else {}
    res["known_results"] = ranking.known_results if ranking else []
    res.update(unranked_lists(res["items"]))
    res["meta"]["reapplied"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "new_rules": new_rules}
    _record_indicator_set(res)
    res["top_distinct"] = diversity.top_distinct(res)
    res["meta"]["diagnostics"] = diagnostics.pool_diagnostics(res["items"], res["ranking"], [i["id"] for i in res["meta"]["indicators"]])
    return res


def _extra(card: HypothesisCard, as_of: Optional[str] = None) -> dict:
    """Values from other components: human safety data of the interventions (ChEMBL phase and first approval,
    ClinicalTrials.gov as of T) for path_to_human; late_start from the age at start and the median table."""
    out = {}
    safety = entities.human_safety(card, as_of)
    if safety is not None:
        out["human_safety"] = safety
    start = late_start(card)
    if start is not None:
        out["late_start"] = list(start) if isinstance(start, tuple) else start
    return out


PIPELINE_POLICIES = ("legacy", "v62_candidate")


def _resolve_policy(cfg: dict, override: Optional[str]) -> str:
    configured = cfg.get("policy_id", "legacy")
    if configured not in PIPELINE_POLICIES:
        raise ValueError(f"Unsupported pipeline policy_id: {configured!r}")
    selected = configured if override is None else override
    if selected not in PIPELINE_POLICIES:
        raise ValueError(f"Unsupported pipeline policy_id: {selected!r}")
    if selected == "v62_candidate" and cfg.get("method") != "v5":
        raise ValueError("v62_candidate requires method: v5")
    return selected


def run(texts: list[str], writer: str = "unknown", config: str = "configs/runs/v2.yaml", fake: bool = False,
        as_of: Optional[str] = None, K: int = 10000, k_top: int = 3, max_calls: int = 400, workers: int = 4,
        normalizer_family: str = "google", on_stage=lambda msg: None, expert=None,
        verifiers: Optional[list[str]] = None, cards: Optional[list[Optional[dict]]] = None,
        check_alternatives: bool = True, dedup: bool = True, informativeness: bool = False,
        spec: Optional[str] = None, llm_client: Optional[GuardedClient] = None,
        policy_id: Optional[str] = None) -> dict:
    """`policy_id` overrides the YAML setting. Only method v5 supports the opt-in v62_candidate.
    `spec`: a committed file in specs/ fixed before the run (hyparena/prespec.py); its hash goes into the meta, and a
    parameter that differs from the spec stops the run. `expert`: path to an expert file (hyparena/scoring/expert.py) or an ExpertLayer. `verifiers`: the families
    that verify (default: every family of the config). `cards`: declared cards from an earlier run, one per
    text (None where normalization failed); the normalizer is then skipped, so a change of the verifier is
    compared on the same cards. `check_alternatives`: one call per gate-passing hypothesis over the abstracts
    already read, and a dedicated search per open alternative for P(top-k) >= 0.5 (spec 8c). `dedup`: a card
    that duplicates an earlier one (spec 8b) is not verified and gets the outcome `duplicate`.
    `llm_client`: optional preconfigured client with the same `max_calls` and explicitly selected verifier families."""
    from hyparena import prespec
    cfg_extra = yaml.safe_load(Path(config).read_text()) or {}
    policy_id = _resolve_policy(cfg_extra, policy_id)
    if policy_id == "v62_candidate":
        from hyparena.scoring import v62_candidate
        iset = ind.set_hash(v62_candidate.candidate_indicators(), v62_candidate.candidate_profiles())
    else:
        iset = ind.set_hash(ind.INDICATORS, load_profiles())
    spec_entry = prespec.begin(spec, {"as_of": as_of, "K": K, "k_top": k_top, "max_calls": max_calls,
                                      "indicators_sha256": iset, "policy_id": policy_id}) if spec else None
    started = time.time()
    layer = expert if isinstance(expert, ex.ExpertLayer) else ex.load(expert)
    origins = ["external"] * len(texts) + ["expert"] * len(layer.hypotheses)
    texts = list(texts) + list(layer.hypotheses)
    if llm_client is None:
        client, families = _client(config, fake, max_calls)
    else:
        if fake or not verifiers or llm_client.max_calls != max_calls:
            raise ValueError("custom client requires explicit verifiers, the run's call cap, and fake=False")
        client, families = llm_client, list(dict.fromkeys([normalizer_family, *verifiers]))
    sources = None
    source_http = None
    if cfg_extra.get("external_sources") and not fake:
        from httpx import Client
        from hyparena.tools.external_sources import ExternalSources
        from hyparena.tools.source_cache import SourceCache

        source_http = Client(timeout=8, follow_redirects=True)
        source_root = Path(__file__).resolve().parents[1] / "data" / "cache" / "sources"
        sources = ExternalSources(SourceCache(source_root, source_http), as_of)
    know = None
    if (cfg_know := cfg_extra.get("knowledge")) and not fake:          # hyparena/search/knowledge.py: date and data release are pinned here
        from hyparena.search.knowledge import Knowledge
        if cfg_know.get("tier0") and sources is None:
            raise ValueError("knowledge.tier0 needs external_sources: true")
        know = Knowledge(as_of, cfg_know.get("release"))
        if cfg_know.get("tier0"):
            sources.tier0_leads = know.tier0_leads
    search_mode = cfg_extra.get("search", "keywords")                  # `search: model` in the config
    if cfg_extra.get("full_text") == "pmc":                            # sources experiment arm B: read PMC full texts where allowed
        search_mode += "+fulltext"
    method = cfg_extra.get("method", "v2")                              # `method: v3`, `v4`, or `v5`
    v3_like = method in ("v3", "v4", "v5")
    v4_or_v5 = method in ("v4", "v5")
    if v4_or_v5:
        search_mode = cfg_extra.get("search", "two_stage") + ("+fulltext" if cfg_extra.get("full_text") == "pmc" else "")
        if cards is None:
            from hyparena.card.normalizer import strip_inline_citations
            texts = [strip_inline_citations(t) for t in texts]
    if fake and search_mode.replace("+fulltext", "") in ("unified_medcpt", "filtered_medcpt"):
        search_mode = "filtered" + ("+fulltext" if search_mode.endswith("+fulltext") else "")
    medcpt_top_k = int(cfg_extra.get("medcpt_top_k") or 45)
    norm_version = cfg_extra.get("normalize_version") or (
        "v20" if method == "v5" else ("v19" if method == "v4" else ("v7" if method == "v3" else None))
    )
    # method v2 layers that v3/v4/v5 do not score (mouse probes, the checklist alternatives and their checks): off under v3/v4/v5
    # unless the config asks (`legacy_v2_checks: true`); user decision 2026-11-11, H49 walkthrough
    legacy = bool(cfg_extra.get("legacy_v2_checks", not v3_like))
    norm_runs = int(cfg_extra.get("normalize_runs", 1))               # v3.9: 2 = union of two parses (user decision 2026-11-11)
    verify_version = cfg_extra.get("verify_version") or (
        "v24" if method == "v5" else ("v23" if method == "v4" else ("v6" if method == "v3" else ""))
    )
    proposal_version = cfg_extra.get("propose_alternatives_version", "v4" if v4_or_v5 else "v1")
    impl_version = cfg_extra.get("implementation_version", "v2" if v4_or_v5 else "v1")
    novelty_version = cfg_extra.get("novelty_version", "v6_rel_pm" if method == "v5" else "v34")
    from hyparena.reading import verifier as _verifier
    _prev_read_batch = _verifier.READ_BATCH
    _verifier.READ_BATCH = int(cfg_extra.get("read_batch") or 0)          # papers per reader call (`read_batch`; 0 = all at once)
    cross_link = bool(cfg_extra.get("cross_link"))                      # claims also read the other searches' papers (hyparena/reading/cross_link.py)
    from hyparena.scoring import rules as _rules
    _prev_graded_context = _rules.GRADED_CONTEXT
    _rules.GRADED_CONTEXT = cfg_extra.get("admission") == "graded"     # `admission: graded` in the config
    try:
        result = _run_body(
            texts=texts, origins=origins, cards=cards, families=families, writer=writer, verifiers=verifiers,
            normalizer_family=normalizer_family, client=client, config=config, cfg_extra=cfg_extra,
            search_mode=search_mode, method=method, policy_id=policy_id, v3_like=v3_like, v4_or_v5=v4_or_v5, medcpt_top_k=medcpt_top_k,
            norm_version=norm_version, legacy=legacy, norm_runs=norm_runs, verify_version=verify_version,
            proposal_version=proposal_version, impl_version=impl_version, novelty_version=novelty_version,
            cross_link=cross_link, sources=sources, source_http=source_http, layer=layer, as_of=as_of,
            fake=fake, K=K, k_top=k_top, dedup=dedup, check_alternatives=check_alternatives,
            informativeness=informativeness, workers=workers, started=started, spec_entry=spec_entry,
            iset=iset, on_stage=on_stage,
        )
        if know is not None:                                            # after the ranking: nothing here can move a score
            from hyparena.search import knowledge as _kn
            if cfg_know.get("shadow"):
                result["knowledge_shadow"] = _kn.shadow(result, know)
            result["meta"]["knowledge"] = {**know.meta(), "tier0": bool(cfg_know.get("tier0")),
                                           **({"shadow": _kn.summary(result["knowledge_shadow"])} if cfg_know.get("shadow") else {})}
        return result
    finally:
        if know is not None:
            know.close()
        _verifier.READ_BATCH = _prev_read_batch
        _rules.GRADED_CONTEXT = _prev_graded_context


def _run_body(
    *, texts, origins, cards, families, writer, verifiers, normalizer_family, client, config, cfg_extra,
    search_mode, method, policy_id, v3_like, v4_or_v5, medcpt_top_k, norm_version, legacy, norm_runs, verify_version,
    proposal_version, impl_version, novelty_version, cross_link, sources, source_http, layer, as_of,
    fake, K, k_top, dedup, check_alternatives, informativeness, workers, started, spec_entry, iset, on_stage,
) -> dict:
    from hyparena.scoring import rules as _rules
    candidate = policy_id == "v62_candidate"
    if candidate:
        from dataclasses import asdict
        from hyparena.scoring import v62_candidate
        candidate_results = {}
        candidate_cfg = v62_candidate.SmoothConfig()
    log: list = []
    checker = next((f for f in (verifiers or families) if f != writer), (verifiers or families)[0])
    pool = ThreadPoolExecutor(max_workers=workers)
    items = []

    def one(idx_text):
        i, text = idx_text
        cid = f"H-{i:04d}"
        # the normalizer is a parser, not a judge: one strong family for every text (independence does not apply)
        norm_family = normalizer_family if normalizer_family in families else families[0]
        if cards is not None:
            saved = cards[i - 1]
            card = HypothesisCard.model_validate(saved) if saved else None
            problems = [] if card else ["no card in the earlier run"]
        else:
            if norm_runs > 1:                     # v3.9: the card is the union of independent parses (`normalize_runs`)
                card, problems, stability = normalize_union(client, norm_family, text, cid, log=log, runs=norm_runs,
                                                            version=norm_version)
                return {"id": cid, "text": text, "card": card, "problems": problems, "origin": origins[i - 1],
                        "card_stability": stability}
            card, problems = normalize(client, norm_family, text, cid, log=log, version=norm_version)
        return {"id": cid, "text": text, "card": card, "problems": problems, "origin": origins[i - 1]}

    items = list(pool.map(one, enumerate(texts, start=1)))
    on_stage(f"карточки: {sum(1 for x in items if x['card'])} из {len(items)}; вызовов: {client.calls}")
    triples = []
    for x in items:
        card = x["card"]
        if card is None:
            x["outcome"] = "normalization_failed"
            continue
        x["unresolved_compounds"] = entities.resolve_card(card)
        adm = admit(card)
        x["admission"] = adm
        if adm.decision != "accepted":
            x["outcome"] = adm.decision
        elif "unmapped_relation" in adm.flags:               # outcome still `other` after the re-parse (spec 5)
            x["outcome"] = "unparsed"
    # typed proximity among the admitted cards (spec 8b): duplicates are not verified twice, competitors become
    # alternatives of each other
    admitted = [x["card"] for x in items if "outcome" not in x]
    rels = proximity.relations(admitted, proximity.analog_keys, proximity.default_embedder())
    dup_of = proximity.duplicates(rels, [c.id for c in admitted]) if dedup else {}
    rivals = proximity.competitors(rels)
    by_card = {c.id: c for c in admitted}
    for x in items:
        if "outcome" not in x and x["card"].id in dup_of:
            x["outcome"], x["duplicate_of"] = "duplicate", dup_of[x["card"].id]
    for x in items:              # collapsed before АСПИД: only the original is ranked; repeats are metadata, not merit
        if x["card"] is not None:
            x["repeats"] = sum(1 for h in dup_of.values() if h == x["card"].id)
    for x in items:
        if "outcome" in x:
            continue
        card = x["card"]
        log_start = len(log)                                # this hypothesis's log entries, for the cross-link reading
        ver = verify(client, verifiers or families, writer, card, as_of=as_of, log=log, map_fn=pool.map, search=search_mode,
                     template_version=verify_version,
                     expert_sources=ex.sources(layer, card.id), fallback_families=families,
                     disease_restore=ex.restored_records(layer, card.id), probes=legacy, sources=sources,
                     medcpt_top_k=medcpt_top_k)
        ver.alternatives += alternatives.competitor_rows(
            [by_card[h] for h in rivals.get(card.id, []) if h not in dup_of])
        if v3_like:                                         # alternatives proposed over the abstracts read for this card
            from hyparena.alternatives.alternatives_v3 import GROUNDED_VERSION, propose
            from hyparena.tools import pubmed as _pm
            read = list(dict.fromkeys(ver.searched_pmids))
            card.proposed_alternatives = propose(
                client, checker, card, _pm.fetch(read), as_of, avoid=frozenset({writer}), log=log,
                version=proposal_version, registry_text=x["text"] if proposal_version in (GROUNDED_VERSION, "v4", "v5") else "",
            )
        x["verification"] = finalize(card, ver)
        if v3_like:                                         # v3/v4 rules: alternatives with support are checked like claims
            from hyparena.scoring import rules_v3
            from hyparena.card.models import Claim as _Claim
            from hyparena.reading.verifier import verify_claim as _vc
            alt_ver = {}
            for alt in card.proposed_alternatives:
                if not alt.support_pmids:
                    continue                                # no support: weighs nothing, no call
                from hyparena.search.search import ALTERNATIVE_NOTE
                ac = _Claim(id=alt.id, subject=alt.subject, relation=alt.relation, object=alt.object, qualifiers=alt.qualifiers,
                            role="premise", source_span="", note=ALTERNATIVE_NOTE)
                alt_ver[alt.id] = _vc(client, checker, frozenset({writer}), ac, card, as_of, log=log,
                                      expert_pmids=[(p, "proposed alternative support") for p in alt.support_pmids],
                                      search=search_mode, template_version=verify_version, sources=sources)
            if cross_link:                                  # 2026-11-15: an outcome or step also reads the alternatives' papers
                from hyparena.reading import cross_link as xl
                own_log = log[log_start:]
                searched = xl.searched_by_claim(own_log)
                xl_reranker = "medcpt" if search_mode.replace("+fulltext", "") in ("unified_medcpt", "filtered_medcpt") else "llm"
                cvs, x["cross_link"] = xl.cross_read(client, checker, frozenset({writer}), card, x["verification"].claims,
                                                     searched, as_of, verify_version, log=log, fallback=None,
                                                     queries={c: xl.queries_of(own_log, c) for c in searched}, sources=sources,
                                                     reranker=xl_reranker)
                x["verification"] = xl.refinalize(card, x["verification"], cvs)
            x["v3"] = rules_v3.evaluate(card, x["verification"].claims, alt_ver).as_dict()
            x["v3_alternatives"] = {k: v.model_dump(by_alias=True) for k, v in alt_ver.items()}
            if not fake:                                    # v3.13 / v4: earlier-link paper_outcomes + readiness check
                from hyparena.novelty import novelty_v34 as _nv
                from hyparena.reading import implementation as _impl, paper_outcomes as _po
                from hyparena.tools import pubmed as _pm
                need_po = _nv.novelty(card, x["verification"].claims) in ("new_link", "new_combination")
                need_impl = v4_or_v5 or _impl.is_non_drug(card)
                if need_po or need_impl:
                    pmids = list(dict.fromkeys(
                        rec.record_id.removeprefix("PMID:")
                        for cv in x["verification"].claims
                        for rec in cv.evidence + cv.counterevidence
                        if rec.record_id.removeprefix("PMID:").isdigit()
                    ))
                    fetched = _pm.fetch(pmids[:12]) if pmids else {}
                    vfam = (verifiers or families)[0] if (verifiers or families) else None
                    if need_po and fetched:
                        x["paper_outcomes"] = _po.extract(
                            client, card, x["verification"].claims, fetched,
                            avoid=frozenset({writer}), family=vfam, log=log,
                        )
                    if need_impl:
                        x["implementation_readiness"] = _impl.assess(
                            client, card, x["verification"].claims, fetched, x["text"],
                            avoid=frozenset({writer}), family=vfam, log=log, version=impl_version,
                        )
            if method == "v4":
                from hyparena.scoring import rules_v4
                x["v4"] = rules_v4.evaluate(
                    card, x["verification"].claims, alt_ver,
                    implementation=x.get("implementation_readiness"),
                    as_of=as_of or "", experiment_text=x["text"],
                ).as_dict()
            elif method == "v5":
                from hyparena.scoring import rules_v5
                if candidate:
                    # Keep retrieval and the implementation reader on their original inputs.
                    claims, alt_ver, positions = v62_candidate.ordered_verifications(
                        x["verification"].claims, alt_ver,
                    )
                    x["verification"] = x["verification"].model_copy(update={"claims": claims})
                    # The auxiliary profile lists conflicts in verification order too.
                    x["verification"].evidence_profile = _rules.evidence_profile(card, x["verification"])
                    x["v3_alternatives"] = {k: v.model_dump(by_alias=True) for k, v in alt_ver.items()}
                    x["v62_input_positions"] = positions
                else:
                    score = rules_v5.evaluate(
                        card, x["verification"].claims, alt_ver,
                        implementation=x.get("implementation_readiness"),
                        as_of=as_of or "", experiment_text=x["text"],
                    )
                    x["v5"] = score.as_dict()
        if sources is not None and hasattr(sources, "intervention_dossier"):
            dossier_trace: list[dict] = []
            try:
                dossier = sources.intervention_dossier(card, dossier_trace)
                dossier["provenance"] = dossier_trace
                x["external_dossier"] = dossier
            except Exception as exc:                      # noqa: BLE001 - external API trouble never fails a card
                x["external_dossier"] = {"status": "error", "error": str(exc), "provenance": dossier_trace}
        if method == "v5" and not fake and novelty_version and novelty_version != "v34":
            from hyparena.novelty import novelty_v52 as _nv52
            vfam = (verifiers or families)[0] if (verifiers or families) else None
            ct_info = (x.get("external_dossier") or {}).get("ctgov") or {}
            ct_posted = ct_info.get("posted_trials") or None
            ct_unposted = ct_info.get("unposted_trials") or None
            x["novelty_v52"] = _nv52.assess_novelty_v52(
                client,
                card,
                x["verification"].claims,
                alt_ver,
                claim_text=card.claim_plain,
                rationale_text="",
                as_of=as_of or "",
                family=vfam,
                avoid=frozenset({writer}),
                log=log,
                version=novelty_version,
                posted_trials=ct_posted,
                unposted_trials=ct_unposted,
                policy_id="v62a" if candidate else "legacy",
            )
        if v3_like and method == "v5" and candidate:
            from hyparena.scoring import rules_v5, smooth_v62
            nov_est = smooth_v62.novelty_estimate_from_v52(x.get("novelty_v52"), candidate_cfg)
            score = rules_v5.evaluate(
                card, x["verification"].claims, alt_ver,
                implementation=x.get("implementation_readiness"),
                as_of=as_of or "", experiment_text=x["text"],
                policy_id=policy_id, cfg=candidate_cfg,
                novelty_estimate=nov_est, include_sensitivity=True,
            )
            candidate_results[card.id] = score
            x["v62_candidate"] = score.as_dict()
        if check_alternatives and legacy and x["verification"].evidence_profile.gate == "pass":
            alternatives.check(client, checker, card, x["verification"], avoid=frozenset({writer}), log=log)
        x["extra"] = _extra(card, as_of)
        if informativeness and x["verification"].evidence_profile.gate == "pass":      # one call: alternatives the experiment discriminates
            from hyparena.alternatives.informativeness import discriminated
            info = discriminated(client, checker, x["text"], card, x["verification"], avoid=frozenset({writer}), log=log)
            if info is not None:
                x["extra"].update({"informativeness": info["n"], "informativeness_detail": info})
        triples.append((card, x["verification"], x["extra"]))
        on_stage(f"{card.id} проверена; вызовов: {client.calls}")
    pool.shutdown()
    if source_http is not None:
        source_http.close()
    view = lambda r: {"order": r.order, "expected": r.expected, "std": r.std, "quantiles": r.quantiles,
                      "p_topk": r.p_topk, "p_best": r.p_best, "pairwise": r.pairwise,
                      "rank_acceptability": r.rank_acceptability, "central_weights": r.central_weights,
                      "confidence": r.confidence, "meta": r.meta}
    gap = []
    if method == "v5":
        if candidate:
            v5_prof_objs = v62_candidate.candidate_profiles()
            v5_specs = v62_candidate.candidate_indicators()
            v5_ind_ids = [s.id for s in v5_specs]
        else:
            from hyparena.novelty import novelty_v34 as _nv34
            from hyparena.scoring import aspid_v3, v3_extra

            v5_prof_defs = aspid_v3.load(aspid_v3.PROFILES_V5)
            v5_ind_ids = list(dict.fromkeys(i for _, ids in v5_prof_defs.values() for i in ids))
            v5_specs = [aspid_v3.SPECS[i] for i in v5_ind_ids]
            v5_prof_objs = {n: p for n, (p, _) in v5_prof_defs.items()}
        meta_profiles = {n: {"tiers": p.tiers, "version": p.version, "description": p.description}
                         for n, p in v5_prof_objs.items()}
        meta_indicators = [{"id": s.id, "kind": s.kind, "levels": list(s.levels), "bounds": list(s.bounds),
                            "note": s.note} for s in v5_specs]
        meta_indicator_set = {"sha256": ind.set_hash(v5_specs, v5_prof_objs), "ids": v5_ind_ids}
        diag_ids = v5_ind_ids

        v5_inputs: dict[str, tuple[dict, dict]] = {}
        filtered_map: dict[str, str] = {}
        known_results_list: list[str] = []
        for x in items:
            if "outcome" in x:
                continue
            card = x["card"]
            cid = card.id
            if candidate:
                score = candidate_results[cid]
                x["indicators"] = {key: axis.mu for key, axis in score.axes.items()}
                x["outcome"] = "ranked" if score.gate == "pass" else "filtered"
                if score.gate != "pass":
                    filtered_map[cid] = score.gate_reason or "filtered"
                continue
            if "v5" not in x:
                continue
            v5d = x["v5"]
            ex_v5 = v3_extra.extras(
                card,
                x["verification"].claims,
                x.get("v3") or {"weights": {}},
                as_of=as_of or "",
                variant="v3.1",
                implementation=x.get("implementation_readiness"),
                claim_aligned=True,
                experiment_text=x["text"],
            )
            ex_v5["feasibility"] = v5d["feasibility"]
            ex_v5["adequacy"] = v5d["adequacy"]
            ex_v5["chain_state"] = v5d["chain_state"]
            ex_v5["support_share"] = v5d["support_share"]
            ex_v5["ai_role"] = getattr(card, "ai_role", None) or (x.get("extra") or {}).get("ai_role")
            nv52 = x.get("novelty_v52")
            if isinstance(nv52, dict):
                ex_v5["N"] = nv52.get("novelty_label")
                ex_v5["N_score"] = nv52.get("novelty_score")
            else:
                ex_v5["N"] = _nv34.novelty(card, x["verification"].claims)
            if (x.get("extra") or {}).get("hype_momentum") is not None:
                ex_v5["hype_momentum"] = x["extra"]["hype_momentum"]
            elif (x.get("extra") or {}).get("trend_pubmed") is not None:
                ex_v5["trend_pubmed"] = x["extra"]["trend_pubmed"]

            x["indicators"] = aspid_v3.values_of(v5d, ex_v5)
            v5_inputs[cid] = (v5d, ex_v5)
            if v5d.get("gate") != "pass":
                x["outcome"] = "filtered"
                filtered_map[cid] = v5d.get("gate_reason") or "filtered"
            else:
                x["outcome"] = "ranked"

        ranked_objs = {}
        for pname in v5_prof_objs:
            if candidate:
                r_obj = v62_candidate.rank_candidate(candidate_results, pname, K=K, seed=0, k_top=k_top)
            else:
                r_obj = aspid_v3.rank_v5(v5_inputs, pname, K=K, seed=0, k_top=k_top)
            if r_obj is not None:
                ranked_objs[pname] = r_obj
        profiles = {name: view(r) for name, r in ranked_objs.items()}
        autonomous = dict(profiles)
        passed_ids = [x["card"].id for x in items if x.get("outcome") == "ranked"]
        robust_ids = (
            sorted(h for h in passed_ids if all(r.p_topk.get(h, 0.0) >= 0.5 for r in ranked_objs.values()))
            if ranked_objs else []
        )
        expert_skipped = []
    else:
        try:
            ranking = rank(triples, K=K, k_top=k_top, prefer=ex.preferences(layer)) if triples else None
        except InfeasiblePreferences as e:                  # criterion_gap: report the conflict, rank without the choices
            gap = [vars(c) for c in e.conflicting]
            ranking = rank(triples, K=K, k_top=k_top)
        for x in items:
            if "outcome" in x:
                continue
            cid = x["card"].id
            x["outcome"] = ("filtered" if ranking and cid in ranking.filtered else "known_result"
                            if ranking and cid in ranking.known_results else "ranked")
            if ranking and cid in ranking.values:
                x["indicators"] = ranking.values[cid]
        # a dedicated search per open checklist alternative, only for strong hypotheses (spec 8c, before debates)
        strong = {h for r in (ranking.by_profile.values() if ranking else []) for h, p in r.p_topk.items() if p >= 0.5}
        for x in items:
            if check_alternatives and legacy and x.get("verification") and x["card"].id in strong and x["outcome"] == "ranked":
                alternatives.deep_check(client, checker, x["card"], x["verification"], as_of=as_of,
                                        avoid=frozenset({writer}), log=log)
        profiles = {name: view(r) for name, r in ranking.by_profile.items()} if ranking else {}
        autonomous = {name: view(r) for name, r in ranking.autonomous.items()} if ranking else {}
        meta_profiles = {n: {"tiers": p.tiers, "version": p.version, "description": p.description}
                         for n, p in load_profiles().items()}
        meta_indicators = [{"id": s.id, "kind": s.kind, "levels": list(s.levels), "bounds": list(s.bounds),
                            "note": s.note} for s in ind.INDICATORS]
        meta_indicator_set = {"sha256": iset, "ids": [s.id for s in ind.INDICATORS]}
        diag_ids = [s.id for s in ind.INDICATORS]
        robust_ids = ranking.robust if ranking else []
        expert_skipped = [vars(c) for c in ranking.expert_skipped] if ranking else []
        filtered_map = ranking.filtered if ranking else {}
        known_results_list = ranking.known_results if ranking else []

    result = {"meta": {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "seconds": round(time.time() - started),
                     "calls": client.calls, "failures": client.failures, "families": families, "writer": writer,
                     "verifiers": verifiers or families, "config": config, "cards_reused": cards is not None, "search": search_mode,
                     "admission": "graded" if _rules.GRADED_CONTEXT else "strict", "method": method,
                     **({"method_version": METHOD_V5_VERSION if method == "v5" else (METHOD_V4_VERSION if method == "v4" else METHOD_VERSION),
                         "propose_alternatives_version": proposal_version} if v3_like else {}),
                     **({"external_sources": True} if sources is not None else {}),
                     "as_of": as_of, "fake": fake, "k_top": k_top, **({"spec": spec_entry} if spec_entry else {}),
                     "indicator_set": meta_indicator_set,
                     "profiles": meta_profiles,
                     "indicators": meta_indicators},
            "items": [{"id": x["id"], "text": x["text"], "origin": x["origin"], "outcome": x["outcome"],
                       "duplicate_of": x.get("duplicate_of"), "repeats": x.get("repeats", 0),
                       "problems": x["problems"], "expert": ex.opinions(layer, x["id"]),
                       "card": x["card"].model_dump(by_alias=True) if x["card"] else None,
                       "admission": x["admission"].model_dump() if x.get("admission") else None,
                       "verification": x["verification"].model_dump(by_alias=True) if x.get("verification") else None,
                       "indicators": x.get("indicators"), "extra": x.get("extra"),
                       "unresolved_compounds": x.get("unresolved_compounds", []),
                       **({"v3": x["v3"], "v3_alternatives": x.get("v3_alternatives", {})} if "v3" in x else {}),
                       **({"v4": x["v4"]} if "v4" in x else {}),
                       **({"v5": x["v5"]} if "v5" in x else {}),
                       **({"v62_candidate": x["v62_candidate"], "v62_input_positions": x["v62_input_positions"]}
                          if "v62_candidate" in x else {}),
                       **({"novelty_v52": x["novelty_v52"]} if "novelty_v52" in x else {}),
                       **({"external_dossier": x["external_dossier"]} if "external_dossier" in x else {}),
                       **({"paper_outcomes": x["paper_outcomes"]} if "paper_outcomes" in x else {}),
                       **({"implementation_readiness": x["implementation_readiness"]} if "implementation_readiness" in x else {}),
                       **({"cross_link": x["cross_link"]} if "cross_link" in x else {})} for x in items],
            "ranking": profiles, "robust": robust_ids,
            **unranked_lists(items),
            "proximity": [r.as_dict() for r in rels], "variant_groups": proximity.variant_groups(rels),
            "ranking_autonomous": autonomous, "criterion_gap": gap,
            "expert_skipped": expert_skipped,
            "filtered": filtered_map, "known_results": known_results_list,
            "calls": log}
    if candidate:
        from hyparena.reports.uncertainty_report import build_uncertainty_json
        settings = {
            "policy_id": policy_id, "method_version": v62_candidate.VERSION,
            "K": K, "seed": 0, "k_top": k_top, "as_of": as_of,
            "normalize_version": norm_version if cards is None else None,
            "cards_reused": cards is not None, "verify_version": verify_version,
            "smooth_config": asdict(candidate_cfg), "include_sensitivity": True,
            "indicators_sha256": iset, "fake": fake,
        }
        result["meta"].update(settings)
        result["v62_uncertainty"] = build_uncertainty_json(
            candidate_results, profiles, meta=settings,
            titles={x["card"].id: x["text"] for x in items if "v62_candidate" in x},
        )
    from hyparena.reports.usage import summarize as _usage
    result["usage"] = _usage(log)                       # calls, tokens, seconds and USD per stage (configs/runs/prices.yaml)
    result["top_distinct"] = diversity.top_distinct(result, result["proximity"])
    result["meta"]["diagnostics"] = diagnostics.pool_diagnostics(result["items"], result["ranking"], diag_ids)
    return result


OUTCOMES = ("ranked", "filtered", "known_result", "duplicate", "needs_refinement", "not_a_hypothesis", "unparsed",
            "normalization_failed")


def unranked_lists(items: list[dict]) -> dict:
    """No hypothesis disappears silently (spec 10): every input has exactly one outcome; those not ranked are
    listed with the reason, and the counts and shares are reported."""
    bad = [x["id"] for x in items if x.get("outcome") not in OUTCOMES]
    if bad:
        raise ValueError(f"hypotheses without an outcome: {bad}")
    card = lambda x: x["card"] if isinstance(x["card"], dict) else (x["card"].model_dump(by_alias=True) if x["card"] else {})
    adm = lambda x: x["admission"] if isinstance(x.get("admission"), dict) else (x["admission"].model_dump() if x.get("admission") else {})

    def outcome_claim(x):
        return next((c for c in card(x).get("claims", []) if c.get("role") == "outcome"), {})
    counts = {o: sum(x["outcome"] == o for x in items) for o in OUTCOMES}
    return {
        "awaiting_refinement": [{"id": x["id"], "missing_critical": adm(x).get("missing_critical", [])}
                                for x in items if x["outcome"] == "needs_refinement"],
        "unparsed": [{"id": x["id"], "flag": "unmapped_relation", "note": outcome_claim(x).get("note", ""),
                      "source_span": outcome_claim(x).get("source_span", "")}
                     for x in items if x["outcome"] == "unparsed"],
        "directions": [{"id": x["id"], "reason": adm(x).get("reason", "")}
                       for x in items if x["outcome"] == "not_a_hypothesis"],
        "normalization_failed": [{"id": x["id"], "problems": x.get("problems", [])}
                                 for x in items if x["outcome"] == "normalization_failed"],
        "duplicates": [{"id": x["id"], "duplicate_of": x.get("duplicate_of")}
                       for x in items if x["outcome"] == "duplicate"],
        "outcome_counts": counts,
        "outcome_shares": {o: round(n / len(items), 3) for o, n in counts.items()} if items else {},
    }


def refresh_curated(res: dict, K: int = 10000, k_top: int = 3) -> dict:
    """Recompute a saved v2 result after a change of the curated sources or the rules, without model calls:
    the DrugAge records of every verified claim are rebuilt (as of the run's date), statuses, profiles and
    the ranking recomputed. Records from the literature keep the extractor's fields; the code checks on them
    (the compound named in the quote, context flags, the stance of lifespan findings) are applied again."""
    from hyparena.reading.verifier import curated, recheck
    as_of = res["meta"]["as_of"]
    triples = []
    verified = [HypothesisCard.model_validate(x["card"]) for x in res["items"] if x.get("verification")]
    rels = proximity.relations(verified, proximity.analog_keys, proximity.default_embedder())
    rivals, by_card = proximity.competitors(rels), {c.id: c for c in verified}
    for x in res["items"]:
        if not x.get("verification"):
            continue
        card = HypothesisCard.model_validate(x["card"])
        ver = Verification.model_validate(x["verification"])
        ver.alternatives = [a for a in ver.alternatives if a.source != "proximity"] + alternatives.competitor_rows(
            [by_card[h] for h in rivals.get(card.id, [])])
        ver.claims = [cv for cv in ver.claims if not (cv.claim and cv.claim.note.startswith(STRAIN_ANALOG))]
        for cv in ver.claims:                                 # their records come back from the rebuilt sources
            cv.refusals = [r for r in cv.refusals if not (r.type == "inherited_mismatch" and "counted for analog" in r.notes)]
        by_id = {c.id: c for c in [*card.claims, *card.declared_alternatives]}
        for cv in ver.claims:
            claim = cv.claim or by_id.get(cv.id)
            if claim is None:
                continue
            support, against = curated(claim, card, as_of)
            pub_for, pub_against = recheck(claim, card, [r for r in cv.evidence if r.source == "PubMed"],
                                           [r for r in cv.counterevidence if r.source == "PubMed"])
            cv.evidence = [r for r in cv.evidence if r.source not in ("DrugAge", "PubMed")] + pub_for + support
            cv.counterevidence = [r for r in cv.counterevidence if r.source not in ("DrugAge", "PubMed")] + pub_against + against
        ver = finalize(card, add_strain_analogs(card, add_disease_analogs(card, ver)))
        x["verification"] = ver.model_dump(by_alias=True)
        x["extra"] = _extra(card, as_of)                      # path_to_human inputs as of the run's date
        triples.append((card, ver, x["extra"]))
    ranking = rank(triples, K=K, k_top=k_top) if triples else None
    for x in res["items"]:
        if not x.get("verification") or ranking is None:
            continue
        cid = x["card"]["id"]
        x["outcome"] = ("filtered" if cid in ranking.filtered else "known_result" if cid in ranking.known_results
                        else "ranked")
        x["indicators"] = ranking.values.get(cid)
    res["ranking"] = {name: {"order": r.order, "expected": r.expected, "std": r.std, "p_topk": r.p_topk,
                             "p_best": r.p_best, "meta": r.meta} for name, r in ranking.by_profile.items()} if ranking else {}
    res["robust"] = ranking.robust if ranking else []
    res["filtered"] = ranking.filtered if ranking else {}
    res["known_results"] = ranking.known_results if ranking else []
    res.update(unranked_lists(res["items"]))
    res["proximity"], res["variant_groups"] = [r.as_dict() for r in rels], proximity.variant_groups(rels)
    res["meta"]["refreshed"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _record_indicator_set(res)
    res["top_distinct"] = diversity.top_distinct(res, res["proximity"])
    res["meta"]["diagnostics"] = diagnostics.pool_diagnostics(res["items"], res["ranking"], [i["id"] for i in res["meta"]["indicators"]])
    return res


OUTCOME_SCORE = {"known_result": 3.0, "ranked": 2.0, "duplicate": 1.0, "needs_refinement": 1.0, "not_a_hypothesis": 1.0,
                 "unparsed": 1.0, "normalization_failed": 1.0, "filtered": 0.0}


def as_ladder_result(res: dict, ids: list[str], profile: str = "evidence_first", step: str = "v2") -> dict:
    """A v2 result in the format the ladder evaluations read (negatives, backtest): one combined score per
    hypothesis. Order: known result (a supported finding in the same context) > ranked, by the expected value
    under `profile` > not admitted > filtered by the gate. `ids[i]` names the i-th input text."""
    ranking = res["ranking"].get(profile) or {}
    hyps = {}
    for hid, x in zip(ids, res["items"]):
        score = OUTCOME_SCORE.get(x["outcome"], 1.0)
        if x["outcome"] == "ranked":
            score += ranking.get("expected", {}).get(x["id"], 0.0)
        out_claim = next((c for c in (x["verification"] or {}).get("claims", [])
                          if c["id"] == next((k["id"] for k in (x["card"] or {}).get("claims", []) if k["role"] == "outcome"), None)), {})
        hyps[hid] = {"status": x["outcome"], "combined": score, "card_id": x["id"],
                     "outcome_status": out_claim.get("status"),
                     "gate_reason": ((x["verification"] or {}).get("evidence_profile") or {}).get("gate_reason", "")}
    return {"criteria": [], "step": step, "profile": profile, "families": res["meta"]["families"],
            "calls": res["meta"]["calls"], "as_of": res["meta"]["as_of"],
            "tokens": {"all": {"tokens_in": sum(c.get("tokens_in") or 0 for c in res["calls"] if c.get("kind") == "llm"),
                               "tokens_out": sum(c.get("tokens_out") or 0 for c in res["calls"] if c.get("kind") == "llm")}},
            "hypotheses": _with_duplicates(hyps, res)}


def _with_duplicates(hyps: dict, res: dict) -> dict:
    """A duplicate takes the score and status of the card it duplicates."""
    by_card = {v["card_id"]: v for v in hyps.values()}
    dup = {x["id"]: x.get("duplicate_of") for x in res["items"] if x["outcome"] == "duplicate"}
    for h, v in hyps.items():
        rep = by_card.get(dup.get(v["card_id"]))
        if rep is not None:
            hyps[h] = {**rep, "card_id": v["card_id"], "duplicate_of": rep["card_id"]}
    return hyps


def split_hypotheses(text: str) -> list[str]:
    """Pasted text -> hypotheses: numbered items ("1." / "1)") if there are at least two, else blocks
    separated by blank lines."""
    text = text.strip()
    if not text:
        return []
    marks = list(re.finditer(r"(?m)^\s*\d{1,2}[.)]\s+", text))
    if len(marks) >= 2:
        parts = [text[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(text))] for i, m in enumerate(marks)]
    else:
        parts = re.split(r"\n\s*\n", text)
    return [p.strip() for p in parts if p.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--paste", required=True, help="text file with hypotheses (numbered or separated by blank lines)")
    ap.add_argument("--writer", default="unknown")
    ap.add_argument("--config", default="configs/runs/v2.yaml")
    ap.add_argument("--policy-id", choices=PIPELINE_POLICIES, help="override YAML policy_id (default: legacy)")
    ap.add_argument("--uncertainty-html", type=Path, help="write a standalone v62_candidate report")
    ap.add_argument("--normalizer-family", default="google")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--as-of", default=None)
    ap.add_argument("--K", type=int, default=10000)
    ap.add_argument("--k-top", type=int, default=3)
    ap.add_argument("--max-calls", type=int, default=400)
    ap.add_argument("--expert", default=None, help="expert file (YAML, see hyparena/scoring/expert.py)")
    ap.add_argument("--verifiers", default=None, help="comma-separated families that verify (default: all)")
    ap.add_argument("--cards-from", default=None, help="an earlier v2 result whose cards are reused (no normalizer)")
    ap.add_argument("--informativeness", action="store_true", help="one call per hypothesis: alternatives the decisive experiment discriminates")
    ap.add_argument("--spec", default=None, help="committed spec in specs/ fixed before the run (hash goes into the meta)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    try:
        policy_id = _resolve_policy(yaml.safe_load(Path(args.config).read_text()) or {}, args.policy_id)
    except ValueError as exc:
        ap.error(str(exc))
    if args.uncertainty_html:
        if policy_id != "v62_candidate":
            ap.error("--uncertainty-html requires v62_candidate")
        if args.uncertainty_html.resolve() == Path(args.out).resolve():
            ap.error("--uncertainty-html and --out must be different paths")
    texts = split_hypotheses(Path(args.paste).read_text(encoding="utf-8"))
    res = run(texts, args.writer, args.config, args.fake, args.as_of, args.K, args.k_top, args.max_calls,
              normalizer_family=args.normalizer_family, on_stage=lambda m: print(m, flush=True), expert=args.expert,
              verifiers=args.verifiers.split(",") if args.verifiers else None, informativeness=args.informativeness,
              cards=[x["card"] for x in json.loads(Path(args.cards_from).read_text())["items"]] if args.cards_from else None,
              spec=args.spec, policy_id=policy_id)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    if args.uncertainty_html:
        from hyparena.reports.uncertainty_report import render_uncertainty_html
        args.uncertainty_html.parent.mkdir(parents=True, exist_ok=True)
        args.uncertainty_html.write_text(render_uncertainty_html(res["v62_uncertainty"]), encoding="utf-8", newline="\n")
    if res["meta"].get("knowledge"):
        from hyparena.search.knowledge import hand_over
        print("handed over:", hand_over(Path(args.out)), flush=True)
    for x in res["items"]:
        print(f"{x['id']} {x['outcome']:<22} {x['text'][:70]}")
    for name, p in res["ranking"].items():
        print(name, [(h, round(p["expected"][h], 3), round(p["p_topk"][h], 2)) for h in p["order"]])
    print(f"robust: {res['robust']}; calls: {res['meta']['calls']}; {res['meta']['seconds']} s; {args.out}")


if __name__ == "__main__":
    main()
