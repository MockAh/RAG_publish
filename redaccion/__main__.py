"""CLI de Redacción. Por ahora solo `route` (R3): ruteo de una pregunta, sin consultar Expertos.

Desde la raíz del repo:

    python -m redaccion route "¿Qué entiende Echeverría por blanquitud?"

Guarda el plan en `{REDACCION_AUDIT_DIR}/{consultation_id}/routing.json`. El CLI de extremo a
extremo es de R10.
"""

import argparse
import sys

from expertos.config import Settings as ExpertosSettings
from expertos.models import SynthesisMap
from redaccion.config import Settings as RedaccionSettings
from redaccion.orchestrator import make_orchestrator_client, new_consultation_id, plan_routing, save_routing_plan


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m redaccion", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    route = sub.add_parser("route", help="Rutea una pregunta con el Orquestador (no consulta Expertos)")
    route.add_argument("question")
    args = parser.parse_args(argv)
    if args.command == "route":
        return _route(args.question)
    return 2


if __name__ == "__main__":
    sys.exit(main())
