"""Safe, fixed messages. Used when no negotiation is happening (waiting, farewell) and as the
fallback when a drafted message cannot be verified. They contain no numbers and promise
nothing: everything binding lives on the offer card."""

_T: dict[str, dict[str, str]] = {
    "wait": {
        "en": "Thanks for the details. I'm checking this with {first} and will get back to you shortly.",
        "es": "Gracias por los detalles. Lo estoy consultando con {first} y te respondo en breve.",
        "pt": "Obrigado pelos detalhes. Estou conferindo isso com {first} e retorno em breve.",
    },
    "offer": {
        "en": "Thanks for your message. Here is our offer for this collaboration: the terms on the card below are the ones that apply.",
        "es": "Gracias por tu mensaje. Esta es nuestra propuesta para la colaboración: valen los términos de la tarjeta de abajo.",
        "pt": "Obrigado pela mensagem. Esta é a nossa proposta para a colaboração: valem os termos do cartão abaixo.",
    },
    "ask": {
        "en": "Thanks for reaching out! To put a proposal together I need a bit more information: {missing}.",
        "es": "¡Gracias por escribir! Para armar una propuesta necesito un poco más de información: {missing}.",
        "pt": "Obrigado pelo contato! Para montar uma proposta preciso de mais algumas informações: {missing}.",
    },
    "decline": {
        "en": "Thank you for thinking of {first}. This one isn't a fit right now, but we appreciate the interest.",
        "es": "Gracias por pensar en {first}. Esta propuesta no encaja por ahora, pero valoramos el interés.",
        "pt": "Obrigado por pensar em {first}. Esta proposta não se encaixa por enquanto, mas agradecemos o interesse.",
    },
    "confirm": {
        "en": "Confirmed. The terms on the card are the final ones for this collaboration. Thank you!",
        "es": "Confirmado. Los términos de la tarjeta son los definitivos para esta colaboración. ¡Gracias!",
        "pt": "Confirmado. Os termos do cartão são os definitivos para esta colaboração. Obrigado!",
    },
    "farewell": {
        "en": "Understood, thanks for letting us know. If anything changes, we're here.",
        "es": "Entendido, gracias por avisar. Si algo cambia, acá estamos.",
        "pt": "Entendido, obrigado por avisar. Se algo mudar, estamos por aqui.",
    },
    "post_close": {
        "en": "Thanks! The agreement stays as recorded. I'll check this request with {first} and get back to you.",
        "es": "¡Gracias! El acuerdo queda como está registrado. Consulto este pedido con {first} y te aviso.",
        "pt": "Obrigado! O acordo continua como registrado. Vou consultar este pedido com {first} e te aviso.",
    },
    "relay_note": {
        "en": "I checked with {first}: {note}",
        "es": "Consulté con {first}: {note}",
        "pt": "Conversei com {first}: {note}",
    },
    "relay": {
        "en": "I checked with {first} about your request and will follow up with the answer shortly.",
        "es": "Consulté tu pedido con {first} y te respondo con su decisión en breve.",
        "pt": "Conversei com {first} sobre o seu pedido e retorno com a decisão em breve.",
    },
}


def render(
    kind: str, language: str, *, first: str, missing: list[str] | None = None, note: str = ""
) -> str:
    lang = language if language in ("es", "pt") else "en"
    text = _T[kind][lang]
    return text.format(
        first=first, note=note, missing=", ".join(missing or []) or "the details of the scope"
    )
