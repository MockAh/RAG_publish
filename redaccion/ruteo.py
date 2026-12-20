"""R4: prueba de ruteo real del Orquestador (Y14, D4).

Corre los casos de `docs/05-R4-casos.json` con el Orquestador de producción (`plan_routing`, sin
consultar Expertos) y guarda cada plan en `data/r4/routing.json` (reanudable; `--force` rehace).
Se niega a correr si los casos no están firmados: la regla de E7 y los Expertos esperados se fijan
antes de ver resultados (D4).

    python -m redaccion ruteo run
    python -m redaccion ruteo report
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from pydantic import BaseModel

from expertos.config import Settings as ExpertosSettings
from expertos.models import SynthesisMap
from redaccion.config import Settings as RedaccionSettings
from redaccion.orchestrator import RoutingPlan, make_orchestrator_client, new_consultation_id, plan_routing

CASES_PATH = Path("docs/05-R4-casos.json")
OUT_PATH = Path("data/r4/routing.json")
E7_TARGETS = ("C1", "C8")
E7_MIN_FAILURES = 2


class Expected(BaseModel):
    covered: bool
    must_include: list[str]
    must_include_one_of: list[str] = []


class Case(BaseModel):
    id: str
    target: str | None
    question: str
    expected: Expected
    basis: str


class CaseScore(BaseModel):
    case_id: str
    target: str | None
    ok: bool
    assigned: list[str]
    missing: list[str]  # esperados (must_include) que no se asignaron
    one_of_hit: bool | None  # None si el caso no tiene must_include_one_of
    extra: list[str]  # asignados que no figuran entre los esperados


def load_cases(path: Path = CASES_PATH, *, require_signed: bool = True) -> list[Case]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if require_signed and not str(doc.get("_estado", "")).startswith("FIRMADO"):
        raise SystemExit(f"{path}: los casos no están firmados (D4). Estado: {doc.get('_estado')!r}")
    return [Case.model_validate(c) for c in doc["cases"]]


def score(case: Case, plan: RoutingPlan) -> CaseScore:
    """Misma puntuación que R2 (`_score_orchestrator`), con el detalle por Experto."""
    exp = case.expected
    assigned = [a.expert_id for a in plan.assignments]
    missing = [e for e in exp.must_include if e not in assigned]
    one_of_hit = bool(set(exp.must_include_one_of) & set(assigned)) if exp.must_include_one_of else None
    expected_ids = set(exp.must_include) | set(exp.must_include_one_of)
    if plan.covered != exp.covered:
        ok = False
    elif not exp.covered:
        ok = True
    else:
        ok = 1 <= len(assigned) <= 4 and not missing and one_of_hit is not False
    return CaseScore(
        case_id=case.id, target=case.target, ok=ok, assigned=assigned, missing=missing,
        one_of_hit=one_of_hit, extra=[e for e in assigned if e not in expected_ids],
    )


def e7_verdict(scores: list[CaseScore]) -> tuple[int, bool]:
    """(fallos en casos dirigidos a C1 o C8, ¿hay causa para el aviso de `coherent`?)."""
    failures = sum(1 for s in scores if s.target in E7_TARGETS and not s.ok)
    return failures, failures >= E7_MIN_FAILURES


def run(force: bool = False) -> None:
    cases = load_cases()
    es, rs = ExpertosSettings(), RedaccionSettings()
    smap = SynthesisMap.model_validate_json(es.synthesis_map_path.read_text(encoding="utf-8"))
    client, model = make_orchestrator_client(rs, es)
    results = json.loads(OUT_PATH.read_text(encoding="utf-8")) if OUT_PATH.exists() else {}
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    for case in cases:
        if case.id in results and not force:
            continue
        try:
            plan = plan_routing(
                case.question, smap, client, model=model,
                consultation_id=f"r4-{case.id}-{new_consultation_id()}", max_experts=rs.max_experts,
            )
            results[case.id] = {"plan": json.loads(plan.model_dump_json())}
            print(f"{case.id} OK {[a.expert_id for a in plan.assignments]}")
        except Exception as exc:  # se registra y se sigue; el diagnóstico está en llm_calls.error
            results[case.id] = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
            print(f"{case.id} FAIL {results[case.id]['error'][:120]}")
        tmp = OUT_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(OUT_PATH)


def report() -> None:
    cases = load_cases()
    results = json.loads(OUT_PATH.read_text(encoding="utf-8"))
    scores: list[CaseScore] = []
    print("| caso | objetivo | acierto | asignados | faltan | de más |\n|---|---|---|---|---|---|")
    for case in cases:
        entry = results.get(case.id, {})
        if "plan" not in entry:
            print(f"| {case.id} | {case.target or '—'} | error | {entry.get('error', 'sin correr')} | | |")
            continue
        s = score(case, RoutingPlan.model_validate(entry["plan"]))
        scores.append(s)
        print(f"| {case.id} | {s.target or '—'} | {'✓' if s.ok else '✗'} | {', '.join(s.assigned)} "
              f"| {', '.join(s.missing) or '—'} | {', '.join(s.extra) or '—'} |")
    print(f"\nAciertos: {sum(s.ok for s in scores)}/{len(cases)}")
    hits, total = Counter(), Counter()
    for case, s in ((c, s) for c in cases for s in scores if s.case_id == c.id):
        for e in case.expected.must_include:
            total[e] += 1
            hits[e] += e in s.assigned
    print("\nPor Experto esperado (must_include): " + ", ".join(f"{e} {hits[e]}/{total[e]}" for e in sorted(total)))
    by_target = Counter(s.target for s in scores if s.target)
    ok_target = Counter(s.target for s in scores if s.target and s.ok)
    print("Por objetivo: " + ", ".join(f"{t} {ok_target[t]}/{by_target[t]}" for t in sorted(by_target)))
    print(f"Expertos de más (coste, Y11): {sum(len(s.extra) for s in scores)}")
    failures, cause = e7_verdict(scores)
    print(f"\nRegla E7: {failures} fallo(s) en casos dirigidos a C1/C8 → "
          f"{'hay causa para el aviso de coherent' if cause else 'no se añade el aviso'}")
