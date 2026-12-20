"""CLI de Redacción (provisional hasta R10, que hace el de extremo a extremo).

Desde la raíz del repo:

    python -m redaccion route "¿Qué entiende Echeverría por blanquitud?"     # R3: solo ruteo
    python -m redaccion consult "¿Qué entiende Echeverría por blanquitud?"   # R4: ruteo + Expertos + Y10
    python -m redaccion ruteo run | report                                   # R4: prueba de ruteo (Y14)

Auditoría en `{REDACCION_AUDIT_DIR}/{consultation_id}/` (`routing.json`, `expert-*.json`,
`consultation.json`).
"""

import argparse
import sys
from functools import partial

from biblioteca.store import ChunkStore
from excavador.storage import Storage
from expertos.config import Settings as ExpertosSettings
from expertos.labeling import load_labels
from expertos.llm import make_client
from expertos.models import SynthesisMap
from redaccion import ruteo
from redaccion.config import Settings as RedaccionSettings
from redaccion.consultation import ExpertConsultant, save_summary, summarize
from redaccion.orchestrator import (
    make_orchestrator_client,
    new_consultation_id,
    orchestrate,
    plan_routing,
    save_routing_plan,
)


def _route(question: str) -> int:
    es, rs = ExpertosSettings(), RedaccionSettings()
    smap = SynthesisMap.model_validate_json(es.synthesis_map_path.read_text(encoding="utf-8"))
    client, model = make_orchestrator_client(rs, es)
    plan = plan_routing(
        question, smap, client, model=model, consultation_id=new_consultation_id(), max_experts=rs.max_experts
    )
    path = save_routing_plan(plan, rs.audit_dir)
    print(f"consultation_id: {plan.consultation_id}  ({model})")
    if plan.covered:
        for a in plan.assignments:
            print(f"  {a.expert_id}: {a.sub_question}")
    else:
        print(f"  fuera del mapa ({plan.out_of_map}): {plan.declaration}")
    for d in plan.discarded:
        print(f"  descartada [{d.cause}] {d.expert_id}: {d.sub_question}")
    print(f"auditoría: {path}")
    return 0


def _consult(question: str) -> int:
    es, rs = ExpertosSettings(), RedaccionSettings()
    smap = SynthesisMap.model_validate_json(es.synthesis_map_path.read_text(encoding="utf-8"))
    client, model = make_orchestrator_client(rs, es)
    cid = new_consultation_id()
    consultant = ExpertConsultant(
        consultation_id=cid,
        audit_dir=rs.audit_dir,
        labels=load_labels(es.cluster_labels_path, es.cluster_run_id),
        chunk_store=ChunkStore(es.chroma_dir),
        client_factory=partial(make_client, "synthesis", es),
        storage_factory=partial(Storage, es.db_path),
        run_id=es.cluster_run_id,
        db_path=es.db_path,
    )
    result = orchestrate(question, smap, client, consultant, model=model, consultation_id=cid, max_experts=rs.max_experts)
    save_routing_plan(result.plan, rs.audit_dir)
    summary = summarize(result)
    path = save_summary(summary, rs.audit_dir)
    print(f"consultation_id: {cid}  estado: {summary.status}")
    for o in summary.experts:
        print(f"  {o.expert_id} [{o.status}] confidence={o.confidence} evidencia={o.n_evidence}  {o.sub_question}")
    if summary.declaration:
        print(f"  declaración: {summary.declaration}")
    for n in summary.notices:
        print(f"  aviso: {n}")
    print(f"auditoría: {path.parent}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m redaccion", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    route = sub.add_parser("route", help="Rutea una pregunta con el Orquestador (no consulta Expertos)")
    route.add_argument("question")
    consult = sub.add_parser("consult", help="Ruteo + consulta a los Expertos + niveles de Y10 (sin Redactor)")
    consult.add_argument("question")
    rt = sub.add_parser("ruteo", help="Prueba de ruteo de R4 sobre docs/05-R4-casos.json (exige casos firmados)")
    rt.add_argument("action", choices=["run", "report"])
    rt.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "route":
        return _route(args.question)
    if args.command == "consult":
        return _consult(args.question)
    if args.action == "run":
        ruteo.run(force=args.force)
    else:
        ruteo.report()
    return 0


if __name__ == "__main__":
    sys.exit(main())
