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
    # The brand writes again while the creator is deciding: acknowledge it, do not repeat.
    "wait_more": {
        "en": "Got it, I've added that to what I'm checking with {first}. I'll come back to you as soon as I hear back.",
        "es": "Anotado, lo sumo a lo que estoy consultando con {first}. Te escribo apenas tenga respuesta.",
        "pt": "Anotado, incluí isso no que estou conferindo com {first}. Te escrevo assim que tiver resposta.",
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
    # Mid-conversation versions: no "thanks for reaching out" after the first message, and the
    # offer names what the total buys, so "$900" can never be read as the price of two pieces.
    "offer_scope": {
        "en": "Here is the updated offer: {scope}, {total} in total. Every term is on the card below; does it work for you?",
        "es": "Te paso la propuesta actualizada: {scope}, {total} en total. Todos los términos están en la tarjeta de abajo; ¿te sirve?",
        "pt": "Segue a proposta atualizada: {scope}, {total} no total. Todos os termos estão no cartão abaixo; funciona para vocês?",
    },
    "ask_followup": {
        "en": "Before I can send the full offer I need one more thing: {missing}.",
        "es": "Para mandarte la propuesta completa me falta un dato: {missing}.",
        "pt": "Para mandar a proposta completa falta um dado: {missing}.",
    },
    "ask_rate_followup": {
        "en": "The rate for that scope is {total}. Before I can send the full offer I need one more thing: {missing}.",
        "es": "La tarifa para ese alcance es {total}. Para mandarte la propuesta completa me falta un dato: {missing}.",
        "pt": "A tarifa para esse escopo é {total}. Para mandar a proposta completa falta um dado: {missing}.",
    },
    # Used instead when the follow-up would repeat the previous message word for word.
    "ask_again": {
        "en": "To move this forward I still need {missing}. As soon as I have it, the full offer goes out.",
        "es": "Para avanzar todavía me falta {missing}. Apenas lo tenga, te mando la propuesta completa.",
        "pt": "Para avançar ainda falta {missing}. Assim que eu tiver, mando a proposta completa.",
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
    scope: str | None = None,
    followup: bool = False,
    previous: str | None = None,
) -> str:
    """`followup`: the agent already wrote in this conversation, so no opening thanks.
    `scope`: what an offer's total buys ("1 YouTube Short"). `previous`: the agent's last
    message, never repeated word for word."""
    lang = language if language in ("es", "pt") else "en"
    if kind == "offer" and total is not None:
        kind = "offer_scope" if scope else "offer_total"
    elif kind == "ask":
        kind = {
            (False, False): "ask",
            (False, True): "ask_rate",
            (True, False): "ask_followup",
            (True, True): "ask_rate_followup",
        }[(followup, total is not None)]
    values = {
        "first": first,
        "note": note,
        "missing": ", ".join(missing or []) or "the details of the scope",
        "total": money(total, lang) if total is not None else "",
        "scope": scope or "",
    }
    text = _T[kind][lang].format(**values)
    if previous and text.strip() == previous.strip() and kind.startswith("ask"):
        text = _T["ask_again"][lang].format(**values)
    return text


def scope_text(lines: list[tuple[int, str]]) -> str:
    """ "2 × YouTube Short + Instagram Reel" from (quantity, label) pairs."""
    return " + ".join(f"{q} × {label}" if q > 1 else label for q, label in lines)
