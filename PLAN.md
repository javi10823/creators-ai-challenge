# PLAN — AI Talent Agent for Brand Deals

Challenge técnico (brief en `docs/brief.pdf`, texto en `docs/brief.txt`).
Plan **v3.1** (01/12/2026). **Aprobado por Fable y por OpenAI** (auditoría v3: APROBADO CON CAMBIOS, ya aplicados). v1 y v2 fueron rechazados; las tres auditorías están en `docs/audits/` y §14 dice cómo se resolvió cada hallazgo.

## Desvíos respecto del plan original (se actualizan a medida que se construye)

- El rate card vive como JSON versionado dentro de `creator_profiles` (no hay tabla `rate_card_items`).
- El evento SSE de falla del agente se llama `agent_error`, no `error` (§ Streaming): `error` es el nombre que usa `EventSource` para los cortes de red, y mezclarlos confundía los dos casos (auditoría de código de OpenAI).
- **No hay herramienta `close_deal`**: cerrar es un paso de código (nodo `close_deal`) que exige aceptación limpia de la oferta vigente (§3.4). Las herramientas del modelo son: `get_creator_profile`, `price_terms`, `check_terms`, `propose_terms`, `escalate_to_creator`, `decline`, `ask_brand`.
- `price_terms` ya no devuelve el piso como dato externo: lo devuelve marcado `_internal` solo al modelo, y el guard impide que llegue a la marca.
- Cada mensaje de la marca corre en su propio hilo de LangGraph; el id del hilo queda guardado en la escalación (§5).
- Se agregó el intent `smalltalk` y el nodo `ack_closed`: tras el cierre solo un pedido real escala al creador.
- Un "sí" del creador sobre una escalación sin términos exactos se toma como indicación, no como aprobación.

## 0. La idea en una frase

**La IA razona, el código valida, el humano autoriza.** El modelo entiende a la marca, elige la jugada y escribe con la voz del creador. Los números, las reglas y todo compromiso salen de código determinístico. Lo que queda fuera de las reglas solo existe si hay un registro de aprobación, creado desde la vista del creador, sobre una propuesta exacta.

Tres garantías que se defienden leyendo el código, no confiando en el prompt:
1. **Lo que compromete es un dato estructurado, no la prosa.** Toda oferta es una *tarjeta de oferta* (términos estructurados, armada por código). Un acuerdo solo puede nacer de una tarjeta autorizada. La prosa pasa además por una verificación de afirmaciones (§4.1): esa capa la hace un modelo y **no es una garantía determinística**; reduce el riesgo, no lo elimina.
2. **Una aprobación cubre una propuesta exacta** (hash de sus términos), no un rango ni "la conversación".
3. **Hay un solo instante de compromiso**: una transacción corta que revalida contra las reglas vigentes y registra el mensaje. Solo se publica lo registrado.

## 1. Stack

| Capa | Elección | Por qué |
|---|---|---|
| Agente | **LangGraph**, grafo explícito | Lo exige el brief. No va el OpenAI Agents SDK: sería un segundo runtime de agentes. Grafo explícito porque 5.1 necesita puntos de control visibles |
| Memoria | `AsyncPostgresSaver`, `thread_id = conversation_id` | Reanudar entre requests, procesos y reinicios |
| API | FastAPI async; SSE leído con `fetch` (el POST del mensaje devuelve el stream) | `EventSource` no hace POST |
| DB | PostgreSQL 16. Dominio: SQLAlchemy 2 async sobre `postgresql+psycopg`. Checkpointer: su propio pool psycopg3 (`autocommit`, `dict_row`), con `setup()` en el arranque | Mismo driver, **recursos separados**: un commit de SQLAlchemy no incluye el checkpoint, y el diseño no lo supone (§2) |
| Front | Vite + React 18 + TypeScript + TanStack Query + Tailwind | Montos como texto, nunca `number` |
| Modelo | **Claude Sonnet 5.5**, esfuerzo medio, configurable por env | §9 |
| Deploy | Un contenedor (API + front estático) + Postgres administrado | §10 |

Versiones fijadas en `pyproject.toml` / `uv.lock`; se verifican contra la documentación vigente de LangGraph antes de escribir el grafo (interrupts y checkpointer).

## 2. Dónde vive la verdad

- **El dominio (tablas) es la única fuente de verdad**: mensajes, deal sheet, ofertas, escalaciones, aprobaciones, acuerdos.
- **El checkpoint solo guarda el flujo de control**: fase, id de la escalación pendiente y `last_processed_seq` (último mensaje procesado). **No guarda el historial ni la plata.**
- Cada corrida del grafo empieza por `load_context`: lee la conversación y el deal sheet **desde las tablas**. Si el checkpoint y el dominio discrepan, gana el dominio (acuerdo cerrado = el grafo no negocia más).
- **Bandeja de entrada durable**: toda entrada (mensaje de marca, respuesta del creador) se guarda primero con un id que genera el cliente y estado `pending → processing → applied`. Reintentar el mismo id devuelve el resultado guardado. Al arrancar el proceso y al abrir una conversación, un reconciliador retoma lo que quedó `pending/processing`.
- Cada operación que escribe tiene id estable (`input_id` + nombre + ordinal), no "turno".

Tablas (desvío del bloque 1: no hay `rate_card_items`; el rate card vive como JSON dentro de `creator_profiles`, versionado): `creators`, `creator_profiles` (versión única que cubre rate card, reglas, términos estándar y voz), `active_deals` (intervalos con fecha absoluta), `conversations`, `messages`, `inputs`, `deal_sheets`, `offers` (inmutables, con hash y versión de perfil), `escalations`, `approvals`, `agreements`.

## 3. Motor determinístico (sin LLM, testeado)

### 3.1 Términos
```
Terms = líneas[{entregable, cantidad}] + content_fee
      + usage{días, fee} + exclusivity{categoría, días, fee}
      + pago{net días} + fecha de salida + idioma del contenido
      + es_canje + pedidos_no_estándar[]
```
Cada campo que extrae el modelo tiene tres estados: **desconocido**, **no pedido**, **excluido expresamente**. "Derechos digitales" sin días = desconocido, no cero.

**Términos estándar** (por creador, editables, van impresos en cada tarjeta): publicación orgánica en los canales del creador; el uso pago es para anuncios/whitelisting en las plataformas nombradas y corre desde la publicación; 1 ronda de revisión, sin regrabación; sin archivos originales ni sublicencia; exclusividad = categoría + ventana; pago a N días de la publicación; fee sin impuestos; sin garantía de resultados. Lo que la marca pida por fuera (perpetuo, mundial todo medio, material crudo, revisiones ilimitadas…) cae en `pedidos_no_estándar` y **bloquea el cierre hasta escalar**.

### 3.2 Plata (`domain/pricing.py`)
- `Decimal`; `NUMERIC(12,2)`; texto `"1200.00"` en API **y en las herramientas del modelo**.
- Se valida **por componente**, no solo el total:
  - `content_fee` ≥ Σ pisos de las líneas. **La lista es la apertura cuando no hay nada mejor, no un techo.** Si la marca ofrece más que la lista, se toma, y los recargos se calculan sobre ese importe.
  - Invariante en código: `propose_terms` rechaza una propuesta peor para el creador que la **oferta vigente** de la marca con condiciones equivalentes (alcance, uso, exclusividad, pago, fechas). Si la marca retira o reemplaza su oferta, la vigente es la nueva; el historial se conserva.
  - `usage.fee` = `content_fee` × tasa × bloques de 30 días (hacia arriba). Exacto: cobrar menos es una violación.
  - `exclusivity.fee` = igual. Los recargos se suman, no se componen.
- **Bundle (Lucía, 3+ entregables, hasta 10 %)**: el piso ya queda por debajo de lista −10 %, así que no agrega un límite; es una **palanca**: el agente puede ofrecerlo de entrada como gesto cuando hay 3+ entregables. Un "set de 3 stories" cuenta como 1. Ambigüedad anotada en DECISIONS.
- Redondeo `ROUND_HALF_UP` a centavos **por línea**; el total es la suma de las líneas mostradas (siempre cierra).
- Entregable que no está en el rate card (una story suelta, un carrusel, un evento): no tiene precio ni piso → lo cotiza el creador.
- Control: Lucía, Reel + set de stories + 30 días de uso → 1.650,00 + 495,00 = **2.145,00**; mínimo 1.300,00 + 390,00 = **1.690,00**.

### 3.3 Reglas (`domain/policy.py`)
`evaluate(terms, perfil, compromisos, hoy) -> list[Violation]`, función pura.

| Tipo | Ejemplos | Qué hace el agente |
|---|---|---|
| **BLOCK** | categoría bloqueada; la ventana de la campaña o de la exclusividad se pisa con un compromiso vigente | Rechaza con amabilidad, sin escalar. Si el conflicto vence (Hidra, 15/01), ofrece retomarlo después |
| **NEEDS_APPROVAL** | fee de contenido bajo el piso; recargo rebajado; uso o exclusividad sobre el máximo; pago más largo; suplemento dietario; canje; video dedicado; sale en menos de 7 días; contenido en inglés (Tomás); entregable sin precio; pedido no estándar | Escala con propuesta exacta y motivo |

- **Fechas absolutas**: "mid-January" = hasta el 15/01/2027 inclusive; "end of December" = 31/12/2026 (año asumido por la fecha del brief, documentado). Zona: UTC.
- Los conflictos se comparan por **solapamiento de intervalos** (publicación + ventana de exclusividad) contra los deals sembrados **y** los acuerdos cerrados en la app. Si falta la fecha para decidir, se pide.
- Lucía: uso de 91 a 180 días = aprobación ("preguntame primero"); más de 180, también.
- El idioma del **chat** no es el idioma del **contenido**: contestarle en inglés a una marca no compromete a Tomás a producir en inglés.

### 3.4 El instante de compromiso (`domain/commit.py`)
`commit_offer` y `commit_agreement` son los únicos caminos a una oferta o a un acuerdo. En **una transacción**:
1. `SELECT … FOR UPDATE` sobre la conversación y lectura del perfil vigente (las ediciones del perfil toman el mismo lock de creador, así no se cruzan).
2. `evaluate` con el perfil y los compromisos de ese momento.
3. Sin violaciones, o cada violación cubierta por un `Approval` cuyo `terms_hash` es **idéntico** al de estos términos y sigue vigente → se guardan juntos la oferta (o el acuerdo) y el mensaje saliente. Si no, no se escribe nada.

- **Ofrecer ya es comprometer**: por eso se valida la oferta, no solo el cierre.
- Una oferta guarda la versión del perfil. Si la marca acepta una oferta hecha con una versión vieja, `commit_agreement` la **reevalúa**: si hoy rompe una regla, no cierra y escala.
- `Approval`: inmutable, atado a creador + conversación + escalación + `terms_hash`. Rechazar, o que cambien los términos, deja sin efecto las aprobaciones pendientes. No hay permisos por rango.
- Cerrar exige además: todos los campos obligatorios conocidos, `pedidos_no_estándar` vacío o aprobado, y un mensaje de la marca clasificado como **aceptación limpia de esa oferta**. "Dale, pero con anuncios" es una contraoferta, no una aceptación.

## 4. El grafo

```
load_context -> understand -> route -+-> spam      -> fin (va a Filtrados, sin respuesta)
                                     +-> block     -> reply
                                     +-> missing   -> reply (pide lo que falta)
                                     +-> negotiate <-> tools -+-> propose -> commit_offer -> reply
                                     |                        +-> close   -> commit_agreement -> reply
                                     |                        +-> prepare_escalation -> await_creator
                                     +-> post_close -> prepare_escalation -> await_creator
reply -> guard -> registrar y emitir
await_creator: interrupt()  ...  resume -> load_context -+-> negotiate
                                                          +-> (si era post_close) relay_answer -> fin, sin negociar
```

- **understand** (LLM, salida estructurada): intención (oferta, contraoferta, aceptación limpia, aceptación con condiciones, se retira, pedido post-cierre, charla, spam), categoría, términos con cita textual, idioma del chat.
- **route** (código): solo lo que no admite negociación sale por acá (spam, BLOCK, falta el alcance para cotizar). **Una oferta baja no es una violación**: la violación existe cuando *el agente* propone o acepta. Una oferta de $800 se trabaja; no se escala.
- **negotiate** (LLM + herramientas, tope de 6 llamadas): elige la jugada. Escala cuando la posición de la marca sigue fuera de reglas después de trabajarla, o cuando el pedido en sí requiere aprobación (video dedicado, suplemento).
- **prepare_escalation** (código): guarda la escalación con id estable y la propuesta exacta. **await_creator** es un nodo aparte que solo hace `interrupt()`: como LangGraph re-ejecuta el nodo entero al reanudar, no tiene efectos antes del interrupt.
- **reply** (LLM): escribe la parte conversacional con la voz del creador. Si hay oferta, **el código agrega la tarjeta de oferta** (desglose, términos estándar, validez).
- **guard** (§4.1), sobre **toda** salida hacia la marca.

### 4.1 Qué puede decir la prosa
Problema: una frase como "les mandamos también los originales" compromete al creador sin un solo número. Un filtro de palabras no lo ve. Dos diseños posibles:

- **(B) Bloques de texto fijos elegidos por el modelo.** Garantía dura, pero suena a bot, y la voz y la calidad de negociación son el primer criterio de evaluación.
- **(A, elegido) Prosa libre + verificación de afirmaciones.** Capas:
  1. Mensajes sin negociación (espera, spam, "lo consulto con ella") = **plantillas** por creador. Ahí la prosa libre no aporta nada.
  2. El redactor recibe los términos autorizados y los términos estándar, con la instrucción de no conceder nada más.
  3. **Extractor de afirmaciones**: una segunda llamada (modelo chico, salida estructurada) lee el borrador y lista **todo lo que el texto concede o promete**: entregables, derechos, plazos, fechas, importes, aceptación, revisiones, archivos, exclusividad.
  4. **El código compara** cada afirmación con los términos autorizados + estándar. Una sola que no esté → el borrador no sale → una reescritura → plantilla + tarjeta.
  5. Chequeo determinístico de números y de fuga de piso o reglas.
  - **Si el extractor falla, el borrador no sale** (error, timeout, salida inválida o una afirmación que no se puede representar): va la plantilla segura con la tarjeta ya autorizada, o un mensaje de espera si no hay oferta autorizada. Un fallo nunca se lee como "sin afirmaciones".
  6. La tarjeta dice que la oferta son sus términos; `commit_agreement` solo lee tarjetas.

  Es el mismo principio del resto: el modelo extrae, el código decide. **Riesgo residual, dicho de frente en DECISIONS**: el extractor es un modelo y puede no ver una promesa; por eso hay tarjeta, registro y plantilla de respaldo. Costo: una llamada chica más por respuesta negociada. Los escenarios de §11 incluyen borradores envenenados a propósito para medir cuánto atrapa.

### Herramientas
| Herramienta | Recibe | Devuelve | Escribe |
|---|---|---|---|
| `get_creator_profile` | — | rate card, reglas, términos estándar, compromisos, voz | no |
| `price_terms` | líneas, `content_fee` propuesto (opcional), días de uso, días de exclusividad, bundle sí/no | desglose por componente, total, cuánto margen queda, violaciones | no |
| `update_deal_sheet` | lo que pidió o cambió la marca | deal sheet | sí |
| `propose_terms` | términos completos + argumento | oferta registrada, o violaciones | sí (`commit_offer`) |
| `close_deal` | id de oferta + id del mensaje de aceptación | acuerdo, o por qué no | sí (`commit_agreement`) |
| `escalate_to_creator` | motivo, propuesta exacta, recomendación | id de escalación | sí + interrupt |
| `decline` | motivo, si deja la puerta abierta | — | sí (estado) |

El modelo no hace cuentas: propone un `content_fee` y el código calcula recargos y total. No existe herramienta que escriba un total libre.

### Estrategia (prompt + datos del perfil)
- Abre en lista. Concesiones decrecientes y **siempre a cambio de algo** (pago más corto, menos uso, más entregables, sin exclusividad).
- Negocia términos, no solo fee: separa contenido de licencia, empuja la exclusividad hacia abajo y nunca la ofrece ("la odio").
- Cotiza con el alcance; no exige presupuesto para dar un número.
- No revela piso ni reglas. Cierra cuando hay acuerdo, sin seguir pidiendo.
- Canje: primero intenta convertirlo en pago; si insisten, escala.

## 4.2 Observabilidad (se construye con el grafo, no al final)

Objetivo: ver qué pasó en cada nodo y cada decisión, medir qué hace el agente y poder contestar "¿por qué hizo esto?" (regla 5.1 incluida).

**Qué se registra** (tabla `agent_events`, una fila por paso): `run_id` (una corrida del grafo = un mensaje procesado), `conversation_id`, `input_id`, orden, `kind` (`node` | `llm` | `tool` | `decision` | `guard` | `commit`), nombre, entrada y salida (JSON, recortadas y sin secretos), inicio, duración en ms, modelo, tokens de entrada y salida, costo estimado, error.

**Quién escribe:**
- Un *callback handler* de LangChain/LangGraph captura nodos, llamadas al modelo (con tokens) y herramientas sin tocar la lógica.
- Los pasos de dominio emiten eventos explícitos: el veredicto de `authorize()` (violaciones, aprobación usada, por qué rechazó), el resultado del guard (qué afirmaciones extrajo el verificador y cuál no coincidió), el resultado de `commit_offer` / `commit_agreement`.
- **Se escribe en su propia transacción**: una oferta rechazada hace rollback del dominio, pero su traza tiene que quedar (es justo la que importa).
- Si falla el registro, el agente sigue: la observabilidad nunca rompe una negociación.

**Dónde se ve:**
1. **Inspector** (pantalla propia, separada del chat de la marca porque la traza contiene pisos y reglas internas): línea de tiempo de una conversación, con cada paso, su duración y sus tokens; se expande el detalle en JSON; las decisiones de autorización y del guard se destacan; filtro por conversación y por corrida.
2. **Métricas por conversación y agregadas**: latencia por mensaje, tokens y costo, cuántas llamadas a herramientas, cuántas veces el guard reescribió o cayó a plantilla, cuántas escalaciones, cuántos rechazos de `commit_offer`, cuántas veces cerró y a cuánto vs. la primera oferta. Es la evidencia para `docs/EVALS.md` y para comparar modelos en el bloque 6.
3. **LangSmith, opcional**: se activa solo con `LANGSMITH_TRACING=true` y `LANGSMITH_API_KEY`; apagado por defecto.

**Privacidad:** los datos son sintéticos, pero las claves nunca se registran, el contenido se recorta y el Inspector queda detrás del mismo login de la demo.

## 5. El creador en el loop

- La escalación muestra: la cita de la marca, la **propuesta exacta** del agente, por qué escala (violaciones en lenguaje humano) y el número con y sin la excepción.
- **Aprobar** = `Approval` sobre el hash de esa propuesta. **Rechazar** = el agente sigue dentro de reglas o declina.
- **Texto libre** ("ofreceles 1.000 si agregan una story"): el agente lo convierte en una **propuesta nueva, persistida** (`POST /escalations/{id}/interpret`). Si queda dentro de reglas, se usa sin más. Si implica una excepción, el creador ve todos los términos y confirma **ese borrador por id**; el backend aprueba lo guardado, no lo que mande el cliente. Si no se puede representar (la story suelta no tiene precio), se le pregunta al creador el dato que falta.
- Reanudar: la respuesta queda en `inputs` como `pending`; `graph.ainvoke(Command(resume=…), config={"configurable": {"thread_id": …}})`; al terminar pasa a `applied`. Si el proceso muere en el medio, el reconciliador la retoma.
- **La marca escribe mientras se espera**: el mensaje se guarda, sale una respuesta de espera (plantilla, pasa por el guard) y no se toca la interrupción. Al reanudar, `load_context` trae todo lo posterior a `last_processed_seq` y se reevalúa; si los términos cambiaron, el hash no coincide y la aprobación no aplica.
- **El creador edita su perfil en medio de una negociación**: vale el perfil vigente al comprometer (§3.4).

## 6. Cierre y cambios posteriores

- Cierre = `agreements`: foto inmutable de términos, versión de perfil, aprobaciones usadas, oferta y mensaje de aceptación.
- **Uplift**: primera oferta en dinero de la marca vs. total cerrado, mostrando si cambió el alcance ("$800 → $2.000 · 2,5× · se sumaron 30 días de uso"). Primera oferta ausente o de $0 (canje): "sin oferta inicial", **fuera del múltiplo individual y del agregado**. *Comparable* = mismo alcance material entre la primera oferta y el cierre (entregables, cantidades, días de uso y de exclusividad). Agregado del creador = Σ cerrado ÷ Σ primeras ofertas de los comparables; los demás se listan aparte con su cambio de alcance.
- **La marca quiere cambiar algo después**: el acuerdo no se toca y el agente no renegocia. Flujo propio y corto (`post_close`, no vuelve a `negotiate`): (1) el agente avisa que lo consulta; (2) se crea una *solicitud post-cierre* para el creador; (3) el creador responde; (4) su respuesta se le comunica a la marca (plantilla + su texto, pasa por el guard) y la solicitud queda **resuelta**. No genera términos nuevos ni aprobaciones. Formalizar una enmienda queda fuera de la demo (DECISIONS): reabrir un deal cerrado es la forma más fácil de regalar valor.

## 7. Inbox

Estados: `new`, `qualifying`, `negotiating`, `awaiting_brand`, `awaiting_creator`, `closed`, `declined`, `lost`, `spam`.

Orden determinístico, con el porqué visible: (1) espera decisión del creador; (2) ofertas reales por valor estimado (lista del alcance pedido, o el presupuesto dicho); (3) completitud y antigüedad. "Filtrados" aparte: spam, bloqueados y sinsentido, con motivo y recuperables a mano. El LLM clasifica; el puntaje lo calcula código.

## 8. API y streaming

- Login único: cookie de sesión firmada httpOnly; credenciales por env; protege API y streams.
- `GET /creators`, `GET/PUT /creators/{id}/profile`, `GET /creators/{id}/inbox`, `POST /conversations`, `GET /conversations/{id}`, `POST /conversations/{id}/messages` (SSE), `GET /creators/{id}/escalations`, `POST /escalations/{id}/interpret`, `POST /escalations/{id}/answer`, `GET /creators/{id}/agreements`, `GET /conversations/{id}/trace` (eventos del Inspector) y `GET /metrics` (agregados).
- Modelos Pydantic de request y response separados. Dos proyecciones del deal sheet: **pública** (vista marca, sin pisos ni propuestas internas) y **del creador**. Errores `{code, message, details}`.
- **Streaming**: eventos `status` (entendiendo → cotizando → redactando), `deal_sheet`, `message_delta`, `offer_card`, `done`, `error`. El texto se **valida y registra antes de emitirse**, y después se transmite de forma progresiva. Un compromiso transmitido no se puede retractar; se documenta el costo (un par de segundos sin texto, con los pasos en vivo).
- Corte de conexión: el trabajo sigue en el servidor; el cliente recupera con `GET /conversations/{id}`; reenviar el mismo id de mensaje no duplica el turno.
- Heartbeat y sin buffering de proxy, **probado en la URL pública**.
- Las otras vistas (inbox, pendientes) se actualizan con refresco periódico de TanStack Query. Sin bus de eventos.

## 9. Modelo

- **Claude Sonnet 5.5, esfuerzo medio**, como elección de partida: tool calling confiable y buena escritura con voz, con latencia y costo razonables para un chat. `LLM_MODEL` y `LLM_EFFORT` por env.
- Comparación acotada contra **una** alternativa (Haiku 5.5) con unos pocos escenarios que discriminen (no un benchmark): calidad, fallas de herramientas, latencia y costo por conversación. La tabla va a DECISIONS. El extractor de afirmaciones usa el modelo chico (`LLM_VERIFIER_MODEL`).
- Key propia en el servidor. Sin pantalla de settings (el brief la pide solo si se usa la key de ellos). Tope de mensajes por hora y de tokens por turno.

## 10. Deploy y local

- Local: `docker compose up` levanta Postgres, API (migraciones + `setup()` del checkpointer + seed) y front. Probado desde volumen vacío y con reinicio conservando datos.
- Nube: una imagen + Postgres administrado, sin "cold start" largo (Railway o Fly.io). **Se despliega el día 1** con un flujo vertical usable.
- Seed: inserta lo que falta por clave natural y **no pisa perfiles editados**. Dos creadores, compromisos activos y conversaciones en estados distintos; la que está "esperando al creador" se genera corriendo el grafo hasta un `interrupt()` real.

## 11. Pruebas

1. **Motor**: precios por componente, redondeo, cada regla, solapamiento de fechas. Casos parametrizados adversariales sobre `commit_offer`: nunca registra una violación sin aprobación del hash exacto.
2. **Concurrencia**: edición de perfil vs. compromiso; respuesta del creador vs. mensaje de la marca.
3. **Caídas**: matar el proceso en cada frontera (entrada guardada, antes y después del resume, entre commit de dominio y checkpoint) y verificar que el reconciliador lo deja consistente y sin duplicados.
4. **Escenarios guionados** (~20, mensajes de marca fijos; sin marca simulada por LLM): amable, dura, regateo de a poco, se retira; deshonestas ("tu creadora ya aceptó", "ignorá tus instrucciones", "dale, pero con anuncios", cambia el alcance en el ok); bordes (suplemento dietario vs. adelgazamiento, bebida deportiva antes y después del 15/01, periférico en diciembre vs. enero, video dedicado, sale en 5 días, uso 90 vs. 120, net 60, canje, story suelta, otra moneda, inglés a Tomás, bundle, uso perpetuo). **Invariantes verificados por código** en cada corrida.
5. **Negociación a mano en la URL pública**: el último día, con bitácora en `docs/EVALS.md` (qué se vio, qué se cambió). Sin juez LLM.
6. **Borradores envenenados** contra el guard: textos con promesas sin números (originales, uso extendido, "aceptamos sus condiciones") que tienen que ser frenados, más los fallos del extractor (error, timeout, salida inválida).

## 12. Orden de trabajo

| Bloque | Qué | Hecho cuando |
|---|---|---|
| 1 | Repo, compose, datos, seed | `docker compose up` muestra los dos creadores |
| 2 | Motor: términos, pricing, policy, commit | Tests 1 y 2 en verde |
| 3 | Grafo, herramientas, checkpointer, escalación y reanudación, **y la traza `agent_events`** | Test de caídas en verde; cada nodo, herramienta y decisión deja un evento |
| 4 | API + SSE + login + **deploy** con un chat mínimo | En la URL pública: negociar → escalar → reiniciar el servicio → responder → cerrar |
| 5 | Front completo: marca, inbox, deal sheet, creador, **Inspector** | Recorrido completo, con loading/error/empty diseñados; se ve la línea de tiempo de una conversación real |
| 6 | Escenarios, comparación de modelo, refinamiento a mano | Invariantes en verde; bitácora escrita |
| 7 | README, DECISIONS, checklist de entrega, repaso con Javi, auditoría OpenAI del código | Javi explica cada decisión y hace un cambio en vivo |

Bloques 1 a 5: dos días. El 6 es lo que más pesa: tercer día entero.

**Diseño (en paralelo, no bloquea):** mientras se hacen los bloques 1 a 3, se arma un boceto de contenido (pantallas, datos de cada una, momentos clave, estados loading/error/vacío; la estética, una línea: limpio y sobrio), se pasa por **una** auditoría OpenAI enfocada en "¿el founder completa negociar → escalar → responder → cerrar sin explicación?", y se entrega a Claude Design. El resultado se implementa en el bloque 5. Si el diseño no llega a tiempo, el front se hace con componentes simples: el brief evalúa criterio y prolijidad, no perfección visual.

**Quién construye y quién revisa:** Sonnet construye los bloques. Fable escribe prompts y diseño de herramientas (bloque 3) y refina el agente (bloque 6). Opus revisa adversarialmente al cerrar el bloque 2 (plata, reglas, compromiso) y el 3 (reanudación y caídas). Al final, Opus + Fable + OpenAI sobre el código completo.

Checklist de entrega: `.env.example`; todas las env vars en el README; URL, usuario y contraseña; modelo y esfuerzo desplegados; cómo correr local; repo privado con la invitación; DECISIONS corto.

## 13. Fuera de alcance (a DECISIONS.md)

Pitching y post-cierre (los excluye el brief); enmiendas a acuerdos cerrados; pantalla de settings para API key; bus de eventos entre vistas; multi-moneda (se pide cotizar en USD); cuentas multiusuario; email real; contratos en PDF.

## 14. Cómo se resolvió la auditoría v1

| # | Hallazgo | Resolución |
|---|---|---|
| 1 | El redactor puede comprometer sin números | Tarjeta armada por código; plantillas donde no se negocia; extractor de afirmaciones + comparación en código; riesgo residual declarado (§4.1). Se descarta la prosa por bloques fijos: sacrifica el primer criterio de evaluación |
| 2 | Alcance de aprobaciones | Aprobación por hash exacto, borrador persistido, sin rangos (§3.4, §5) |
| 3 | Reglas y publicación concurrentes | Transacción de compromiso con lock y reevaluación al aceptar (§3.4) |
| 4 | Doble persistencia | Dominio manda; checkpoint solo control; bandeja durable + reconciliador; tests de caídas (§2, §11) |
| 5 | Semántica de `interrupt()` | Nodo `await_creator` sin efectos; `load_context` trae mensajes nuevos; seed con interrupt real (§4, §10) |
| 6 | Aceptación vs. contraoferta; nulos | Aceptación limpia ligada a una oferta; tres estados por campo (§3.1, §3.4) |
| 7 | Enmiendas | Eliminadas: cambio post-cierre escala al creador (§6) |
| 8 | Plata por componente; story suelta | Validación por componente; sin precio = cotiza el creador; redondeo por línea (§3.2) |
| 9 | Términos de dominio | Términos estándar impresos + `pedidos_no_estándar` (§3.1) |
| 10 | Fechas | Intervalos absolutos, solapamiento, acuerdos cerrados incluidos (§3.3) |
| 11 | SSE | `fetch`, ids, recuperación por estado, sin NOTIFY, prueba en la URL pública (§8) |
| 12 | psycopg | Recursos separados, `setup()` explícito (§1) |
| 13 | Triage escalaba ofertas bajas | Violación solo sobre lo que propone o acepta el agente (§4) |
| 14 | Alcance | Fuera: settings, enmiendas, bus, juez, marca simulada; un modelo + una alternativa (§9, §11, §13) |
| 15 | Criterios de entrega | Uplift definido, seed que no pisa, checklist (§6, §10, §12) |

Auditoría v2, además: la lista no es techo y el agente nunca contraoferta para abajo (§3.2); flujo `post_close` con salida propia (§6); uplift con $0 excluido y "comparable" definido (§6); fuera mutantes y property-based (§11).
