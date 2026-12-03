# 05 · Registro de consideraciones — Orquestador + Redactor + Verificador

> Compañero del plan de micro-tareas (`05-PLAN-MICROTAREAS-CONSULTA.md`).
> Recoge hallazgos, deuda aceptada y herencias entre micro-tareas.
> Estado: **fase en curso** · R0 firmada (2026-11-07), R1 firmada (2026-11-15), R2 firmada (2026-12-03), plan v1.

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

## D · Verificaciones pospuestas

- **D1 · Segmentadores externos (Y6).** pySBD/Punkt citados como candidatos, sin probar: su
  soporte de español se verifica con ejecución real en R6 antes de depender de ellos.
- **D2 · Numeración de vecinos (A3)** → R9.

## E · Cuestiones que tocan otras fases

- **E1 · `GeminiClient` no registraba el razonamiento (R2).** `output_tokens` era solo
  `candidates_token_count`; Gemini da el razonamiento aparte (`thoughts_token_count`) y lo cobra
  como salida (sonda: 3 registrados frente a 149 reales). Corregido: se suman ambos (fila 258).
  Las filas Gemini anteriores (fase 04, A13) subestiman la salida; no se reescriben.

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
