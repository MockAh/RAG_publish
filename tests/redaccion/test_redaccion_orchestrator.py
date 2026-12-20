"""Tests para redaccion.orchestrator (R3: Orquestador 1/2, nivel 1 de Y10), con LLM simulado."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from expertos.config import Settings as ExpertosSettings
from expertos.llm import ClaudeClient, DeepSeekClient, LLMOutputError
from expertos.models import SynthesisMap, SynthesisMapEntry
from redaccion.config import Settings as RedaccionSettings
from redaccion.orchestrator import (
    DECLARATION_NO_VALID,
    DECLARATION_NOT_COVERED,
    ORCHESTRATOR_SYSTEM,
    Assignment,
    RoutingDraft,
    RoutingPlan,
    build_orchestrator_prompt,
    make_orchestrator_client,
    new_consultation_id,
    orchestrate,
    plan_routing,
    save_routing_plan,
)
from redaccion.persistence import load_record
from redaccion.sondeo import ORCHESTRATOR_SYSTEM as R2_ORCHESTRATOR_SYSTEM

CID = "20261216T120000Z-0123abcd"


def _map(n: int = 9) -> SynthesisMap:
    return SynthesisMap(
        run_id="kmeans-k9-seed42-0123abcd",
        updated_at=datetime(2026, 11, 5, tzinfo=timezone.utc),
        entries=[
            SynthesisMapEntry(
                expert_id=f"C{i}", topic_label=f"Tema {i}", one_liner=f"Resumen {i}", n_papers=10, keywords=[f"k{i}"]
            )
            for i in range(n)
        ],
    )


class LLM:
    def __init__(self, output: dict | Exception):
        self.output = output
        self.calls: list[dict] = []

    def complete_json(self, system, user, schema, *, context=None):
        self.calls.append({"system": system, "user": user, "schema": schema, "context": context})
        if isinstance(self.output, Exception):
            raise self.output
        return schema.model_validate(self.output)


def _draft(covered: bool, *pairs: tuple[str, str], note: str = "nota") -> dict:
    return {"covered": covered, "assignments": [{"expert_id": e, "sub_question": q} for e, q in pairs], "note": note}


def _plan(output: dict, **kwargs) -> RoutingPlan:
    return plan_routing("¿Pregunta?", _map(), LLM(output), model="m", consultation_id=CID, **kwargs)


class Spy:
    def __init__(self):
        self.calls: list[Assignment] = []

    def __call__(self, assignment: Assignment) -> str:
        self.calls.append(assignment)
        return f"respuesta de {assignment.expert_id}"


# --- Hecho cuando de R3 -----------------------------------------------------------


def test_out_of_map_question_declares_and_calls_no_expert():
    """R3: pregunta fuera del mapa → declaración, cero Expertos llamados (nivel 1 de Y10)."""
    spy = Spy()
    llm = LLM(_draft(False, note="Faltaría ingerir literatura sobre panadería."))

    result = orchestrate("¿Cómo se hace la masa madre?", _map(), llm, spy, model="m", consultation_id=CID)

    assert spy.calls == []
    assert result.calls == []
    assert not result.plan.covered
    assert result.plan.out_of_map == "declared_by_llm"
    assert result.plan.declaration.startswith(DECLARATION_NOT_COVERED)
    assert "panadería" in result.plan.declaration  # sugiere qué ingerir (spec)
    assert len(llm.calls) == 1  # Y11: una llamada al Orquestador


def test_covered_question_calls_each_assigned_expert_once():
    spy = Spy()
    llm = LLM(_draft(True, ("C1", "¿Qué es la blanquitud?"), ("C3", "¿Qué es el ethos barroco?")))

    result = orchestrate("Compara", _map(), llm, spy, model="m", consultation_id=CID)

    assert sorted(a.expert_id for a in spy.calls) == ["C1", "C3"]  # en paralelo: el orden de llamada no está fijo
    assert [c.result for c in result.calls] == ["respuesta de C1", "respuesta de C3"]  # el del plan, sí
    assert all(c.error is None for c in result.calls)
    assert result.plan.covered and result.plan.declaration is None


def test_no_valid_assignment_is_level_one_with_its_own_cause_and_calls_no_expert():
    spy = Spy()
    llm = LLM(_draft(True, ("C99", "¿algo?"), ("Z", "¿otra?"), note="Lo cubre C99."))

    result = orchestrate("¿Pregunta?", _map(), llm, spy, model="m", consultation_id=CID)

    assert spy.calls == []
    assert result.plan.out_of_map == "no_valid_assignments"
    assert result.plan.declaration == DECLARATION_NO_VALID  # la nota del LLM decía que sí cubría
    assert [d.cause for d in result.plan.discarded] == ["unknown_expert", "unknown_expert"]


# --- Validación por código ---------------------------------------------------------


def test_unknown_expert_is_discarded_and_recorded():
    plan = _plan(_draft(True, ("C2", "¿a?"), ("C42", "¿b?")))

    assert [a.expert_id for a in plan.assignments] == ["C2"]
    assert [(d.expert_id, d.cause) for d in plan.discarded] == [("C42", "unknown_expert")]


def test_expert_id_is_not_repaired():
    """X3: no se normaliza (ni espacios ni mayúsculas): `c2` y ` C2` no son C2."""
    plan = _plan(_draft(True, ("c2", "¿a?"), (" C2", "¿b?"), ("C2", "¿c?")))

    assert [a.expert_id for a in plan.assignments] == ["C2"]
    assert [d.cause for d in plan.discarded] == ["unknown_expert", "unknown_expert"]


def test_more_than_max_experts_keeps_the_first_and_records_the_rest():
    pairs = [(f"C{i}", f"¿{i}?") for i in range(6)]
    plan = _plan(_draft(True, *pairs))

    assert [a.expert_id for a in plan.assignments] == ["C0", "C1", "C2", "C3"]
    assert [(d.expert_id, d.cause) for d in plan.discarded] == [("C4", "over_max_experts"), ("C5", "over_max_experts")]


def test_max_experts_is_a_parameter():
    plan = _plan(_draft(True, ("C0", "¿a?"), ("C1", "¿b?")), max_experts=1)

    assert [a.expert_id for a in plan.assignments] == ["C0"]
    assert plan.discarded[0].cause == "over_max_experts"


def test_duplicate_expert_keeps_one_sub_question():
    plan = _plan(_draft(True, ("C1", "¿primera?"), ("C1", "¿segunda?")))

    assert [(a.expert_id, a.sub_question) for a in plan.assignments] == [("C1", "¿primera?")]
    assert [(d.sub_question, d.cause) for d in plan.discarded] == [("¿segunda?", "duplicate_expert")]


def test_invalid_assignments_do_not_use_up_the_expert_budget():
    """Un descartado no ocupa lugar: el tope cuenta solo asignaciones válidas."""
    pairs = [("C99", "¿x?"), ("C0", "¿a?"), ("C0", "¿a2?"), ("C1", "¿b?"), ("C2", "¿c?"), ("C3", "¿d?")]
    plan = _plan(_draft(True, *pairs))

    assert [a.expert_id for a in plan.assignments] == ["C0", "C1", "C2", "C3"]


@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_empty_sub_question_is_discarded(blank):
    plan = _plan(_draft(True, ("C1", blank), ("C2", "  ¿b?  ")))

    assert [(a.expert_id, a.sub_question) for a in plan.assignments] == [("C2", "¿b?")]
    assert plan.discarded[0].cause == "empty_sub_question"


def test_not_covered_prevails_over_assignments():
    plan = _plan(_draft(False, ("C1", "¿a?")))

    assert not plan.covered and plan.assignments == []
    assert [(d.expert_id, d.cause) for d in plan.discarded] == [("C1", "not_covered")]


def test_draft_keeps_the_raw_llm_output():
    output = _draft(True, ("C1", "¿a?"), ("C99", "¿b?"))
    plan = _plan(output)

    assert plan.draft == RoutingDraft.model_validate(output)


# --- Prompt, llamada y errores -------------------------------------------------------


def test_prompt_is_the_one_measured_in_r2():
    """A9: cambiar el prompt invalida la medición de R2."""
    assert ORCHESTRATOR_SYSTEM == R2_ORCHESTRATOR_SYSTEM


def test_prompt_carries_the_full_map_and_the_question_goes_as_user():
    llm = LLM(_draft(True, ("C1", "¿a?")))
    plan_routing("  ¿Qué es la blanquitud?  ", _map(), llm, model="m", consultation_id=CID)

    call = llm.calls[0]
    assert call["system"] == build_orchestrator_prompt(_map())
    assert all(f'"expert_id": "C{i}"' in call["system"] for i in range(9))
    assert call["user"] == "¿Qué es la blanquitud?"
    assert call["schema"] is RoutingDraft


def test_llm_calls_context_carries_consultation_id():
    """Y11: el coste por pedido se lee de `llm_calls` con `consultation_id`."""
    llm = LLM(_draft(True, ("C1", "¿a?")))
    plan_routing("¿a?", _map(), llm, model="m", consultation_id=CID)

    assert llm.calls[0]["context"] == {"task": "orchestrator", "consultation_id": CID}


@pytest.mark.parametrize("question", ["", "   "])
def test_empty_question_is_an_error_without_calling_llm(question):
    llm = LLM(_draft(True, ("C1", "¿a?")))
    with pytest.raises(ValueError, match="vacía"):
        plan_routing(question, _map(), llm, model="m", consultation_id=CID)
    assert llm.calls == []


def test_llm_error_propagates_and_calls_no_expert():
    """Tope Y11 = 1: no hay segundo intento con otro prompt."""
    spy = Spy()
    llm = LLM(LLMOutputError("JSON inválido"))
    with pytest.raises(LLMOutputError):
        orchestrate("¿a?", _map(), llm, spy, model="m", consultation_id=CID)
    assert spy.calls == [] and len(llm.calls) == 1


# --- Modelo, auditoría y cliente -----------------------------------------------------


def test_plan_rejects_inconsistent_states():
    base = _plan(_draft(True, ("C1", "¿a?"))).model_dump()
    with pytest.raises(ValidationError):
        RoutingPlan.model_validate({**base, "assignments": []})
    with pytest.raises(ValidationError):
        RoutingPlan.model_validate({**base, "declaration": "x"})
    with pytest.raises(ValidationError):
        RoutingPlan.model_validate({**base, "assignments": base["assignments"] * 2})


def test_save_and_load_round_trip(tmp_path: Path):
    plan = _plan(_draft(True, ("C1", "¿a?"), ("C42", "¿b?")))

    path = save_routing_plan(plan, tmp_path)

    assert path == tmp_path / CID / "routing.json"
    assert load_record(RoutingPlan, path) == plan
    assert json.loads(path.read_text(encoding="utf-8"))["discarded"][0]["cause"] == "unknown_expert"
    with pytest.raises(FileExistsError):
        save_routing_plan(plan, tmp_path)  # la auditoría no se pisa


def test_new_consultation_id_is_a_flat_sortable_name():
    cid = new_consultation_id(datetime(2026, 12, 16, 9, 5, 7, tzinfo=timezone.utc))

    assert cid.startswith("20261216T090507Z-") and len(cid) == len("20261216T090507Z-") + 8
    assert new_consultation_id() != new_consultation_id()


def _settings(monkeypatch, tmp_path, **env) -> tuple[RedaccionSettings, ExpertosSettings]:
    monkeypatch.chdir(tmp_path)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    es = ExpertosSettings(
        gemini_api_key=SecretStr("g"), model_synthesis="x", model_label="x",
        deepseek_api_key=SecretStr("sk-d"), db_path=tmp_path / "db.sqlite",
    )
    return RedaccionSettings(), es


def test_default_client_is_deepseek_v4_pro(monkeypatch, tmp_path):
    rs, es = _settings(monkeypatch, tmp_path)

    client, model = make_orchestrator_client(rs, es)

    assert isinstance(client, DeepSeekClient) and model == "deepseek-v4-pro"  # Y2, A9


def test_fallback_is_chosen_by_configuration(monkeypatch, tmp_path):
    rs, es = _settings(
        monkeypatch, tmp_path, REDACCION_ORCHESTRATOR_PROVIDER="anthropic", REDACCION_ANTHROPIC_API_KEY="sk-a"
    )

    client, model = make_orchestrator_client(rs, es)

    assert isinstance(client, ClaudeClient) and model == "claude-sonnet-5-5"


def test_fallback_without_key_is_a_startup_error(monkeypatch, tmp_path):
    rs, es = _settings(monkeypatch, tmp_path, REDACCION_ORCHESTRATOR_PROVIDER="anthropic")

    with pytest.raises(ValueError, match="REDACCION_ANTHROPIC_API_KEY"):
        make_orchestrator_client(rs, es)


# --- R4: consulta en paralelo ---------------------------------------------------------


def test_experts_run_in_parallel():
    """Cuatro Expertos que esperan a los demás solo terminan si corren a la vez."""
    import threading

    barrier = threading.Barrier(4, timeout=5)

    def ask(a):
        barrier.wait()
        return a.expert_id

    llm = LLM(_draft(True, *[(f"C{i}", f"¿{i}?") for i in range(4)]))
    result = orchestrate("¿a?", _map(), llm, ask, model="m", consultation_id=CID)

    assert [c.result for c in result.calls] == ["C0", "C1", "C2", "C3"]


def test_a_failing_expert_does_not_stop_the_others():
    def ask(a):
        if a.expert_id == "C1":
            raise LLMOutputError("JSON inválido")
        return a.expert_id

    llm = LLM(_draft(True, ("C0", "¿a?"), ("C1", "¿b?"), ("C2", "¿c?")))
    result = orchestrate("¿a?", _map(), llm, ask, model="m", consultation_id=CID)

    assert [(c.result, c.error) for c in result.calls] == [
        ("C0", None), (None, "LLMOutputError: JSON inválido"), ("C2", None)
    ]
