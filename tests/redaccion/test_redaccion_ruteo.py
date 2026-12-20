"""Tests para redaccion.ruteo (R4: prueba de ruteo, Y14/D4): puntuación, regla E7 y firma."""

import json

import pytest

from redaccion.orchestrator import plan_routing
from redaccion.ruteo import CASES_PATH, Case, e7_verdict, load_cases, score
from tests.redaccion.test_redaccion_orchestrator import CID, LLM, _draft, _map


def _case(expected, target="C1"):
    return Case(id="X", target=target, question="¿q?", expected=expected, basis="b")


def _plan(covered, *ids):
    return plan_routing("¿q?", _map(), LLM(_draft(covered, *[(e, "¿s?") for e in ids])), model="m", consultation_id=CID)


def test_hit_with_extra_experts_counts_as_hit_and_records_the_extra():
    s = score(_case({"covered": True, "must_include": ["C1"]}), _plan(True, "C1", "C2"))
    assert s.ok and s.missing == [] and s.extra == ["C2"]


def test_missing_expected_expert_is_a_miss():
    s = score(_case({"covered": True, "must_include": ["C6"]}, target="C8"), _plan(True, "C8"))
    assert not s.ok and s.missing == ["C6"] and s.extra == ["C8"]


def test_one_of_group():
    exp = {"covered": True, "must_include": [], "must_include_one_of": ["C1", "C4"]}
    assert score(_case(exp), _plan(True, "C4")).ok
    s = score(_case(exp), _plan(True, "C2"))
    assert not s.ok and s.one_of_hit is False


def test_coverage_mismatch_is_a_miss():
    assert not score(_case({"covered": True, "must_include": ["C1"]}), _plan(False)).ok
    assert score(_case({"covered": False, "must_include": []}), _plan(False)).ok


def test_e7_rule_counts_only_c1_and_c8_targets():
    miss = {"covered": True, "must_include": ["C5"]}
    scores = [score(_case(miss, t), _plan(True, "C0")) for t in ("C1", "C7", "C7", None)]
    assert e7_verdict(scores) == (1, False)
    scores.append(score(_case(miss, "C8"), _plan(True, "C0")))
    assert e7_verdict(scores) == (2, True)


def test_unsigned_cases_refuse_to_run(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"_estado": "PROPUESTA", "cases": []}), encoding="utf-8")
    with pytest.raises(SystemExit, match="no están firmados"):
        load_cases(path)


def test_repo_cases_parse_and_only_use_map_experts():
    cases = load_cases(CASES_PATH, require_signed=False)
    ids = {e.expert_id for e in _map().entries}
    assert len({c.id for c in cases}) == len(cases) == 15
    for c in cases:
        assert set(c.expected.must_include) | set(c.expected.must_include_one_of) <= ids
