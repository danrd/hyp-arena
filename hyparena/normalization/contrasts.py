"""Experimental, explicit two-group contrasts. No inference from array order."""
from datetime import date
from decimal import Decimal
import json
import re

from .structured import _unique, digest
from ..tools.trials import outcome_snapshot

VERSION = "explicit-pair-1"
_PATH = re.compile(r"/resultsSection/outcomeMeasuresModule/outcomeMeasures/(0|[1-9][0-9]{0,8})"
                   r"/analyses/(0|[1-9][0-9]{0,8})")
_VALUE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


def identifier(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def ordered_pair(ids, index):
    """The index must come from an explicit role binding upstream."""
    if not isinstance(ids, list) or len(ids) != 2 or not all(map(identifier, ids)):
        return "pair_required", None
    if ids[0] == ids[1]:
        return "duplicate_group", None
    if not identifier(index):
        return "missing_index", None
    if index not in ids:
        return "index_not_in_pair", None
    return None, (index, next(i for i in ids if i != index))


def printed_order(index, comparator):
    """Compare two printed decimal strings without inferring an effect."""
    if not all(isinstance(v, str) and len(v) <= 128 and _VALUE.fullmatch(v) for v in (index, comparator)):
        return None
    x, y = Decimal(index), Decimal(comparator)
    return "higher" if x > y else "lower" if x < y else "equal_reported"


def _cells(outcome, analysis, index, report):
    error, pair = ordered_pair(analysis.get("groupIds"), index)
    if error:
        return dict(report, status=error)
    groups = outcome.get("groups")
    if not isinstance(groups, list) or not all(identifier(g.get("id")) for g in groups):
        return dict(report, status="unknown_group")
    ids = {g["id"] for g in groups}
    if len(ids) != len(groups):
        return dict(report, status="duplicate_group")
    if not set(pair) <= ids:
        return dict(report, status="unknown_group")
    if outcome.get("paramType") != "MEAN":
        return dict(report, status="unsupported_statistic")
    classes = outcome.get("classes")
    if not isinstance(classes, list) or len(classes) != 1:
        return dict(report, status="ambiguous_cell")
    categories = classes[0].get("categories")
    if not isinstance(categories, list) or len(categories) != 1:
        return dict(report, status="ambiguous_cell")
    measurements = categories[0].get("measurements")
    if not isinstance(measurements, list):
        return dict(report, status="measurement_mismatch")
    cells = {}
    for i, cell in enumerate(measurements):
        gid = cell.get("groupId")
        if not identifier(gid) or gid not in ids:
            return dict(report, status="measurement_mismatch")
        if gid in cells:
            return dict(report, status="duplicate_measurement")
        cells[gid] = (i, cell.get("value"))
    if set(cells) != set(pair):
        return dict(report, status="measurement_mismatch")
    values = [cells[g][1] for g in pair]
    order = printed_order(*values)
    if order is None:
        return dict(report, status="invalid_value")
    prefix = report["path"].rsplit("/analyses/", 1)[0] + "/classes/0/categories/0/measurements/"
    return dict(report, status="linked", order=order, index=pair[0], comparator=pair[1],
                measurements=[dict(group_id=g, raw=cells[g][1], path=prefix + str(cells[g][0]) + "/value")
                              for g in pair])


def registry_means(raw, *, expected_sha256, nct, revision, cutoff, path, index, time_frame, unit,
                   normalize_headers=False):
    """Read an exact analysis pointer from a caller-verified CT.gov v2 snapshot.

    Compare the two printed means only. Neither an adjusted estimate nor a
    significance, benefit, effect direction or study-to-paper mapping is inferred.
    """
    report = dict(version=VERSION, path=path, nct=nct, revision=revision, time_frame=time_frame, unit=unit)
    if normalize_headers:
        report["scoring_eligible"] = False
    if not isinstance(raw, str) or not expected_sha256 or digest(raw) != expected_sha256:
        return dict(report, status="unverified")
    report["sha256"] = expected_sha256
    match = _PATH.fullmatch(path) if isinstance(path, str) else None
    if not match:
        return dict(report, status="invalid_path")
    oi, ai = map(int, match.groups())
    if type(cutoff) is not date:
        return dict(report, status="outside_snapshot")
    report["cutoff"] = cutoff.isoformat()
    try:
        study = json.loads(raw, object_pairs_hook=_unique)
        snap = outcome_snapshot(study, as_of=cutoff)
        if not isinstance(nct, str) or not re.fullmatch("NCT[0-9]{8}", nct) or snap["nct_id"] != nct:
            return dict(report, status="wrong_study")
        if (snap["status"] != "posted_results" or revision != snap["snapshot_posted"]
                or not snap["record_first_posted"] <= snap["results_first_posted"] <= revision):
            return dict(report, status="outside_snapshot")
        # Use the original array, since filtering to primary outcomes renumbers it.
        outcomes = study["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"]
        if not isinstance(outcomes, list) or oi >= len(outcomes):
            return dict(report, status="outcome_missing")
        outcome = outcomes[oi]
        if outcome.get("type") != "PRIMARY":
            return dict(report, status="wrong_outcome_type")
        if normalize_headers:
            from . import headers
            report["headers"] = [
                headers.compare("visit", time_frame, outcome.get("timeFrame")),
                headers.compare("unit", unit, outcome.get("unitOfMeasure")),
            ]
            for match, reason in zip(report["headers"], ("wrong_time", "wrong_unit"), strict=True):
                if match["status"] not in ("alias", "exact"):
                    return dict(report, status=reason)
        else:
            if not identifier(time_frame) or outcome.get("timeFrame") != time_frame:
                return dict(report, status="wrong_time")
            if not identifier(unit) or outcome.get("unitOfMeasure") != unit:
                return dict(report, status="wrong_unit")
        analyses = outcome.get("analyses")
        if not isinstance(analyses, list) or ai >= len(analyses):
            return dict(report, status="analysis_missing")
        return _cells(outcome, analyses[ai], index, report)
    except (ValueError, KeyError, TypeError, AttributeError):
        return dict(report, status="invalid_record")
