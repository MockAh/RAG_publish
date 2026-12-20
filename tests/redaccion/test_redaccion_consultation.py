"""Tests para redaccion.consultation (R4: consulta real a Expertos y niveles de Y10), con store y LLM simulados."""

import json
import threading

import pytest

from expertos.assignments import save_assignment
from expertos.consult import ConsultRecord, load_consult
from expertos.models import Claim, ExpertAnswer
from redaccion.consultation import (
    DECLARATION_FAILED,
    DECLARATION_OUT_OF_CORPUS,
    ConsultationSummary,
    ExpertConsultant,
    answers_for_writer,
    contributes,
    expert_file,
    save_summary,
    summarize,
)
from redaccion.orchestrator import orchestrate
from redaccion.persistence import load_record
from tests.expertos.test_expertos_consult import Storage, Store
from tests.expertos.test_expertos_synthesis import _chunk
from tests.expertos.test_expertos_synthesis_draft import _LABEL
from tests.redaccion.test_redaccion_orchestrator import CID, LLM, _draft, _map

RUN_ID = "kmeans-k9-seed42-0123abcd"


def _answer(expert_id: str, confidence: str = "high", evidence: bool = True, gaps: str | None = None) -> ExpertAnswer:
    claims = [Claim(text="Pérez lo expone.", supporting_chunks=["doi:a#body#0"], stance="supports")] if evidence else []
    return ExpertAnswer(
        expert_id=expert_id, question="¿q?", answer="prosa", evidence=claims, confidence=confidence, gaps=gaps
    )


def _record(answer: ExpertAnswer, n_discarded: int = 0) -> ConsultRecord:
    discarded = [
        {"claim": {"text": "t", "supporting_chunks": ["[doi:a#body#0]"], "stance": "supports"},
         "reason": "chunk_id fuera de los recuperados"}
    ] * n_discarded
    return ConsultRecord.model_validate(
        {"created_at": "2026-12-18T00:00:00Z", "run_id": RUN_ID, "llm_provider": "x", "llm_model": "x",
         "top_k": 32, "queries": ["¿q?"], "answer": answer.model_dump(), "draft": None, "discarded": discarded,
         "candidates": []}
    )


def _run(answers: dict[str, ExpertAnswer | Exception | ConsultRecord], covered: bool = True):
    """Orquesta con un LLM simulado que asigna los Expertos de `answers`, en ese orden."""
    def ask(a):
        out = answers[a.expert_id]
        if isinstance(out, Exception):
            raise out
        return out if isinstance(out, ConsultRecord) else _record(out)

    llm = LLM(_draft(covered, *[(e, f"¿{e}?") for e in answers] if covered else (), note="Faltaría X."))
    return orchestrate("¿Pregunta?", _map(), llm, ask, model="m", consultation_id=CID)


# --- Regla «aporta» (decisión del usuario, 2026-12-18) --------------------------------


@pytest.mark.parametrize(
    ("confidence", "evidence", "expected"),
    [("high", True, True), ("medium", True, True), ("low", True, False), ("low", False, False)],
)
def test_contributes_needs_evidence_and_not_low(confidence, evidence, expected):
    assert contributes(_answer("C1", confidence, evidence)) is expected


# --- Niveles de Y10 ---------------------------------------------------------------------


def test_level_one_passes_the_orchestrator_declaration_through():
    summary = summarize(_run({}, covered=False))

    assert summary.status == "out_of_map" and not summary.goes_to_writer
    assert summary.experts == [] and "Faltaría X." in summary.declaration


def test_level_two_all_without_evidence_declares_and_lists_gaps():
    """Y10 nivel 2: nadie aporta → se declara, con los `gaps` de cada uno, y no se redacta."""
    result = _run({
        "C1": _answer("C1", "low", evidence=False, gaps="No hay pasajes sobre Bourdieu."),
        "C2": _answer("C2", "low", evidence=True, gaps="Solo caracterizan el ethos."),  # trampa N13 con evidencia
    })
    summary = summarize(result)

    assert summary.status == "out_of_corpus" and not summary.goes_to_writer
    assert summary.declaration.startswith(DECLARATION_OUT_OF_CORPUS)
    assert "Bourdieu" in summary.declaration and "Solo caracterizan" in summary.declaration
    assert answers_for_writer(result) == []


def test_intermediate_case_writes_with_contributors_and_warns_the_rest():
    result = _run({
        "C1": _answer("C1", "high"),
        "C3": _answer("C3", "low", evidence=False, gaps="Nada sobre Adorno."),
        "C4": _answer("C4", "medium"),
    })
    summary = summarize(result)

    assert summary.status == "partial" and summary.goes_to_writer and summary.declaration is None
    assert summary.notices == ["C3: Nada sobre Adorno."]
    assert [a.expert_id for a in answers_for_writer(result)] == ["C1", "C4"]
    assert [o.status for o in summary.experts] == ["contributes", "no_evidence", "contributes"]


def test_all_contribute_is_complete():
    summary = summarize(_run({"C1": _answer("C1"), "C2": _answer("C2", "medium")}))

    assert summary.status == "complete" and summary.notices == []


def test_failed_expert_is_not_out_of_corpus():
    """Si alguno falló y nadie aporta, no se sabe si el corpus cubre: no se declara nivel 2."""
    summary = summarize(_run({"C1": RuntimeError("402 sin saldo"), "C2": _answer("C2", "low", evidence=False)}))

    assert summary.status == "failed" and summary.declaration == DECLARATION_FAILED
    assert summary.experts[0].error == "RuntimeError: 402 sin saldo"
    assert "C1: la consulta falló (RuntimeError: 402 sin saldo)." in summary.notices


def test_failed_expert_with_a_contributor_is_partial_and_warned():
    summary = summarize(_run({"C1": _answer("C1"), "C2": RuntimeError("timeout")}))

    assert summary.status == "partial"
    assert summary.notices == ["C2: la consulta falló (RuntimeError: timeout)."]


def test_summary_round_trip(tmp_path):
    summary = summarize(_run({"C1": _answer("C1"), "C2": _answer("C2", "low", evidence=False, gaps="g")}))

    path = save_summary(summary, tmp_path)

    assert path == tmp_path / CID / "consultation.json"
    assert load_record(ConsultationSummary, path) == summary


# --- ExpertConsultant: answer_question real con store y LLM simulados ---------------------


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "t.db"
    save_assignment(path, RUN_ID, {"doi:a": "C6", "doi:b": "C1"})
    return path


class _LLMFactory:
    """Una instancia nueva por llamada, como en producción; registra el hilo donde se creó."""

    def __init__(self, output):
        self.output, self.made = output, []

    def __call__(self):
        llm = LLM(self.output)
        llm.provider, llm.model = "deepseek", "deepseek-v4-pro"
        self.made.append((llm, threading.get_ident()))
        return llm


def _output(paper_id):
    chunk_id = _chunk(paper_id, 0, "x").chunk_id
    return {
        "answer": "Respuesta.",
        "evidence": [{"text": "Pérez lo expone.", "supporting_chunks": [chunk_id], "stance": "supports"}],
        "confidence": "high",
        "gaps": None,
    }


def _consultant(tmp_path, db_path, factory, store=None):
    return ExpertConsultant(
        consultation_id=CID, audit_dir=tmp_path / "audit", labels={"C6": _LABEL, "C1": _LABEL},
        chunk_store=store or Store(), client_factory=factory, storage_factory=Storage,
        run_id=RUN_ID, db_path=db_path,
    )


def test_consultant_calls_answer_question_and_saves_the_record(tmp_path, db_path):
    factory = _LLMFactory(_output("doi:a"))
    consultant = _consultant(tmp_path, db_path, factory)
    llm = LLM(_draft(True, ("C6", "¿Qué es el valor de uso?")))

    result = orchestrate("¿q?", _map(), llm, consultant, model="m", consultation_id=CID)

    record = result.calls[0].result
    assert record.answer.expert_id == "C6" and record.answer.question == "¿Qué es el valor de uso?"
    assert record.llm_model == "deepseek-v4-pro"  # el envoltorio deja ver provider/model
    saved = load_consult(tmp_path / "audit" / CID / expert_file("C6"))
    assert saved == record


def test_consultant_adds_consultation_id_to_every_llm_context(tmp_path, db_path):
    """Y11: el coste de un pedido se suma por `consultation_id` en `llm_calls`."""
    factory = _LLMFactory(_output("doi:a"))
    _consultant(tmp_path, db_path, factory)(_draft_assignment("C6"))

    context = factory.made[0][0].calls[0]["context"]
    assert context["consultation_id"] == CID
    assert context["task"] == "consult.answer" and context["expert_id"] == "C6"  # el de fase 04 se conserva


def test_consultant_builds_each_client_inside_its_worker_thread(tmp_path, db_path):
    """sqlite no cruza hilos: el cliente (y su conexión a `llm_calls`) se crea en el hilo que lo usa."""
    factory = _LLMFactory(_output("doi:a"))
    consultant = _consultant(tmp_path, db_path, factory)
    llm = LLM(_draft(True, ("C6", "¿a?"), ("C1", "¿b?")))

    orchestrate("¿q?", _map(), llm, consultant, model="m", consultation_id=CID)

    threads = {t for _, t in factory.made}
    assert len(factory.made) == 2 and threading.get_ident() not in threads


def test_retrieval_is_serialized(tmp_path, db_path):
    active, peak, lock = [0], [0], threading.Lock()

    class SlowStore(Store):
        def retrieve(self, query, top_k=8, filter_paper_ids=None):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            threading.Event().wait(0.05)
            with lock:
                active[0] -= 1
            return super().retrieve(query, top_k, filter_paper_ids)

    consultant = _consultant(tmp_path, db_path, _LLMFactory(_output("doi:a")), store=SlowStore())
    llm = LLM(_draft(True, ("C6", "¿a?"), ("C1", "¿b?")))
    orchestrate("¿q?", _map(), llm, consultant, model="m", consultation_id=CID)

    assert peak[0] == 1


def test_expert_without_label_fails_alone(tmp_path, db_path):
    consultant = _consultant(tmp_path, db_path, _LLMFactory(_output("doi:a")))
    llm = LLM(_draft(True, ("C6", "¿a?"), ("C2", "¿b?")))  # C2 está en el mapa pero no en las etiquetas

    result = orchestrate("¿q?", _map(), llm, consultant, model="m", consultation_id=CID)

    assert result.calls[0].error is None
    assert result.calls[1].error == "ValueError: C2 sin etiqueta de producción"
    assert json.loads((tmp_path / "audit" / CID / expert_file("C6")).read_text(encoding="utf-8"))


def _draft_assignment(expert_id):
    from redaccion.orchestrator import Assignment

    return Assignment(expert_id=expert_id, sub_question="¿Qué es el valor de uso?")


def test_expert_that_lost_all_claims_to_discards_is_not_reported_as_uncovered():
    """A12: C1 perdió sus 8 claims por copiar los chunk_id con corchetes; sus `gaps` no son la causa."""
    lost = _record(_answer("C1", "low", evidence=False, gaps="Los pasajes no usan «colonialidad»."), n_discarded=8)
    summary = summarize(_run({"C1": lost, "C3": _answer("C3")}))

    assert summary.status == "partial"
    assert summary.experts[0].n_discarded == 8
    assert summary.notices == [
        "C1: se descartaron sus 8 afirmaciones por citar chunk_id no válidos (X3); no se sabe si sus pasajes responden."
    ]


def test_all_lost_to_discards_is_failed_not_out_of_corpus():
    lost = _record(_answer("C1", "low", evidence=False, gaps="g"), n_discarded=3)
    summary = summarize(_run({"C1": lost, "C2": _answer("C2", "low", evidence=False)}))

    assert summary.status == "failed" and summary.declaration == DECLARATION_FAILED
