"""Orquestador 2/2 (R4): consulta real a los Expertos y niveles de Y10.

`ExpertConsultant` es el `ask_expert` de producción: llama a `expertos.consult.answer_question`
(fase 04, sin tocarla) y guarda cada `ConsultRecord` en la auditoría del pedido.

- Un cliente LLM y un `Storage` por llamada: se crean dentro del hilo, porque las conexiones
  sqlite (registro `llm_calls`, papers) no cruzan hilos.
- El retrieval (Chroma + embedder, local) va serializado con un candado; lo lento, la llamada al
  LLM, corre en paralelo.
- `consultation_id` se añade al `context` de cada llamada con un envoltorio del cliente (Y11), sin
  cambiar `answer_question`.

Clasificación (decisión del usuario, 2026-12-18): un Experto **aporta** si devuelve evidencia y su
`confidence` no es `low`. `confidence` es juicio del LLM, no un umbral (regla 7), y es justo lo que
N13 midió: 45/45 trampas en `low` (5 de ellas con evidencia parcial) y 18/18 controles en `high` o
`medium`. Estados del pedido:

- `out_of_map`: nivel 1 de Y10 (el Orquestador no asignó a nadie).
- `out_of_corpus`: nivel 2. Todos los consultados respondieron y ninguno aporta: se declara, se
  listan sus `gaps` y no se llama al Redactor.
- `partial`: caso intermedio. Se redacta con los que aportan y se avisan los `gaps` de los demás.
- `complete`: todos aportan.
- `failed`: ninguno aporta y alguno falló o perdió todas sus claims por descarte (A12). No se
  declara «fuera de corpus»: no se sabe.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, model_validator

from biblioteca.models import ScoredChunk
from expertos.consult import DEFAULT_TOP_K, ConsultRecord, answer_question
from expertos.inspection import PaperLookup
from expertos.labeling import ClusterLabel
from expertos.llm import LLMClient
from expertos.models import ExpertAnswer
from expertos.synthesis import Retriever
from redaccion.orchestrator import Assignment, ExpertCall, OrchestrationResult
from redaccion.persistence import consultation_dir, save_record

SUMMARY_FILENAME = "consultation.json"

DECLARATION_OUT_OF_CORPUS = (
    "Los Expertos consultados no encontraron en el corpus pasajes que respondan a esta pregunta, "
    "así que no se redactó ninguna sección. Para responderla haría falta ampliar el corpus con una nueva ingesta."
)
DECLARATION_FAILED = (
    "No se pudo completar la consulta: ningún Experto aportó evidencia y al menos uno falló "
    "o vio descartadas todas sus afirmaciones. "
    "No se puede afirmar que el corpus no cubra la pregunta."
)

ExpertStatus = Literal["contributes", "no_evidence", "failed"]
ConsultationStatus = Literal["out_of_map", "out_of_corpus", "partial", "complete", "failed"]


def expert_file(expert_id: str) -> str:
    return f"expert-{expert_id}.json"


def contributes(answer: ExpertAnswer) -> bool:
    """Regla de Y10 fijada en R4: evidencia y `confidence` distinta de `low`."""
    return bool(answer.evidence) and answer.confidence != "low"


class ExpertOutcome(BaseModel):
    expert_id: str
    sub_question: str
    status: ExpertStatus
    confidence: Literal["high", "medium", "low"] | None
    n_evidence: int
    n_discarded: int  # claims que el código descartó (X3): sin ellas, «sin evidencia» no es lo que dijo el LLM
    gaps: str | None
    error: str | None

    @model_validator(mode="after")
    def _consistent(self) -> "ExpertOutcome":
        if (self.status == "failed") != (self.error is not None):
            raise ValueError(f"{self.expert_id}: `error` va solo, y siempre, con status=failed")
        if self.status == "failed" and (self.confidence is not None or self.n_evidence or self.n_discarded):
            raise ValueError(f"{self.expert_id}: un Experto que falló no tiene respuesta")
        return self


class ConsultationSummary(BaseModel):
    """Qué pasó con el pedido hasta antes del Redactor (modelo interno; auditoría en `consultation.json`)."""

    consultation_id: str
    question: str
    status: ConsultationStatus
    experts: list[ExpertOutcome]
    declaration: str | None  # al usuario, cuando no se redacta
    notices: list[str]  # caso intermedio: huecos y fallos de los que no aportan

    @property
    def goes_to_writer(self) -> bool:
        return self.status in ("partial", "complete")

    @model_validator(mode="after")
    def _consistent(self) -> "ConsultationSummary":
        if self.goes_to_writer == (self.declaration is not None):
            raise ValueError("la declaración va solo, y siempre, cuando no se redacta")
        return self


def _outcome(call: ExpertCall[ConsultRecord]) -> ExpertOutcome:
    a = call.assignment
    if call.result is None:
        return ExpertOutcome(
            expert_id=a.expert_id, sub_question=a.sub_question, status="failed",
            confidence=None, n_evidence=0, n_discarded=0, gaps=None, error=call.error,
        )
    answer = call.result.answer
    return ExpertOutcome(
        expert_id=a.expert_id,
        sub_question=a.sub_question,
        status="contributes" if contributes(answer) else "no_evidence",
        confidence=answer.confidence,
        n_evidence=len(answer.evidence),
        n_discarded=len(call.result.discarded),
        gaps=answer.gaps,
        error=None,
    )


def _notice(o: ExpertOutcome) -> str:
    if o.status == "failed":
        return f"{o.expert_id}: la consulta falló ({o.error})."
    if o.n_evidence == 0 and o.n_discarded:
        # A12: no es que el corpus no cubra; el código descartó lo que el Experto afirmó.
        return (f"{o.expert_id}: se descartaron sus {o.n_discarded} afirmaciones por citar chunk_id no válidos "
                f"(X3); no se sabe si sus pasajes responden.")
    return f"{o.expert_id}: {o.gaps or 'sin evidencia que responda'}"


def summarize(result: OrchestrationResult[ConsultRecord]) -> ConsultationSummary:
    """Aplica los niveles de Y10 al resultado del Orquestador."""
    plan = result.plan
    base = {"consultation_id": plan.consultation_id, "question": plan.question}
    if not plan.covered:
        return ConsultationSummary(**base, status="out_of_map", experts=[], declaration=plan.declaration, notices=[])

    outcomes = [_outcome(c) for c in result.calls]
    others = [o for o in outcomes if o.status != "contributes"]
    if len(others) < len(outcomes):
        status: ConsultationStatus = "partial" if others else "complete"
        return ConsultationSummary(
            **base, status=status, experts=outcomes, declaration=None, notices=[_notice(o) for o in others]
        )
    if any(o.status == "failed" or (o.n_evidence == 0 and o.n_discarded) for o in outcomes):
        return ConsultationSummary(
            **base, status="failed", experts=outcomes, declaration=DECLARATION_FAILED, notices=[_notice(o) for o in others]
        )
    gaps = " ".join(_notice(o) for o in outcomes)
    return ConsultationSummary(
        **base, status="out_of_corpus", experts=outcomes,
        declaration=f"{DECLARATION_OUT_OF_CORPUS} {gaps}", notices=[_notice(o) for o in others],
    )


def answers_for_writer(result: OrchestrationResult[ConsultRecord]) -> list[ExpertAnswer]:
    """Solo las respuestas que aportan (Y10); el Redactor (R5) no ve las demás."""
    return [c.result.answer for c in result.calls if c.result is not None and contributes(c.result.answer)]


def save_summary(summary: ConsultationSummary, audit_dir: Path) -> Path:
    return save_record(summary, consultation_dir(audit_dir, summary.consultation_id) / SUMMARY_FILENAME)


class _TaggedClient:
    """Envoltorio que añade campos fijos al `context` de cada llamada (Y11: `consultation_id`)."""

    def __init__(self, inner: LLMClient, extra: Mapping[str, str]) -> None:
        self._inner = inner
        self._extra = dict(extra)

    def complete_json(self, system, user, schema, *, context=None):  # noqa: ANN001 — firma de LLMClient
        return self._inner.complete_json(system, user, schema, context={**(context or {}), **self._extra})

    def __getattr__(self, name: str) -> Any:  # `provider` y `model` para el ConsultRecord
        return getattr(self._inner, name)


class _LockedRetriever:
    """Serializa el retrieval: Chroma y el embedder se comparten entre hilos."""

    def __init__(self, inner: Retriever, lock: threading.Lock) -> None:
        self._inner, self._lock = inner, lock

    def retrieve(self, query: str, top_k: int = 8, filter_paper_ids: list[str] | None = None) -> list[ScoredChunk]:
        with self._lock:
            return self._inner.retrieve(query, top_k=top_k, filter_paper_ids=filter_paper_ids)


class ExpertConsultant:
    """`ask_expert` de producción: `answer_question` + auditoría en `{audit_dir}/{consultation_id}/`."""

    def __init__(
        self,
        *,
        consultation_id: str,
        audit_dir: Path,
        labels: Mapping[str, ClusterLabel],
        chunk_store: Retriever,
        client_factory: Callable[[], LLMClient],
        storage_factory: Callable[[], PaperLookup],
        run_id: str,
        db_path: Path,
        top_k: int = DEFAULT_TOP_K,
    ) -> None:
        self.consultation_id = consultation_id
        self.dir = consultation_dir(audit_dir, consultation_id)
        self.labels = labels
        self.retriever = _LockedRetriever(chunk_store, threading.Lock())
        self.client_factory = client_factory
        self.storage_factory = storage_factory
        self.run_id = run_id
        self.db_path = db_path
        self.top_k = top_k

    def __call__(self, assignment: Assignment) -> ConsultRecord:
        label = self.labels.get(assignment.expert_id)
        if label is None:
            raise ValueError(f"{assignment.expert_id} sin etiqueta de producción")
        client = _TaggedClient(self.client_factory(), {"consultation_id": self.consultation_id})
        record = answer_question(
            assignment.expert_id,
            assignment.sub_question,
            label,
            client,
            self.retriever,
            run_id=self.run_id,
            db_path=self.db_path,
            excavador_storage=self.storage_factory(),
            top_k=self.top_k,
        )
        save_record(record, self.dir / expert_file(assignment.expert_id))
        return record
