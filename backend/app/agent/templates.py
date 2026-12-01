"""Safe, fixed messages. Used when no negotiation is happening (waiting, farewell) and as the
fallback when a drafted message cannot be verified. They contain no numbers and promise
nothing: everything binding lives on the offer card."""

_T: dict[str, dict[str, str]] = {
    "wait": {
        "en": "Thanks for the details. I'm checking this with {first} and will get back to you shortly.",
        "es": "Gracias por los detalles. Lo estoy consultando con {first} y te respondo en breve.",
    },
    "offer": {
        "en": "Thanks for your message. Here is our offer for this collaboration: the terms on the card below are the ones that apply.",
        "es": "Gracias por tu mensaje. Esta es nuestra propuesta para la colaboración: valen los términos de la tarjeta de abajo.",
    },
    "ask": {
        "en": "Thanks for reaching out! To put a proposal together I need a bit more information: {missing}.",
        "es": "¡Gracias por escribir! Para armar una propuesta necesito un poco más de información: {missing}.",
    },
    "decline": {
        "en": "Thank you for thinking of {first}. This one isn't a fit right now, but we appreciate the interest.",
        "es": "Gracias por pensar en {first}. Esta propuesta no encaja por ahora, pero valoramos el interés.",
    },
    "confirm": {
        "en": "Confirmed. The terms on the card are the final ones for this collaboration. Thank you!",
        "es": "Confirmado. Los términos de la tarjeta son los definitivos para esta colaboración. ¡Gracias!",
    },
    "farewell": {
        "en": "Understood, thanks for letting us know. If anything changes, we're here.",
        "es": "Entendido, gracias por avisar. Si algo cambia, acá estamos.",
    },
    "post_close": {
        "en": "Thanks! The agreement stays as recorded. I'll check this request with {first} and get back to you.",
        "es": "¡Gracias! El acuerdo queda como está registrado. Consulto este pedido con {first} y te aviso.",
    },
    "relay_note": {
        "en": "I checked with {first}: {note}",
        "es": "Consulté con {first}: {note}",
    },
    "relay": {
        "en": "I checked with {first} about your request and will follow up with her answer shortly.",
        "es": "Consulté tu pedido con {first} y te respondo con su decisión en breve.",
    },
}


def render(
    kind: str, language: str, *, first: str, missing: list[str] | None = None, note: str = ""
) -> str:
    lang = "es" if language == "es" else "en"
    text = _T[kind][lang]
    return text.format(
        first=first, note=note, missing=", ".join(missing or []) or "the details of the scope"
    )
