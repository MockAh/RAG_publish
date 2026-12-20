"""Orquestador 1/2 (R3): lee el mapa (C4), descompone el encargo y asigna 1–4 Expertos.

Regla de la spec: el Orquestador no hace retrieval ni lee papers; solo conoce el mapa. Una sola
llamada al LLM por pedido (tope Y11). Prompt y schema vienen de R2 sin cambios de fondo: con
ellos `deepseek-v4-pro` dio 10/10 (A9), y cambiarlos invalidaría esa medición.

El código valida lo que el prompt solo puede pedir y registra todo lo que descarta (patrón X3/Y5);
nada se repara:

- `expert_id` fuera del mapa → descartado (`unknown_expert`).
- Sub-pregunta vacía → descartada (`empty_sub_question`).
- `expert_id` repetido → una sola sub-pregunta por Experto; la repetida se descarta (`duplicate_expert`).
- Más de `max_experts` válidos → se conservan los primeros; el resto se descarta (`over_max_experts`).
- `covered=false` con asignaciones → prevalece la declaración; las asignaciones se descartan (`not_covered`).
- `covered=true` sin ninguna asignación válida → declaración de nivel 1 con su propia causa
  (`no_valid_assignments`), para que R14 la distinga de un «no cubre» genuino (`declared_by_llm`).

Nivel 1 de Y10: si el plan no cubre la pregunta, `orchestrate` no llama a ningún Experto. Si cubre,
consulta a los asignados en paralelo (R4), cada uno en su hilo; la consulta concreta entra como función
inyectada (`redaccion.consultation.ExpertConsultant` en producción). Un Experto que falla no tumba a
los demás: su error queda en su `ExpertCall`. El nivel 2 de Y10 lo decide `redaccion.consultation`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, model_validator

from expertos.config import Settings as ExpertosSettings
from expertos.llm import ClaudeClient, DeepSeekClient, LLMClient
from expertos.models import SynthesisMap
from expertos.synthesis_map import map_text
from redaccion.config import Settings as RedaccionSettings
from redaccion.persistence import consultation_dir, save_record

R = TypeVar("R")

logger = logging.getLogger(__name__)

ROUTING_FILENAME = "routing.json"

# Igual al `ORCHESTRATOR_SYSTEM` de `redaccion/sondeo.py` (R2, A9). No se edita sin volver a medir.
ORCHESTRATOR_SYSTEM = """Eres el Orquestador de un sistema de redacción académica sobre un corpus cerrado.
No lees papers ni haces búsquedas: solo conoces el MAPA de Expertos que sigue. Cada Experto
responde únicamente sobre su parte del corpus.

Recibes una pregunta o encargo.
- Si el mapa no lo cubre, responde covered=false, assignments vacío, y en note di qué faltaría
  ingerir en el corpus.
- Si lo cubre, responde covered=true y asigna entre 1 y 4 Expertos, cada uno con una
  sub-pregunta concreta para su parte del corpus. Usa solo expert_id que aparezcan en el mapa.
  En note, una frase sobre el reparto.

MAPA:
{map_text}"""

DECLARATION_NOT_COVERED = (
    "El mapa del corpus no cubre esta pregunta, así que no se consultó a ningún Experto. "
    "Para responderla haría falta ampliar el corpus con una nueva ingesta."
)
# Con `no_valid_assignments` la `note` del LLM decía que sí cubría: no se muestra al usuario.
DECLARATION_NO_VALID = (
    "El Orquestador no produjo ninguna asignación válida a los Expertos del mapa, así que no se "
    "consultó a ninguno. Puede que el corpus no cubra la pregunta; conviene reformularla o ampliar el corpus."
)


class Assignment(BaseModel):
    """Una sub-pregunta para un Experto del mapa."""

    expert_id: str
    sub_question: str


class RoutingDraft(BaseModel):
    """Salida del LLM (mismo schema que `OrchestratorOutput` de R2)."""

    covered: bool
    assignments: list[Assignment]
    note: str


DiscardCause = Literal["unknown_expert", "empty_sub_question", "duplicate_expert", "over_max_experts", "not_covered"]
OutOfMapCause = Literal["declared_by_llm", "no_valid_assignments"]


class DiscardedAssignment(BaseModel):
    expert_id: str
    sub_question: str
    cause: DiscardCause


class RoutingPlan(BaseModel):
    """Plan de ruteo de un pedido, tal como queda en la auditoría (modelo interno, no contrato).

    `draft` conserva la salida cruda del LLM; `assignments` y `discarded` son lo que decidió el código.
    """

    consultation_id: str
    question: str
    model: str
    map_run_id: str
    created_at: datetime
    draft: RoutingDraft
    assignments: list[Assignment]
    discarded: list[DiscardedAssignment]
    out_of_map: OutOfMapCause | None
    declaration: str | None  # texto para el usuario cuando el mapa no cubre (nivel 1 de Y10)

    @property
    def covered(self) -> bool:
        return self.out_of_map is None

    @model_validator(mode="after")
    def _consistent(self) -> "RoutingPlan":
        if self.covered == (not self.assignments):
            raise ValueError("un plan cubierto necesita asignaciones, y uno no cubierto no puede tenerlas")
        if (self.declaration is None) != self.covered:
            raise ValueError("la declaración va solo, y siempre, en un plan no cubierto")
        ids = [a.expert_id for a in self.assignments]
        if len(set(ids)) != len(ids):
            raise ValueError(f"expert_id repetido en el plan: {ids}")
        return self


@dataclass(frozen=True)
class ExpertCall(Generic[R]):
    """Resultado de consultar a un Experto: `result` o `error` (tipo y mensaje), nunca ambos."""

    assignment: Assignment
    result: R | None
    error: str | None


@dataclass(frozen=True)
class OrchestrationResult(Generic[R]):
    """Plan + una `ExpertCall` por asignación, en el orden del plan (vacío si el plan no cubre).
    No se persiste entero: el plan va a `routing.json` y cada consulta, a su propia auditoría."""

    plan: RoutingPlan
    calls: list[ExpertCall[R]]


def build_orchestrator_prompt(synthesis_map: SynthesisMap) -> str:
    """Prompt de sistema con el mapa completo, en el mismo texto que se persiste y se midió (N11, A25)."""
    return ORCHESTRATOR_SYSTEM.format(map_text=map_text(synthesis_map))


def new_consultation_id(now: datetime | None = None) -> str:
    """`AAAAMMDDTHHMMSSZ-xxxxxxxx`: ordena por fecha y sirve de nombre de directorio."""
    now = now or datetime.now(timezone.utc)
    return f"{now:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"


def validate_routing(
    draft: RoutingDraft, valid_ids: set[str], max_experts: int
) -> tuple[list[Assignment], list[DiscardedAssignment], OutOfMapCause | None]:
    """Aplica las reglas del docstring del módulo. Devuelve (asignaciones, descartadas, causa de nivel 1)."""
    discarded: list[DiscardedAssignment] = []

    def discard(a: Assignment, cause: DiscardCause) -> None:
        discarded.append(DiscardedAssignment(expert_id=a.expert_id, sub_question=a.sub_question, cause=cause))

    if not draft.covered:
        for a in draft.assignments:
            discard(a, "not_covered")
        return [], discarded, "declared_by_llm"

    kept: list[Assignment] = []
    for a in draft.assignments:
        if a.expert_id not in valid_ids:
            discard(a, "unknown_expert")
        elif not a.sub_question.strip():
            discard(a, "empty_sub_question")
        elif any(k.expert_id == a.expert_id for k in kept):
            discard(a, "duplicate_expert")
        elif len(kept) >= max_experts:
            discard(a, "over_max_experts")
        else:
            kept.append(Assignment(expert_id=a.expert_id, sub_question=a.sub_question.strip()))
    return kept, discarded, (None if kept else "no_valid_assignments")


def plan_routing(
    question: str,
    synthesis_map: SynthesisMap,
    llm_client: LLMClient,
    *,
    model: str,
    consultation_id: str,
    max_experts: int = 4,
) -> RoutingPlan:
    """Una llamada al LLM y validación por código. No escribe en disco: ver `save_routing_plan`.

    Un `LLMOutputError` se propaga: con tope de 1 llamada (Y11) no hay segundo intento, y el
    fallo queda en `llm_calls`.
    """
    question = question.strip()
    if not question:
        raise ValueError("la pregunta está vacía")
    draft = llm_client.complete_json(
        build_orchestrator_prompt(synthesis_map),
        question,
        RoutingDraft,
        context={"task": "orchestrator", "consultation_id": consultation_id},
    )
    valid_ids = {e.expert_id for e in synthesis_map.entries}
    assignments, discarded, out_of_map = validate_routing(draft, valid_ids, max_experts)
    declaration = {
        None: None,
        "declared_by_llm": f"{DECLARATION_NOT_COVERED} {draft.note.strip()}".strip(),
        "no_valid_assignments": DECLARATION_NO_VALID,
    }[out_of_map]
    return RoutingPlan(
        consultation_id=consultation_id,
        question=question,
        model=model,
        map_run_id=synthesis_map.run_id,
        created_at=datetime.now(timezone.utc),
        draft=draft,
        assignments=assignments,
        discarded=discarded,
        out_of_map=out_of_map,
        declaration=declaration,
    )


def consult_in_parallel(assignments: list[Assignment], ask_expert: Callable[[Assignment], R]) -> list[ExpertCall[R]]:
    """Un hilo por asignación (son ≤ 4, Y11). El orden de salida es el de `assignments`.

    Se captura cualquier excepción de un Experto: queda registrada con su tipo y no se reintenta
    (los reintentos ante 429/5xx ya los hace el cliente LLM).
    """
    if not assignments:
        return []

    def one(a: Assignment) -> ExpertCall[R]:
        try:
            return ExpertCall(assignment=a, result=ask_expert(a), error=None)
        except Exception as exc:  # se registra y se sigue: el pedido decide con lo que haya
            logger.warning("%s: la consulta falló: %s", a.expert_id, exc)
            return ExpertCall(assignment=a, result=None, error=f"{type(exc).__name__}: {exc}")

    with ThreadPoolExecutor(max_workers=len(assignments), thread_name_prefix="experto") as pool:
        return list(pool.map(one, assignments))


def orchestrate(
    question: str,
    synthesis_map: SynthesisMap,
    llm_client: LLMClient,
    ask_expert: Callable[[Assignment], R],
    *,
    model: str,
    consultation_id: str,
    max_experts: int = 4,
) -> OrchestrationResult[R]:
    """Ruteo + consulta en paralelo. Nivel 1 de Y10: si el plan no cubre, `ask_expert` no se llama."""
    plan = plan_routing(
        question, synthesis_map, llm_client, model=model, consultation_id=consultation_id, max_experts=max_experts
    )
    calls = consult_in_parallel(plan.assignments, ask_expert) if plan.covered else []
    return OrchestrationResult(plan=plan, calls=calls)


def save_routing_plan(plan: RoutingPlan, audit_dir: Path) -> Path:
    """`{audit_dir}/{consultation_id}/routing.json`, escritura atómica y sin pisar."""
    return save_record(plan, consultation_dir(audit_dir, plan.consultation_id) / ROUTING_FILENAME)


def make_orchestrator_client(rs: RedaccionSettings, es: ExpertosSettings) -> tuple[LLMClient, str]:
    """Cliente del Orquestador según `REDACCION_ORCHESTRATOR_PROVIDER`, y el nombre del modelo."""
    if rs.orchestrator_provider == "anthropic":
        if rs.anthropic_api_key is None:
            raise ValueError("REDACCION_ORCHESTRATOR_PROVIDER=anthropic exige REDACCION_ANTHROPIC_API_KEY")
        model = rs.orchestrator_model_anthropic
        client: LLMClient = ClaudeClient(
            api_key=rs.anthropic_api_key.get_secret_value(),
            model=model,
            rpm=rs.orchestrator_rpm,
            db_path=es.db_path,
            max_retries=es.llm_max_retries,
        )
        return client, model
    if es.deepseek_api_key is None:
        raise ValueError("REDACCION_ORCHESTRATOR_PROVIDER=deepseek exige EXPERTOS_DEEPSEEK_API_KEY")
    model = rs.orchestrator_model_deepseek
    # v4-pro razona y el razonamiento cuenta como salida (A18): mismo tope que la síntesis.
    client = DeepSeekClient(
        api_key=es.deepseek_api_key.get_secret_value(),
        model=model,
        rpm=rs.orchestrator_rpm,
        db_path=es.db_path,
        max_retries=es.llm_max_retries,
        base_url=es.deepseek_base_url,
        max_tokens=es.deepseek_max_tokens_synthesis,
    )
    return client, model
