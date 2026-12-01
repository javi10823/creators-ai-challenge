APROBADO CON CAMBIOS

## A. Seguimiento de los cuatro hallazgos de v2

| Hallazgo | Estado | Justificación sobre v3 |
|---|---|---|
| **BLOQUEANTE — La prosa puede comprometer** | **RESUELTO a nivel de plan** | §4.1 añade verificación semántica explícita de concesiones, comparación contra términos autorizados, reescritura y respaldo por plantilla; §8 impide emitir antes de validar. Es un compromiso razonable para este brief: conserva negociación y voz sin delegar al redactor la autorización de ofertas o acuerdos. El extractor puede omitir promesas y la tarjeta **no vuelve inocua una contradicción**, pero esa posibilidad residual no justifica exigir prosa completamente templada. La aceptación depende de ejecutar las pruebas adversariales previstas y corregir sus fallos. §0 debe dejar de presentar la cobertura semántica como garantía determinística. |
| **ALTO — La lista se convierte en techo** | **RESUELTO** | §3.2 establece expresamente que la lista no es un máximo, conserva importes superiores y calcula los recargos sobre el contenido negociado. La nueva prohibición de bajar respecto de ofertas anteriores necesita el ajuste de B. |
| **MEDIO — Escalación post-cierre sin salida** | **RESUELTO** | §6 define un flujo propio que registra y comunica la respuesta, resuelve la solicitud y no vuelve a negociar ni modifica el acuerdo. Corregir el diagrama de §4, que todavía muestra un retorno universal a `negotiate`, para que refleje esa excepción. |
| **MEDIO — Uplift para canjes y cambios de alcance** | **RESUELTO** | §6 excluye importes iniciales cero o ausentes del múltiplo individual y agregado; define comparabilidad por entregables, cantidades y días de derechos/exclusividad, y separa los cierres cuyo alcance cambió. |

## B. Hallazgos nuevos

### MEDIO — El máximo histórico ofrecido puede impedir una negociación válida

**Ubicación:** §3.2, nueva invariante de `propose_terms`.

**Escenario:** la marca ofrece USD 1.500 por un Reel, retira esa oferta y comunica que solo tiene USD 1.300. El agente consigue cerrar en USD 1.400, por encima de lista y piso. La regla literal —no proponer menos de lo que la marca «ya ofreció» para el mismo alcance— impide registrar ese resultado. También compara únicamente `content_fee`, aunque puedan cambiar pago, fechas u otras condiciones relevantes.

**Cambio concreto:** proteger la **oferta vigente** de la marca y comparar el conjunto de condiciones, no el máximo histórico. No contraofertar por debajo de una oferta vigente equivalente; permitir negociar tras una retirada o sustitución explícita, conservando el historial y validando las reglas del creador.

### MEDIO — Falta definir el comportamiento ante fallos del nuevo extractor

**Ubicación:** §4.1.

**Escenario:** el verificador devuelve JSON inválido, agota su tiempo o no puede representar una concesión. El plan especifica qué hacer con una afirmación incompatible, pero no con una verificación incompleta. Una implementación que interprete el fallo como «sin afirmaciones» publicaría el borrador sin la nueva protección.

**Cambio concreto:** declarar que errores, salidas inválidas y afirmaciones no representables **impiden publicar el borrador**. Usar la plantilla segura con tarjeta ya autorizada, o un mensaje de espera si no existe oferta autorizada. Añadir esos casos a las pruebas del guard. No requiere otro modelo ni otra capa de arquitectura.

Estos cambios son acotados y no requieren otra revisión del plan.