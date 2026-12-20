# 05 · Registro de consideraciones — Orquestador + Redactor + Verificador

> Compañero del plan de micro-tareas (`05-PLAN-MICROTAREAS-CONSULTA.md`).
> Recoge hallazgos, deuda aceptada y herencias entre micro-tareas.
> Estado: **fase en curso** · R0 firmada (2026-11-07), R1 firmada (2026-11-15), R2 firmada (2026-12-03), R3 firmada (2026-12-18), R4 firmada (2026-12-20), plan v1.

---

## A · Hallazgos de datos reales

- **A1 · Pares E6 incompletos (R0, 2026-11-07).** De los 7 claims `contradicts` de las Synthesis,
  solo 2 tienen gemelo `supports` con el mismo texto (C6, C8). Los otros 5 están solos (C0, C1,
  C2, C4 ×2). E6 de fase 04 suponía pares completos. Lleva a la regla general de Y9: un chunk
  `contradicts` solo sostiene una pieza que reporta la objeción.
- **A2 · Datos bibliográficos limitados (R0).** `papers` no tiene volumen, número, páginas,
  editores ni editorial. En `excavador.db` (227 filas, incluye no indexados): `venue` 199,
  DOI 130. APA completo imposible → Y12.
- **A3 · Numeración de chunks (R0, sin verificar).** El índice final del `chunk_id` parece
  correlativo por paper, no por sección (`…#Postura…#26`, `#30`, `…#Conclusiones#43` en
  `doi:10.37819/humanrev.v9i2.866`). Afecta a los vecinos de Y13 → verificar en R9.
- **A4 · Coste de referencia de una consulta de Experto (R0).** 147 llamadas `deepseek-v4-pro`
  de fase 04: media ~7 425 tokens de entrada, ~1 740 de salida, ~20,3 s (`llm_calls`). Una
  auditoría de consulta ocupa ~54 KB en disco. Base para Y7 e Y11.
- **A5 · Abreviaturas reales en chunks.** Los chunks de cuerpo traen citas parentéticas
  («Echeverría Andrade, 2006, p. 190»): material para la capa (a) del catálogo de Y6.
- **A6 · Tres proveedores; Y2 revisada (R2, 2026-11-18).** Gemini dio 503 «high demand» en 4/4
  llamadas (`llm_calls` 248–251; el primer intento de 3.8-flash tardó 112 s en fallar). Decisión
  del usuario: usar DeepSeek, Gemini y Claude, con crédito en Gemini (tier de pago) y Anthropic
  (prepago); quién orquesta y quién verifica se decide con pruebas. Sonda mínima tras el cambio: 4/4
  OK (`claude-haiku-5-5`, `claude-sonnet-5-5`, `gemini-3.6-flash`, `gemini-3.8-flash`; filas 252–255).
  `ClaudeClient` en `expertos/llm.py` (structured outputs nativos, `max_retries=0` en el SDK para que
  tenacity registre cada intento); clave `REDACCION_ANTHROPIC_API_KEY`. Prueba manual: filas 256–257.
- **A7 · Sondeo del Verificador (R2, 2026-12-03).** 16 casos × 4 modelos, 64/64 respondidas, sin
  fallos (`llm_calls` 259–322, `data/r2/verifier/`). Exacto/binario: `gemini-3.6-flash` y
  `gemini-3.8-flash` 16/16 y 16/16; `claude-haiku-5-5` y `claude-sonnet-5-5` 15/16 y 16/16. Latencia
  media por llamada (`llm_calls`; el `s/caso` del reporte incluye el limitador): 3,6 · 7,6 · 2,6 ·
  2,3 s. **Decisión del usuario: Verificador `gemini-3.6-flash`; respaldo `claude-haiku-5-5`.**
  Límites: la muestra está saturada (binario 16/16 en los cuatro), solo 3 casos `scope_mismatch` y
  una corrida por modelo; no mide reproducibilidad. La decisión no descansa en calidad medida.
- **A8 · V04 es ambiguo (R2).** Único desacuerdo (Claude dio `not_entailed`; esperado
  `scope_mismatch`): el pasaje dice «ciertas lecturas» y atribuye la tesis a Espinosa, sin decir que
  esas lecturas la sostengan. Se conserva la etiqueta firmada: no se cambia tras ver resultados.
- **A9 · Sondeo del Orquestador (R2, 2026-12-03).** 10 casos × 3 modelos, 30/30 respondidas, sin
  fallos (`llm_calls` 323–352, `data/r2/orchestrator/`). Los tres, 10/10 (incluido O10, cercano no
  cubierto): tampoco separa por calidad. Difieren en reparto y latencia. Expertos asignados en los 7
  casos cubiertos: `gemini-3.8-flash` 9, `deepseek-v4-pro` 11, `claude-sonnet-5-5` 16 (añade C2 en 4 de
  los 5 controles). Latencia media: 11,4 · 4,3 · 2,8 s. En O06 Gemini no asigna ninguna sub-pregunta
  comparativa. **Decisión del
  usuario: Orquestador `deepseek-v4-pro`; respaldo `claude-sonnet-5-5`.**
- **A10 · Cuota y saldo efectivos (R2, capturas del usuario, 2026-12-03).** Gemini, Nivel 1:
  3.6-flash y 3.8-flash, 1 000 RPM · 2 M TPM · 10 000 RPD cada uno (columnas por orden, la captura no
  trae encabezados; el uso diario 16 y 26 coincide con las corridas). Anthropic: tier no visible;
  `claude-sonnet-5-5` y `claude-haiku-5-5`, 13 000 solicitudes · 10 M tokens de entrada · 2 M de salida
  («por minuto» inferido: el uso mostrado es un máximo que coincide con la corrida del Verificador).
  Saldo: el usuario pide asumir 100 MXN en total en cada API, por ahora. El límite práctico es el
  saldo, no la cuota. Los `rpm=5`/`rpm=20` del sondeo son propios. Coste medido por pieza, una por
  llamada: 0,0020 USD (`gemini-3.6-flash`; se duplica el 2027-01-01) y 0,0003 USD (`claude-haiku-5-5`).
- **A11 · Prueba manual del Orquestador (R3, 2026-12-16).** `python -m redaccion route` desde la raíz,
  `deepseek-v4-pro`, `llm_calls` 353–354, 0 fallos, `consultation_id` en `context`. «Masa madre» (O07 de R2)
  → `declared_by_llm`, con sugerencia de ingesta; 1 971/161 tokens, 2,2 s. «Ethos barroco y blanquitud»
  (O06) → C1, C3 y C4, sin descartes; 1 981/865 tokens, 6,8 s. Auditoría en `data/redaccion/{id}/routing.json`.
- **A12 · `chunk_id` copiados con corchetes (R4, 2026-12-19).** En la prueba manual de O06, C1 citó sus 8
  claims como `[doi:…#13]`, con los corchetes con que `format_passages` muestra cada id. X3 las descartó
  todas y C1 quedó «sin evidencia» (`llm_calls` 362), con unos `gaps` que no explican la causa. Frecuencia:
  1 de 131 consultas (0 en las 126 de N13 y 1 de `data/consult`; 1 de 4 en R4). Sin cambiar `expertos/`, el
  resumen de R4 lo distingue: el aviso dice que se descartaron las afirmaciones, y si nadie aporta el pedido
  queda en `failed`, no en `out_of_corpus` (C8). **Corregido (2026-12-19, a pedido del usuario):** ver E3.
  Re-validado sin LLM el borrador guardado de C1: 8/8 claims válidas (`medium`), así que O06 habría
  quedado `complete`.
- **A13 · Prueba manual de R4 (2026-12-19).** `python -m redaccion consult` desde la raíz, `llm_calls`
  355–362, 0 fallos, todas con `consultation_id`. «Transnaturalización» → C6, `complete` (8 claims).
  Trampas de N13 «Bourdieu/habitus» y «Adorno/industria cultural» → nivel 1 (`declared_by_llm`): el
  Orquestador no asignó a nadie (en N13, C3 y C8 sí tenían pasajes con «industria cultural»; para R14).
  O06 → C1, C3, C4 en paralelo: `partial` (C3 y C4 aportan, C1 por A12); las tres llamadas empezaron a la
  vez y el pedido tardó ~100 s frente a ~165 s en serie. Coste por consulta de Experto: 11–12,5 k tokens
  de entrada, 6–10 k de salida, 44–72 s, bastante por encima de A4 (~1 740 de salida, ~20 s): las
  sub-preguntas del Orquestador son compuestas y el razonamiento crece. Medir en R10.
- **A14 · El mapa describe mal dónde están algunos temas (R4, 2026-12-19).** Conteo de chunks por
  partición: «Quijano» C1 22, C4 8, C8 2 (el mapa lo nombra solo en C8); «colonialidad» C1 21, C8 1;
  «comunicación» C6 27, C8 0 (el mapa la pone en C8). Es el problema de fondo de E7: `coherent=false` en
  C1 y C8 se nota en descripciones que no corresponden al material. Base de los casos Q01, Q07 de R4.
- **A15 · Prueba de ruteo de R4 (Y14, 2026-12-19).** Casos firmados por el usuario antes de correr (D4),
  `docs/05-R4-casos.json`; `deepseek-v4-pro`, `llm_calls` 363–377, 0 fallos, 29 643/8 166 tokens, 5,1 s
  de media; planes en `data/r4/routing.json`. **14/15.** Por Experto esperado: C1 4/4, C5 1/1, C6 1/2,
  C7 3/3, C8 3/3; por objetivo: C1 5/5, C7 3/3, C8 3/4. Único fallo: Q07 (comunicación) → C8, donde el
  mapa la pone y el material no está (A14). Expertos de más: 3 (O06 +C2; Q01 +C8 y Q07 C8 en lugar de C6, ambos por A14).
  **Regla E7 firmada: 1 fallo en C1/C8 → no se añade el aviso de `coherent`** (Y14 cerrada).
  El coste de A14 no es el aviso sino el ruteo: en Q07, C8 respondería sin evidencia y el pedido
  podría declararse `out_of_corpus` con el material en C6. Decisión sobre A14 pendiente (D6).

## B · Deuda técnica aceptada

*(vacío)*

## C · Comportamientos deliberados que parecen bugs

- **C1 · `VerificationReport(passed=False, failures=[])` es válido (R1).** C7 solo admite fallos
  con `chunk_id`; una pieza ⟨sin fuente⟩ (Y8) no tiene, pero cuenta como fallo. El validador solo
  rechaza `passed=True` con fallos. El detalle por pieza vive en el registro de Y7 (`PieceLog`).
- **C2 · `DraftSection` sin validadores (R1).** Un `[n]` sin entrada en `citations`, o al revés,
  no rechaza el borrador: lo detecta y registra el código del Redactor (Y5, Y6) en R5–R6.
- **C3 · `PieceRecord.status="unverified"` admite veredictos parciales o ninguno (R1).** Es el
  corte por presupuesto (Y11) o el agotamiento de ciclos. Los estados `verified`/`failed` sí
  exigen un veredicto por cada `chunk_id` citado (Y7).
- **C4 · El Orquestador descarta y registra, no repara (R3; decisión del usuario, 2026-12-16).** En
  `RoutingPlan.discarded`, con causa: `expert_id` fuera del mapa (sin normalizar: `c2` no es `C2`),
  sub-pregunta vacía, Experto repetido (una sub-pregunta por Experto), más de `max_experts` (se
  conservan los primeros válidos) y asignaciones con `covered=false` (prevalece la declaración; el
  caso contrario lo atrapa el nivel 2 de Y10). `covered=true` sin ninguna asignación válida es nivel 1
  con causa propia (`no_valid_assignments`) y texto fijo, porque la `note` del LLM decía que sí cubría;
  R14 la separa de `declared_by_llm`. `draft` guarda la salida cruda.
- **C5 · El respaldo del Orquestador no entra solo (R3).** `claude-sonnet-5-5` se elige con
  `REDACCION_ORCHESTRATOR_PROVIDER=anthropic`; no hay cambio automático ante un fallo de DeepSeek.
  Se añade si las corridas muestran fallos reales (medir antes de agregar complejidad).
- **C7 · «Aporta evidencia» = evidencia y `confidence` ≠ `low` (R4; decisión del usuario, 2026-12-18).**
  Lo decide `redaccion.consultation.contributes`. En N13, 5 de 45 trampas dieron `low` con evidencia
  parcial y los 18 controles fueron `high` o `medium`: con esta regla las 45 caen en nivel 2. Un `low`
  con evidencia útil no llega al Redactor; sus `gaps` se avisan. No es un umbral numérico (regla 7).
- **C8 · Un fallo no es «fuera de corpus» (R4).** Si ningún Experto aporta y alguno falló (excepción) o
  perdió todas sus claims por descarte (A12), el pedido queda en `failed` con su propia declaración. Un
  Experto que falla no detiene a los demás (`ExpertCall.error`).
- **C6 · Prompt del Orquestador congelado (R3).** Es el de R2, literal; un test lo compara con
  `redaccion/sondeo.py`. Cambiarlo exige volver a medir (A9).

## D · Verificaciones pospuestas

- **D1 · Segmentadores externos (Y6).** pySBD/Punkt citados como candidatos, sin probar: su
  soporte de español se verifica con ejecución real en R6 antes de depender de ellos.
- **D2 · Numeración de vecinos (A3)** → R9.
- **D3 · Precio de DeepSeek sin anotar (R3).** El reporte de R2 solo da tokens. R10 lo necesita para el
  coste por pedido: consultarlo y anotarlo con fecha al empezar R10.
- **D4 · Ruteo de R4 (Y14): firmar antes de correr (R3; decisión del usuario, 2026-12-16).** Las
  preguntas, los Expertos esperados y la regla de decisión (por ejemplo, «≥ 2 errores de ruteo
  concentrados en C1 o C8 → se añade el aviso de `coherent`») se firman antes de la corrida, como en
  R2 (A8): un umbral fijado después de ver los resultados puede acomodarse a ellos.
- **D6 · A14, descripciones del mapa (R4).** Corrección posible sin cambiar C4: completar `keywords` de
  cada entrada con los términos distintivos de los chunks de su partición (por código, sin LLM), regenerar
  el mapa y repetir los 15 casos de A15. Toca un artefacto de fase 04 (`data/synthesis_map.json`, N11):
  pendiente de decisión del usuario. R14 dirá si produce falsos `out_of_corpus`.
- **D7 · Ingesta continua (propuesta, 2026-12-20; candidata a fase 06, tras cerrar la 05).** Hoy el
  Excavador repite la búsqueda completa (`INSERT OR REPLACE`), la Biblioteca ya es incremental
  (`has_paper`) y los Expertos no lo son: todo cuelga del `run_id` (hash de `expert_vectors.npz`).
  Propuesta: (1) Excavador en modo «novedades» (tabla `ingest_runs`, filtro por fecha de OpenAlex a
  sondear con llamadas reales, trabajos que citan al corpus vía `get_citing`, `first_seen`, sin pisar
  lo existente; toca `excavador/`, causa documentada); (2) Biblioteca sin cambios; (3) ciclo corto:
  partición congelada, cada paper nuevo al centroide más cercano, regenerar solo las síntesis de los
  Expertos tocados y el mapa (separar versión de partición y versión de corpus); (4) ciclo largo con
  firma humana: re-clustering completo cuando las señales lo sugieran, conservando el mapa anterior;
  (5) disparo local (cron en WSL o Programador de tareas), no en la nube. No mejora la cobertura (66 %
  solo abstract). Decisiones pendientes del usuario: frecuencia, uno o varios temas, aprobación manual
  de aceptados, estabilidad de los ids C0–C8 entre ciclos largos.
- **D5 · Y9 se prueba con los 7 `contradicts` reales (R3 → R5).** El test de R5 usa los 2 pares con
  gemelo (C6, C8) y los 5 solos (C0, C1, C2, C4 ×2) de A1, no casos inventados. Las claims de C5 traen
  `stance`, así que la regla se aplica por código.

## E · Cuestiones que tocan otras fases

- **E1 · `GeminiClient` no registraba el razonamiento (R2).** `output_tokens` era solo
  `candidates_token_count`; Gemini da el razonamiento aparte (`thoughts_token_count`) y lo cobra
  como salida (sonda: 3 registrados frente a 149 reales). Corregido: se suman ambos (fila 258).
  Las filas Gemini anteriores (fase 04, A13) subestiman la salida; no se reescriben.
- **E2 · A26 de fase 04 queda absorbida (R3; decisión del usuario, 2026-12-16).** La prosa de `answer`
  no llega al Redactor (Y4), y la fidelidad de cada claim se mide sin trabajo aparte: el Verificador
  juzga cada oración contra el chunk que cita. No se mide por separado. La cita textual se mide en R13.
- **E3 · `validate_claims` quita el envoltorio `[id]` (R4, 2026-12-19; cambio en `expertos/`, fase 04
  cerrada, con causa A12).** Solo si el id interior coincide exacto con un recuperado; cualquier otra
  diferencia se sigue descartando (X3). Afecta también a la síntesis (N8/N9), que no se regenera: sus 128
  claims ya pasaron sin este caso. Test en `test_expertos_synthesis_draft.py`.

## F · Higiene de proceso

Heredadas y vigentes: F1–F5 de fase 04 (imprimir el valor efectivo antes de formular hipótesis;
`grep -c` y `&&`; `.venv` siempre; una conclusión de un asistente no es evidencia; leer la salida
y `llm_calls.error` antes de relanzar algo que gasta cuota).

---

## Estado de micro-tareas

| # | Tarea | Estado |
|---|---|---|
| R0 | Decisiones Y1–Y14 | ✅ 2026-11-07 |
| R1 | Bootstrap `redaccion/` | ✅ 2026-11-15 |
| R2 | Sondeo del proveedor del Verificador (y Orquestador) | ✅ 2026-12-03 |
| R3 | Orquestador 1/2 | ✅ 2026-12-18 |
| R4 | Orquestador 2/2 | ✅ 2026-12-20 |
