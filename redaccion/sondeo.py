"""R2 de fase 05: sondeo comparativo de proveedores para Verificador y Orquestador.

Corre los casos de `docs/05-R2-casos.json` contra cada modelo candidato con los mismos prompts y
guarda cada respuesta en `data/r2/{puesto}/{modelo}.json` (reanudable: un caso ya respondido no se
repite; `--force` lo rehace). Toda llamada queda en `llm_calls` con `context.task="R2-sondeo"`.

Herramienta de medición de R2, no código de producción: los prompts definitivos del Verificador y
del Orquestador se escriben en sus micro-tareas. Uso, desde la raíz del repo:

    python -m redaccion.sondeo verifier gemini-3.6-flash claude-haiku-5-5
    python -m redaccion.sondeo orchestrator deepseek-v4-pro claude-sonnet-5-5
    python -m redaccion.sondeo report
"""

import argparse
import json
import sqlite3
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from biblioteca.store import ChunkStore
from expertos.config import Settings as ExpertosSettings
from expertos.llm import ClaudeClient, DeepSeekClient, GeminiClient, LLMClient
from expertos.models import SynthesisMap
from expertos.synthesis_map import map_text
from redaccion.config import Settings as RedaccionSettings

CASES_PATH = Path("docs/05-R2-casos.json")
OUT_DIR = Path("data/r2")

# USD por 1M de tokens (entrada, salida), consultados el 2026-11-07 (Gemini, Y2) y 2026-11-03 (Claude).
# DeepSeek sin precio anotado en el repo: se reportan solo tokens.
PRICES: dict[str, tuple[float, float]] = {
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.8-flash": (0.75, 3.75),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}


class VerifierOutput(BaseModel):
    verdict: Literal["ok", "not_entailed", "scope_mismatch"]
    reason: str


class Assignment(BaseModel):
    expert_id: str
    sub_question: str


class OrchestratorOutput(BaseModel):
    covered: bool
    assignments: list[Assignment]
    note: str


VERIFIER_SYSTEM = """Eres el Verificador de un sistema de redacción académica con citas verificables.
Recibes una ORACIÓN redactada y el PASAJE que la cita, con su FUENTE (autores, año, título).
Juzga si el pasaje, leído tal cual, sustenta la oración tal como está escrita, incluida la
atribución: quién sostiene qué.

Veredictos:
- ok: el pasaje sustenta la oración.
- scope_mismatch: el pasaje respalda una versión más acotada, pero la oración la generaliza o la
  refuerza (población, condiciones, magnitud o grado de certeza).
- not_entailed: el pasaje no sustenta la oración, la contradice, o la tesis es de otra persona
  distinta de la que la oración nombra.

No uses conocimiento externo al pasaje y la fuente. No reescribas la oración.
reason: una o dos frases que expliquen el veredicto."""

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


def _make_client(model: str, es: ExpertosSettings, rs: RedaccionSettings) -> LLMClient:
    if model.startswith("claude"):
        if rs.anthropic_api_key is None:
            raise SystemExit("Falta REDACCION_ANTHROPIC_API_KEY en .env")
        return ClaudeClient(api_key=rs.anthropic_api_key.get_secret_value(), model=model, rpm=20, db_path=es.db_path)
    if model.startswith("gemini"):
        return GeminiClient(
            api_key=es.gemini_api_key.get_secret_value(), model=model, rpm=5, db_path=es.db_path, max_retries=3
        )
    if model.startswith("deepseek"):
        if es.deepseek_api_key is None:
            raise SystemExit("Falta EXPERTOS_DEEPSEEK_API_KEY en .env")
        return DeepSeekClient(
            api_key=es.deepseek_api_key.get_secret_value(),
            model=model,
            rpm=10,
            db_path=es.db_path,
            max_retries=3,
            base_url=es.deepseek_base_url,
            max_tokens=es.deepseek_max_tokens_synthesis,
        )
    raise SystemExit(f"Modelo sin proveedor conocido: {model!r}")


def _source_header(conn: sqlite3.Connection, paper_id: str) -> str:
    row = conn.execute("SELECT title, authors, year FROM papers WHERE paper_id = ?", (paper_id,)).fetchone()
    if row is None:
        return f"FUENTE: {paper_id} (sin metadatos)"
    title, authors, year = row
    return f"FUENTE: {', '.join(json.loads(authors or '[]'))} ({year}). {title.rstrip('.')}."


def _verifier_prompts(cases: list[dict], es: ExpertosSettings) -> dict[str, tuple[str, str]]:
    store = ChunkStore(es.chroma_dir)
    conn = sqlite3.connect(es.db_path)
    prompts = {}
    for case in cases:
        chunk = store.get_chunk(case["chunk_id"])
        if chunk is None:
            raise SystemExit(f"{case['id']}: chunk_id inexistente {case['chunk_id']!r}")
        user = f"ORACIÓN: {case['sentence']}\n\n{_source_header(conn, chunk.paper_id)}\nPASAJE:\n{chunk.text}"
        prompts[case["id"]] = (VERIFIER_SYSTEM, user)
    return prompts


def _orchestrator_prompts(cases: list[dict], es: ExpertosSettings) -> dict[str, tuple[str, str]]:
    smap = SynthesisMap.model_validate_json(es.synthesis_map_path.read_text(encoding="utf-8"))
    system = ORCHESTRATOR_SYSTEM.format(map_text=map_text(smap))
    return {case["id"]: (system, case["question"]) for case in cases}


def run(role: str, models: list[str], force: bool) -> None:
    es, rs = ExpertosSettings(), RedaccionSettings()
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))[role]
    if role == "verifier":
        prompts, schema = _verifier_prompts(cases, es), VerifierOutput
    else:
        prompts, schema = _orchestrator_prompts(cases, es), OrchestratorOutput
    for model in models:
        client = _make_client(model, es, rs)
        path = OUT_DIR / role / f"{model}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        results = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for case in cases:
            cid = case["id"]
            if cid in results and "output" in results[cid] and not force:
                continue
            system, user = prompts[cid]
            start = time.monotonic()
            try:
                out = client.complete_json(system, user, schema, context={"task": "R2-sondeo", "role": role, "case": cid})
                results[cid] = {"output": out.model_dump(), "seconds": round(time.monotonic() - start, 1)}
                print(f"{model} {cid} OK {results[cid]['seconds']}s")
            except Exception as exc:  # se registra y se sigue: un fallo de un caso no tumba la corrida
                results[cid] = {"error": f"{type(exc).__name__}: {str(exc)[:300]}", "seconds": round(time.monotonic() - start, 1)}
                print(f"{model} {cid} FAIL {results[cid]['error'][:120]}")
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)


def _score_verifier(case: dict, out: dict) -> tuple[bool, bool]:
    """(veredicto exacto, binario ok/fallo correcto)."""
    exact = out["verdict"] == case["expected"]
    binary = (out["verdict"] == "ok") == (case["expected"] == "ok")
    return exact, binary


def _score_orchestrator(case: dict, out: dict, valid_ids: set[str]) -> bool:
    exp = case["expected"]
    ids = [a["expert_id"] for a in out["assignments"]]
    if out["covered"] != exp["covered"]:
        return False
    if not exp["covered"]:
        return not ids
    ok = 1 <= len(ids) <= 4 and set(ids) <= valid_ids and set(exp["must_include"]) <= set(ids)
    if "must_include_one_of" in exp:
        ok = ok and bool(set(exp["must_include_one_of"]) & set(ids))
    return ok


def _usage(conn: sqlite3.Connection, role: str, model: str) -> tuple[int, int, int, int]:
    """(llamadas, fallidas, tokens entrada, tokens salida) de la corrida en `llm_calls`."""
    row = conn.execute(
        "SELECT COUNT(*), SUM(ok = 0), COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0) FROM llm_calls"
        " WHERE model = ? AND json_extract(context, '$.task') = 'R2-sondeo' AND json_extract(context, '$.role') = ?",
        (model, role),
    ).fetchone()
    return row[0], row[1] or 0, row[2], row[3]


def report() -> None:
    es = ExpertosSettings()
    all_cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    smap = SynthesisMap.model_validate_json(es.synthesis_map_path.read_text(encoding="utf-8"))
    valid_ids = {e.expert_id for e in smap.entries}
    conn = sqlite3.connect(es.db_path)
    for role in ("verifier", "orchestrator"):
        cases = all_cases[role]
        print(f"\n## {role}\n")
        header = "| modelo | " + ("exacto | binario" if role == "verifier" else "acierto") + " | errores | s/caso | llamadas (fallidas) | tok in/out | USD |"
        print(header)
        print("|" + "---|" * (header.count("|") - 1))
        misses: list[str] = []
        for path in sorted((OUT_DIR / role).glob("*.json")):
            model = path.stem
            results = json.loads(path.read_text(encoding="utf-8"))
            answered = [c for c in cases if "output" in results.get(c["id"], {})]
            errors = len(cases) - len(answered)
            secs = [results[c["id"]]["seconds"] for c in answered]
            if role == "verifier":
                scores = [_score_verifier(c, results[c["id"]]["output"]) for c in answered]
                hit = f"{sum(s[0] for s in scores)}/{len(cases)} | {sum(s[1] for s in scores)}/{len(cases)}"
                for c, s in zip(answered, scores):
                    if not s[0]:
                        misses.append(f"{model} {c['id']}: esperado {c['expected']}, dio {results[c['id']]['output']['verdict']}")
            else:
                scores = [_score_orchestrator(c, results[c["id"]]["output"], valid_ids) for c in answered]
                hit = f"{sum(scores)}/{len(cases)}"
                for c, s in zip(answered, scores):
                    if not s:
                        o = results[c["id"]]["output"]
                        misses.append(f"{model} {c['id']}: covered={o['covered']} ids={[a['expert_id'] for a in o['assignments']]}")
            calls, failed, tin, tout = _usage(conn, role, model)
            price = PRICES.get(model)
            usd = f"{(tin * price[0] + tout * price[1]) / 1e6:.4f}" if price else "—"
            avg = f"{sum(secs) / len(secs):.1f}" if secs else "—"
            print(f"| {model} | {hit} | {errors} | {avg} | {calls} ({failed}) | {tin}/{tout} | {usd} |")
        if misses:
            print("\nDesacuerdos con lo esperado:")
            for m in misses:
                print(f"- {m}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("role", choices=["verifier", "orchestrator", "report"])
    parser.add_argument("models", nargs="*")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.role == "report":
        report()
    else:
        run(args.role, args.models, args.force)


if __name__ == "__main__":
    main()
