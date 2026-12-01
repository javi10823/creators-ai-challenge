RECHAZADO

Persiste un bloqueo de §5.1: impedir que la prosa cree una fila de acuerdo no impide que comprometa al creador ante la marca. La recuperación durable y el despliegue/local están suficientemente contemplados **a nivel de plan**; no requieren más diseño para aprobarse.

## A. Seguimiento de los 15 hallazgos

| # | Estado | Justificación sobre v2 |
|---|---|---|
| 1 | PARCIAL | Las tarjetas protegen el acuerdo estructurado, pero el redactor sigue libre y el guard comprueba cifras y lenguaje de aceptación, no otros compromisos semánticos (§4). |
| 2 | RESUELTO | Aprobación por hash exacto, vinculada a escalación y conversación; borrador persistido e invalidación al cambiar términos o rechazar (§3.4–5). |
| 3 | RESUELTO | Transacción de compromiso, coordinación mediante lock de creador, reglas vigentes y reevaluación al aceptar ofertas anteriores (§3.4). |
| 4 | RESUELTO | Entradas durables, operaciones identificadas, dominio autoritativo, reconciliación y pruebas entre fronteras de persistencia (§2, §11). |
| 5 | RESUELTO | Interrupción sin efectos previos, recarga de mensajes al reanudar y seed con interrupción real (§4–5, §10). |
| 6 | RESUELTO | Aceptación limpia ligada a oferta, contraoferta ante condiciones nuevas y bloqueo por campos desconocidos o pedidos no estándar (§3–4). |
| 7 | RESUELTO | Elimina enmiendas automáticas y conserva el acuerdo original; los cambios se derivan al creador (§6). |
| 8 | RESUELTO | Separa contenido y recargos, valida componentes, permite excepciones exactas y deriva entregables sin precio al creador (§3.2–5). |
| 9 | RESUELTO | Estándares impresos y pedidos no estándar que bloquean el cierre dan cobertura suficiente para este alcance (§3.1). |
| 10 | RESUELTO | Fechas absolutas, solapamientos, acuerdos nuevos incluidos y aclaración cuando faltan fechas (§3.3). |
| 11 | RESUELTO | `fetch`, recuperación desde dominio, idempotencia, continuidad sin cliente y emisión progresiva validada; prueba pública prevista (§8). |
| 12 | RESUELTO | Pools separados, configuración del saver, `setup()` y versiones fijadas; no supone una transacción compartida (§1). |
| 13 | RESUELTO | Una oferta baja se negocia; la excepción se evalúa sobre lo que propone el agente. Distingue idioma del chat y del contenido (§4). |
| 14 | RESUELTO | Recorta settings, enmiendas, bus y simulación LLM; fija despliegue temprano y último día para negociación (§9–13). |
| 15 | PARCIAL | Incluye entrega, estados UI y seed conservador; falta excluir explícitamente ofertas iniciales de cero y definir “comparables” (§6, §10–12). |

## B. Hallazgos vigentes y nuevos

### BLOQUEANTE — La tarjeta no neutraliza promesas en la prosa
**Persistente: v1 #1; §0 y §4.**

- **Escenario:** en una aclaración o propuesta, el redactor añade «les entregamos también los originales» o «pueden seguir usando el material cuando termine la campaña». No introduce cifras ni declara un cierre. El guard descrito puede dejarlo pasar, aunque esos términos no estén autorizados. Decir que prevalece la tarjeta deja una respuesta contradictoria y no satisface “nunca comprometer”.
- **Cambio concreto:** hacer que cualquier frase que conceda derechos, alcance o condiciones salga de términos autorizados mediante renderizado determinístico. Para tres días, usar bloques conversacionales acotados por intención y voz, seleccionados por el modelo, con argumentos comerciales vinculados a hechos autorizados. Aplicarlo también a aclaraciones, esperas y rechazos. No presentar un filtro de palabras como garantía semántica.

### ALTO — El rango negociable convierte la lista en techo
**Nuevo; §3.2 y estrategia de §4.**

- **Escenario:** una marca ofrece USD 1.500 por un Reel de Lucía, sin derechos adicionales. “El rango negociable es [piso, lista]” y “abre en lista” conducen a rechazar ese importe o contraofertar USD 1.200: se regalan USD 300 sin beneficio para el creador.
- **Cambio concreto:** definir la lista como referencia de apertura cuando no existe una oferta mejor, nunca como máximo autorizado. Conservar ofertas superiores para el mismo alcance y calcular sus recargos sobre el contenido negociado.

### MEDIO — La escalación post-cierre no tiene una salida coherente
**Nuevo; §2, §4 y §6.**

- **Escenario:** la marca pide ampliar derechos después del cierre. Se crea una escalación; al responder el creador, el flujo vuelve a `negotiate`, pero la regla de dominio indica que un acuerdo cerrado no negocia más. La solicitud puede quedar pendiente o entrar en un ciclo de escalaciones.
- **Cambio concreto:** definir una resolución específica de solicitudes post-cierre: registrar la respuesta del creador, marcar la solicitud resuelta y comunicarla sin modificar el acuerdo ni volver a negociación. Si requiere formalizar nuevos términos, dejar explícito que queda fuera de esta demo.

### MEDIO — El uplift sigue indefinido para canjes y cambios de alcance
**Persistente: v1 #15; §6.**

- **Escenario:** una oferta inicial de USD 0 termina en un acuerdo pago y produce división por cero o un múltiplo engañoso. Un cambio de alcance puede entrar en el agregado porque “comparables” no tiene definición.
- **Cambio concreto:** excluir denominadores cero o ausentes del múltiplo individual y agregado. Definir comparabilidad por igualdad de alcance material —entregables, cantidades y derechos—; mostrar los demás cierres por separado, con su cambio de alcance.

## C. Qué recortaría todavía

- **Mutantes:** eliminarlos; conservar pruebas de autorización, concurrencia y recuperación.
- **Property-based sobre `commit_offer`:** sustituirlo inicialmente por casos parametrizados adversariales; ampliarlo solo si sobra tiempo.
- **Comparación de modelos:** hacerla con unos pocos casos discriminantes, sin construir un benchmark.
- **Post-cierre:** limitarlo a registrar y resolver solicitudes, sin propuestas nuevas ni aprobaciones de enmiendas.
- **Pulido de inbox y automatización de escenarios:** posponerlo hasta completar el recorrido público de negociar → escalar → reiniciar → responder → cerrar.

El día 1 debe terminar con ese recorrido vertical desplegado, aunque la UI sea mínima; los bloques de infraestructura no deben consumir esa fecha.