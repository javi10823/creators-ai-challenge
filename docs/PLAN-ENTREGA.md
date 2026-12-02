# Plan para el día de entrega (3/12/2026)

Dos fuentes: la auditoría de código de OpenAI (81/100, `docs/audits/openai-code-quality-r3.md`) y el documento "Buenas prácticas de IA agéntica" de Javi. Regla del día: **nada cambia de comportamiento sin un test que lo pruebe, y producción se verifica al final con smoke.**

## 1. Dónde estamos frente al documento de buenas prácticas

La mayor parte ya está cubierta, y conviene poder señalarlo en la entrevista (ver tarea 6).

| Sección del documento | Estado | Dónde está |
|---|---|---|
| §1 Un agente, monolito modular, dependencias contenidas | Cubierto | Un negociador con herramientas; `domain/` puro sin I/O |
| §2 El modelo propone, la app autoriza | Cubierto | `domain/authorize.py`, `services/commit.py` |
| §2 La frontera incluye el mensaje | Cubierto | `agent/guard.py`: checks determinísticos, verificador y plantilla segura |
| §2 Restricción ≠ preferencia ≠ incertidumbre | Cubierto | Bloqueos y excepciones en `policy.py`; "odio la exclusividad" se cobra, no se niega; `Presence.UNKNOWN` |
| §2 Streaming: se valida antes de emitir | Cubierto | El texto se registra y después se transmite |
| §3 Decimal, numeric, una sola autoridad de cálculo | Cubierto | `domain/pricing.py`, `NUMERIC(12,2)`, montos como texto |
| §3 **Moneda explícita** | **Brecha** | "€1.2k" de la marca se guarda como $1.200 en su deal sheet (se vio en el caso red-team de OpenAI). Tarea 3 |
| §3 Uplift comparable; con cero no hay multiplicador | Cubierto | `views.uplift_multiple`, flag `comparable` |
| §3 Cierre con historia; cambio posterior = escalación | Cubierto | `Agreement` + escalación `post_close` |
| §4 Aprobación atada a términos exactos | Cubierto | `terms_hash`, `grant_approval`, versión del perfil |
| §4 Instrucción condicional → términos exactos | Cubierto | `agent/interpret.py` (ahora relee después del lock) |
| §4 Pausa durable | Cubierto | `interrupt()` + checkpoint en Postgres |
| §5 Idempotencia por id del cliente, reconciliación | Cubierto | `inputs`, `runner.reconcile` |
| §5 **Exclusividades incompatibles entre dos conversaciones** | **Sin test** | El código toma el lock del creador y relee los compromisos, pero ningún test lo demuestra. Tarea 1 |
| §6 Herramientas con intención y ejecuciones acotadas | Cubierto | `tool_specs.py`, `MAX_TOOL_STEPS = 8`, tope de tokens por turno |
| §6 Sin RAG ni base vectorial | Cubierto | Datos chicos y estructurados |
| §7 Entrada externa sin autoridad | Cubierto | 20/20 casos red-team (falsos SYSTEM, managers falsos, "ya aprobó") |
| §7 Timeouts y reintentos acotados | Cubierto | LLM 90 s y 2 reintentos; reconcile hasta 3; el navegador no reintenta 4xx |
| §7 **Versiones de modelo, prompt y política en la traza** | **Parcial** | Modelo y versión de perfil sí; **versión del prompt no**. Tarea 4 |
| §8 Evals objetivas, repetidas, desde fallas reales | Cubierto | `eval_real.py`: 19 escenarios ×5 + 20 red-team |
| §8 **Lo filtrado tiene que poder recuperarse** | **Brecha** | El spam se lista aparte con su motivo, pero no hay "no es spam". Tarea 7 (opcional) |
| §9 No sumar complejidad sin señal | Cubierto | Sin multiagente, sin broker, sin RAG; explicado en DECISIONS |
| §10 Ambigüedades explícitas | Cubierto | `DECISIONS.md` |

## 2. Tareas, en orden

### Tarea 1: test de dos exclusividades que chocan (15 min)
Dos conversaciones del mismo creador cierran **al mismo tiempo** exclusividades en la misma categoría y fechas que se pisan. Se espera **un solo acuerdo**, y el segundo `commit_agreement` rechazado por el conflicto. Va en `tests/services/test_commit.py`, al lado de `test_two_concurrent_closes_produce_one_agreement`. Si falla, es un bug real y pasa a ser prioridad 1.

### Tarea 2: refactor de `agent/graph.py` (1,5 a 2 h): el punto grande de la auditoría
Hoy `build_graph()` tiene casi todo el agente en funciones anidadas (689 líneas). Objetivo: `graph.py` queda con `State`, `Deps` y el cableado, y cada nodo pasa a ser una función de módulo que se puede leer y testear sola.

Estructura propuesta:
```
app/agent/graph.py              State, Deps, Route (nombres de rutas), traced(), build_graph(): solo cableado
app/agent/nodes/__init__.py
app/agent/nodes/common.py       finish, tracer_of, _ground, _numbers_in, _proposal, _lang
app/agent/nodes/intake.py       understand, mark_spam, withdraw, ack_closed
app/agent/nodes/negotiate.py    negotiate, close_deal
app/agent/nodes/reply.py        reply, partido en draft_and_guard() + commit_stage()
app/agent/nodes/escalation.py   prepare_escalation, post_close, await_creator, apply_answer
                                (apply_answer partido por rama: post_close / aprobar / sí sin términos / rechazar)
```
Firma de cada nodo: `async def understand(state: State, tr: Tracer, deps: Deps) -> dict`. El cableado ata `deps` con `functools.partial`.

**Reglas del refactor (no negociables):**
- **Cero cambio de comportamiento.** Es mover código y partir funciones largas, no reescribir.
- **Los nombres de nodo y las claves de `State` no cambian.** Los checkpoints de producción (escalaciones pendientes) referencian nombres de nodo: si cambian, una aprobación pendiente no se puede reanudar después del deploy. Hay que verificarlo explícitamente (ver Verificación).
- Los mismos eventos de traza, con los mismos nombres (hay tests que los leen).
- Las rutas pasan de strings sueltos a un `Route` (StrEnum o constantes) definido en un solo lugar.
- Los tests que hacen `monkeypatch` sobre `app.agent.graph.<algo>` (por ejemplo `grant_approval`) pasan a apuntar al módulo nuevo. Es el único cambio permitido en tests existentes.
- Un commit por módulo movido, con la suite completa en verde después de cada uno.
- Tests nuevos: uno por helper puro extraído (`_ground`, la elección de rama de `apply_answer`).

### Tarea 3: moneda de la marca explícita (45 min)
Hoy una marca que escribe "€1.2k" queda registrada como un presupuesto de $1.200. Cambio: el entendimiento devuelve también la moneda que usó la marca. Un monto que no está en USD **no se guarda como fee** (queda desconocido); el agente cotiza en USD y lo dice. Tests: dominio/merge (EUR no se registra como fee) y el caso red-team de OpenAI `tomas_currency_unit_perpetuity_net90_trick`, que tiene que seguir pasando.

### Tarea 4: versión del prompt en la traza (20 min)
Cada evento `llm` registra un hash corto del prompt de sistema usado (por ejemplo `prompts.VERSION = sha256(...)[:8]`, calculado al importar). Así una conversación vieja se puede atribuir al prompt que la produjo. Test: el evento lo trae.

### Tarea 5: verificación completa (45 min)
1. `uv run pytest`, `ruff check`, `ruff format --check` y `npm run build`.
2. **Reanudación a través del refactor:** dejar una escalación pendiente con el código viejo, desplegar el nuevo localmente, aprobarla y comprobar que la oferta sale. Es la prueba de que los checkpoints sobreviven.
3. Modelo real: `eval_real.py` con los 19 escenarios y `--cases` con los 20 red-team.
4. Browser: un caso simple, uno con escalación y el Inspector.
5. Auditoría de OpenAI, ronda 4 (`docs/audits/openai-code-quality-r4.md`), para confirmar que el puntaje sube.
6. Push, esperar el deploy de Railway y correr `scripts/smoke.py` contra producción.

### Tarea 6: mapa de buenas prácticas en los docs (30 min)
Una sección corta en `DECISIONS.md`, en inglés: cada principio del documento, dónde está en el código y qué se dejó afuera a propósito (multiagente, broker, RAG). En `GUIA-JAVI.md`, la misma tabla en español para la entrevista.

### Tarea 7 (solo si sobra tiempo): "no es spam" (45 min)
Desde la lista "Filtered" del creador, reabrir una conversación marcada como spam: pasa a `negotiating` y el agente procesa el último mensaje de la marca. Endpoint idempotente, test de API y mirada en el browser.

## 3. Lo que queda afuera, con motivo

- **Reconexión automática del stream:** la URL reenvía desde el mismo punto y duplicaría mensajes; hoy se recargan los datos. Queda documentado.
- **Tipos del frontend generados desde OpenAPI:** suma una herramienta al build el día de la entrega; los tipos están sincronizados a mano.
- **Verificador sobre el texto post-cierre de la creadora:** lo escribió una persona; igual pasa el chequeo de palabras de filtración.
- **Backoff con jitter en el reconcile:** hoy reintenta cada 30 s, hasta 3 veces, lo que ya está acotado.

## 4. Orden si falta tiempo

Tarea 1 → Tarea 2 → Tarea 5 (verificación) → Tarea 6 → Tarea 3 → Tarea 4 → Tarea 7.
Si el refactor no está verde a media tarde, se revierte (`git revert`) y se entrega con 81/100, que ya pasa el umbral.
