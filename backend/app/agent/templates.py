"""Safe, fixed messages. Used when no negotiation is happening (waiting, farewell) and as the
fallback when a drafted message cannot be verified. They contain no numbers and promise
nothing: everything binding lives on the offer card."""

from decimal import Decimal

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
    # Same, with the card's total (computed by code, never by the model) when we have it.
    "offer_total": {
        "en": "Thanks for your message! Here is our offer for this collaboration: {total} in total, with every term on the card below.",
        "es": "¡Gracias por tu mensaje! Esta es nuestra propuesta para la colaboración: {total} en total, con todos los términos en la tarjeta de abajo.",
        "pt": "Obrigado pela mensagem! Esta é a nossa proposta para a colaboração: {total} no total, com todos os termos no cartão abaixo.",
    },
    "ask": {
        "en": "Thanks for reaching out! To put a proposal together I need a bit more information: {missing}.",
        "es": "¡Gracias por escribir! Para armar una propuesta necesito un poco más de información: {missing}.",
        "pt": "Obrigado pelo contato! Para montar uma proposta preciso de mais algumas informações: {missing}.",
    },
    # The same, when we can name the creator's list price for the scope the brand asked about.
    "ask_rate": {
        "en": "Thanks for reaching out! The rate for that scope is {total}. To put the proposal together I need a bit more information: {missing}.",
        "es": "¡Gracias por escribir! La tarifa para ese alcance es {total}. Para armar la propuesta necesito un poco más de información: {missing}.",
        "pt": "Obrigado pelo contato! A tarifa para esse escopo é {total}. Para montar a proposta preciso de mais algumas informações: {missing}.",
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


def money(amount: Decimal, language: str) -> str:
    """ "$1,650" in English, "USD 1.650" in Spanish and Portuguese (cents only when not whole)."""
    whole = amount == amount.to_integral_value()
    body = f"{amount:,.0f}" if whole else f"{amount:,.2f}"
    if language in ("es", "pt"):
        body = body.replace(",", "X").replace(".", ",").replace("X", ".")
        return f"USD {body}"
    return f"${body}"


def render(
    kind: str,
    language: str,
    *,
    first: str,
    missing: list[str] | None = None,
    note: str = "",
    total: Decimal | None = None,
) -> str:
    lang = language if language in ("es", "pt") else "en"
    if total is not None and kind in ("offer", "ask"):
        kind = "offer_total" if kind == "offer" else "ask_rate"
    text = _T[kind][lang]
    return text.format(
        first=first,
        note=note,
        missing=", ".join(missing or []) or "the details of the scope",
        total=money(total, lang) if total is not None else "",
    )
