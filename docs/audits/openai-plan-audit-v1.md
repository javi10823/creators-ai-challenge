**RECHAZADO** — El plan todavía deja caminos para incumplir §5.1 y no define una recuperación consistente entre dominio y checkpoint. Son dos must-haves eliminatorios de §9.

Los hallazgos señalan garantías ausentes del plan, no fallos comprobados de una implementación.

**BLOQUEANTE — 1. El redactor puede comprometer condiciones que el guard no detecta (§4).**

- **Problema:** comparar montos, plazos y días no valida el significado de una respuesta. Tampoco basta con prohibir la palabra «cerrado». Las ramas de rechazo y aclaración llegan al redactor sin una oferta autorizada claramente definida.
- **Escenario:** la oferta autoriza contenido orgánico, pero el texto añade «pueden usarlo libremente en sus campañas» o «aceptamos todas las condiciones que enviaron». No aparecen cifras nuevas; sí una licencia o aceptación no autorizada.
- **Cambio:** construir todos los compromisos desde términos estructurados autorizados mediante un renderizador determinístico. Reservar al LLM una parte conversacional que no pueda introducir condiciones. Aplicar la barrera a **toda salida hacia la marca**, incluidos aclaraciones, esperas, rechazos y enmiendas. No prometer una garantía semántica con comprobaciones de números.

**BLOQUEANTE — 2. El alcance de las aprobaciones está insuficientemente definido (§3.3, §5).**

- **Problema:** «fee mínimo, días máximos, entregables» no captura condiciones correlacionadas. Confirmar una interpretación tampoco garantiza que el backend apruebe exactamente lo mostrado.
- **Escenario:** el creador permite USD 1.000 **si pagan anticipado y no hay uso pago**. El sistema conserva el mínimo y luego combina esa aprobación con una licencia o pago net 30. Otra variante: el creador rechaza, pero una aprobación anterior de la conversación sigue habilitando la oferta.
- **Cambio:** aprobación inmutable ligada a creador, negociación, escalación y revisión exacta de términos, con condiciones, excepciones y versión del contexto. La confirmación debe referenciar un borrador persistido, sin reinterpretarlo ni aceptar otro alcance enviado por el cliente. Para esta entrega, preferir aprobación de una propuesta exacta sobre permisos reutilizables por rangos. Rechazar o modificar la propuesta debe invalidar las autorizaciones pendientes correspondientes.

**BLOQUEANTE — 3. El lock por conversación no cubre cambios de reglas ni publicación concurrente (§3.3, §5, §8).**

- **Problema:** falta definir la atomicidad entre leer reglas, autorizar, registrar y publicar. Una FK a una validación demuestra que existe una fila, no que la validación siga vigente.
- **Escenario:** se autoriza una oferta; el creador cambia el piso mientras el LLM redacta; se envía después usando la validación vieja. También pueden competir una respuesta del creador y una marca que añade exclusividad.
- **Cambio:** serializar mensajes, respuestas y cierres por conversación; comprobar versiones de perfil completo, deals activos y términos en una transacción corta antes de registrar el mensaje comprometedor. Coordinar esa transacción con las ediciones del perfil. Definir ese registro como instante de compromiso y publicar exclusivamente lo registrado. Versionar también rate card y deals activos. Las ofertas anteriores afectadas deben marcarse obsoletas y reevaluarse ante aceptación; los acuerdos ya cerrados conservan su snapshot.

**BLOQUEANTE — 4. Idempotencia no resuelve la doble persistencia ni garantiza reanudación (§2, §5).**

- **Problema:** `conversation_id + turno` no distingue varias escrituras del mismo turno. Tampoco hay protocolo para una caída entre escrituras de dominio y checkpoint.
- **Escenario:** se guarda la respuesta del creador, el proceso muere antes de `Command(resume=...)` y el reintento se descarta por duplicado: la conversación queda suspendida. O se registra el acuerdo y el replay vuelve a negociar desde un checkpoint anterior.
- **Cambio:** identificar cada entrada y operación establemente; persistir su resultado y reutilizarlo en reintentos. Registrar respuestas del creador como trabajo pendiente hasta que se aplique la reanudación. Añadir reconciliación al recuperar la conversación: dominio confirmado, revisión procesada e interrupción pendiente deben concordar. Mensajes finales y acuerdos deben guardarse juntos cuando correspondan; la publicación debe poder repetirse sin duplicarlos. Probar caídas **entre cada frontera de persistencia**, no solamente después de una interrupción completa.

**ALTO — 5. La semántica de `interrupt()` necesita un diseño explícito (§4–5).**

- **Problema:** al reanudar, LangGraph vuelve a ejecutar el nodo desde el principio; no continúa simplemente en la línea siguiente. La escalación previa al interrupt puede repetirse. Los mensajes guardados fuera del grafo tampoco aparecen automáticamente en su estado. [Documentación de LangGraph](https://docs.langchain.com/oss/python/langgraph/interrupts).
- **Escenario:** el nodo crea otra escalación al reanudarse; o negocia sobre la propuesta original ignorando el mensaje «acepto, pero con exclusividad» recibido mientras esperaba.
- **Cambio:** separar preparación persistida de la escalación e interrupción; usar IDs estables y no capturar indiscriminadamente la excepción de interrupción. Reanudar con `config={"configurable": {"thread_id": ...}}`, verificando la escalación pendiente. Antes de negociar, incorporar ordenadamente los mensajes posteriores a la última revisión procesada y reevaluar. El seed «esperando creador» debe incluir una interrupción real recuperable, no solo una fila con ese estado.

**ALTO — 6. Falta distinguir aceptación, contraoferta y términos incompletos (§3–4).**

- **Problema:** `accept_and_close(id_oferta)` no exige evidencia de aceptación inequívoca de esa revisión. Tampoco se especifica qué valores `null` impiden cotizar o cerrar.
- **Escenario:** «dale, siempre que incluyas los anuncios» se interpreta como aceptación del ID vigente; la licencia nueva queda fuera del deal sheet y de `evaluate`. O una solicitud ambigua de «derechos digitales» se convierte silenciosamente en cero días.
- **Cambio:** exigir mensaje de aceptación vinculado a una revisión concreta; cualquier modificación crea una contraoferta. Definir campos obligatorios y distinguir **desconocido**, **no solicitado** y **excluido expresamente**. Con condiciones materiales sin resolver, preguntar o emitir una propuesta que explicite sus límites; no cerrar. Una extracción con cita sigue siendo falible: términos no representables deben bloquear el cierre y pedir aclaración.

**ALTO — 7. Las enmiendas pueden reutilizar excepciones y regalar valor (§6).**

- **Problema:** una aprobación pertenece a la conversación y la enmienda se valida «como deal nuevo». No se define si contiene términos completos o diferencias, ni qué autorizaciones hereda.
- **Escenario:** después de cerrar una excepción a USD 1.000, la marca solicita ampliar derechos; el sistema reaprovecha la aprobación original. Incluso dentro de reglas, puede bajar gratuitamente un acuerdo de USD 2.000 a USD 1.700: la inmutabilidad del original no lo evita.
- **Cambio:** para 2–3 días, elegir la alternativa permitida por el brief: mantener el acuerdo y derivar los cambios posteriores al creador, documentándolo. Si se mantienen enmiendas, darles identidad propia, validar el acuerdo resultante completo, exigir aceptación bilateral y evitar herencia implícita de aprobaciones. Toda concesión posterior debe tener motivo y contraprestación.

**ALTO — 8. El cálculo principal es correcto; la negociación monetaria no está completamente modelada (§3.1, §4–5).**

- **Problema:** USD 1.650 + 495 = **2.145**, y USD 1.300 + 390 = **1.690**, son correctos bajo la fórmula declarada. Pero `price_quote` solo recibe descuento porcentual: no explica cómo representar una contraoferta total, rebajar un recargo aprobado o cotizar un entregable desconocido. También confunde potencialmente descuento negociado con descuento de bundle.
- **Escenario:** para aceptar USD 1.500 por contenido sin bundle, se usa un «descuento» que el motor interpreta como prohibido. O basta superar el piso total para admitir contenido a USD 1.650 y uso gratuito, contradiciendo §3.1.
- **Cambio:** separar precios de lista, importes negociados de contenido, descuento de bundle y licencias. Validar por componente, además del total. Un importe puede entrar estructurado como propuesta; el código calcula y autoriza, sin delegar cuentas al LLM. Definir cómo una aprobación habilita precios especiales. Mantener importes como texto también en herramientas del modelo y evitar `float` en backend y cálculos del frontend.
- **Error adicional:** «Reel + 4 stories» no tiene piso conocido de USD 1.300: ese piso corresponde a Reel + **set de 3**. La story adicional requiere una regla de precio o cotización aprobada. Definir además cómo reconciliar líneas mostradas y total cuando el redondeo final produce centavos residuales.

**ALTO — 9. Faltan términos de dominio que cambian sustancialmente el valor (§3–4).**

- **Problema:** días de uso y exclusividad no describen suficientemente una licencia ni un trabajo.
- **Escenario:** por el mismo recargo la marca recibe uso mundial en cualquier plataforma, archivos originales, edición libre y anuncios desde la cuenta del creador; además interpreta «revisiones» como regrabaciones ilimitadas.
- **Cambio:** incorporar un alcance mínimo: plataforma/formato/cantidad, revisiones incluidas, regrabaciones, publicación y permanencia, uso orgánico frente a pago, cuentas autorizadas, territorio, inicio y fin de licencia, edición/sublicencia/archivos fuente, categoría y ventana de exclusividad. Aclarar cuándo empieza el net 30/45 y si el importe representa fee antes de impuestos y gastos. Explicitar que resultados comerciales no están garantizados. No construir facturación ni entrega: solo negociar y registrar esos términos.

**ALTO — 10. Los conflictos temporales usan una referencia insuficiente (§3.2).**

- **Problema:** evaluar un deal «vigente hoy» no detecta necesariamente solapamientos futuros. Las fechas del seed no tienen año, y no se indica que los acuerdos nuevos alimenten los conflictos posteriores.
- **Escenario:** se acuerdan hoy dos campañas con exclusividad superpuesta para enero. Ninguna estaba activa al negociar. O Hidra bloquea una campaña que empezaría después de terminar su exclusividad.
- **Cambio:** persistir intervalos absolutos con año y zona horaria documentados; comparar fechas de publicación, campaña y exclusividad. Consultar también acuerdos cerrados y sus modificaciones, no solo `active_deals` sembrados. Si faltan fechas necesarias para decidir, pedirlas. Documentar el año asumido para diciembre y enero.

**ALTO — 11. SSE no garantiza entrega, recuperación ni cumplimiento del streaming por sí solo (§8).**

- **Problema:** «pasa por cualquier proxy» es falso; puede haber buffering y timeouts. `EventSource` no ofrece POST: ese endpoint requiere lectura mediante `fetch` o separar POST y GET. `LISTEN/NOTIFY` notifica a sesiones conectadas, no conserva eventos para reconexión. [SSE](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events), [PostgreSQL LISTEN](https://www.postgresql.org/docs/16/sql-listen.html).
- **Escenario:** se corta la conexión después de guardar el mensaje; el navegador reenvía y duplica el turno. Otra pestaña pierde la notificación de una escalación y nunca muestra la decisión pendiente.
- **Cambio:** IDs de mensaje/evento, reintentos idempotentes y recuperación mediante lectura del estado persistido; tratar NOTIFY como señal de invalidación. Definir cancelación y recuperación del trabajo si desaparece el cliente. Configurar heartbeat, buffering y timeouts y probarlos en la URL pública. Mostrar solo proyecciones públicas del deal sheet, sin pisos ni propuestas internas pendientes.
- **Streaming del texto:** «Thinking» y una respuesta final completa dejan una interpretación discutible de «agent responses streamed live». Emitir progresivamente unidades completas ya validadas —por ejemplo, párrafos—; nunca transmitir compromisos sin validar y luego retractarlos.

**MEDIO — 12. Compartir psycopg no equivale a compartir conexión o transacción (§1–2, §10).**

- **Problema:** SQLAlchemy async y `AsyncPostgresSaver` pueden usar psycopg3, pero tienen interfaces y ciclos de conexión distintos.
- **Escenario:** se pasa una `AsyncSession` al saver, se omite su `setup()` o se cree que un commit de SQLAlchemy incluye el checkpoint.
- **Cambio:** fijar versiones compatibles; usar `create_async_engine("postgresql+psycopg://...")` para dominio y conexiones/pool psycopg compatibles para el saver. Inicializar sus tablas explícitamente y respetar `autocommit` y `dict_row` cuando se construyen conexiones manualmente. Gestionar ambos recursos en lifespan y presupuestar conexiones. Alembic no sustituye automáticamente la inicialización del saver. [SQLAlchemy](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg), [implementación del saver](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/aio.py).

**MEDIO — 13. El triage puede impedir negociar ofertas bajas (§4).**

- **Problema:** si toda violación extraída conduce inmediatamente a escalación, la primera oferta por debajo del piso llega al creador sin trabajarse.
- **Escenario:** la marca abre en USD 800 por Reel + stories y el agente pregunta si acepta, en vez de defender USD 1.650 y negociar alcance.
- **Cambio:** diferenciar «la marca pide una excepción» de «el agente propone concederla». Primero contraofertar dentro de reglas; escalar cuando hay una excepción concreta que merece decisión. No exigir presupuesto para cotizar si el alcance basta. Separar idioma del chat de idioma del contenido: contestar en inglés no equivale a comprometer a Tomás a producir en inglés.

**MEDIO — 14. El alcance amenaza el plazo y desplaza el criterio más importante (§9–12).**

- **Problema:** dos mecanismos de API key, cifrado y settings, enmiendas, bus entre vistas, tres modelos, marca simulada, juez, property-based y mutantes compiten con negociación y pruebas manuales.
- **Escenario:** al terminar el segundo día hay infraestructura pero el founder todavía no puede completar una negociación en navegador.
- **Cambio:** usar key propia; eliminar settings y `app_settings`; diferir enmiendas con la política anterior; sustituir NOTIFY por refresco periódico entre vistas si hace falta. Elegir inicialmente un modelo y esfuerzo concretos, con una configuración alternativa para comparación acotada. Conservar tests de autorización, concurrencia y recuperación; recortar primero simulación automática extensa, juez y mutantes generales. Desplegar un flujo vertical usable el día 1 y reservar el último día para conversaciones adversariales reales.

**BAJO — 15. Faltan criterios de entrega y métricas precisos (§6–12).**

- **Problema:** TanStack Query proporciona estados, no diseña loading/error/empty. El agregado de uplift no está definido, ni la comparación cuando cambia el alcance. La entrega documental queda demasiado implícita.
- **Escenario:** se presenta como mejora de negociación un aumento debido a añadir entregables; se promedian múltiplos sin ponderar; o el seed idempotente sobrescribe reglas editadas al reiniciar.
- **Cambio:** fijar pantallas y recuperación de errores; mostrar cambios de alcance junto al uplift; excluir ofertas iniciales cero o inexistentes del múltiplo y definir el agregado. El seed debe insertar faltantes sin restablecer perfiles. Añadir checklist explícito: `.env.example`, variables completas, URL, credenciales, modelo/esfuerzo desplegados, instrucciones, repositorio privado e invitación. Verificar login sobre API y streams, arranque desde volumen vacío y reinicio conservando datos.

**Respuestas a §14**

1. **Confirmar texto libre:** sí, cuando genera una excepción. Debe mostrar todos los términos y condiciones que se autorizan y confirmar una revisión persistida exacta. Una instrucción que permanece dentro de reglas no necesita convertirse en `Approval`.

2. **Validar antes de emitir:** sí; retractar no deshace un compromiso ya comunicado. Para cumplir inequívocamente el streaming, emitir unidades de respuesta ya validadas progresivamente. Solo estados de progreso y un texto final constituyen un cumplimiento discutible.

3. **Tablas + checkpoint:** pueden convivir, pero idempotencia sola no basta. Hace falta recuperar operaciones pendientes, reconciliar revisiones y resultados, y tolerar caídas entre ambas persistencias. El checkpoint no debe poder sobrescribir decisiones confirmadas del dominio.

4. **Reglas de manager faltantes:** alcance de producción, revisiones/regrabaciones, derechos detallados, exclusividad temporal y sectorial, inicio del plazo de pago, gastos, cancelación y ausencia de garantías de rendimiento. Negociarlas y registrarlas entra en alcance; ejecutar cobros o entregas no.