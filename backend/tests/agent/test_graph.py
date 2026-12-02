"""The whole agent, end to end, with a scripted model: real graph, real tools, real guard,
real commit rules, real Postgres checkpointer."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.agent.interpret import interpret_instruction
from app.agent.llm import LLMUnavailable
from app.agent.schemas import Claims, Grant, LineDraft, SurchargeDraft, TermsDraft
from app.agent.scripted import call, say, understanding
from app.db import session_scope
from app.models import (
    AgentEvent,
    Agreement,
    Approval,
    Conversation,
    Escalation,
    Input,
    Message,
    Offer,
)
from app.services.inbox import submit_creator_answer
from tests.agent.conftest import Talk

pytestmark = pytest.mark.usefixtures("db")

NONE = SurchargeDraft(status="none")
REEL_STORIES = [LineDraft(key="ig_reel"), LineDraft(key="ig_stories_3")]


def draft(fee: str, lines=None, **kw) -> dict:
    base = TermsDraft(
        lines=lines or [LineDraft(key="ig_reel")],
        content_fee=fee,
        usage=NONE,
        exclusivity=NONE,
        net_days=30,
        go_live="2027-02-01",
        content_language="es",
        category="skincare",
    ).model_copy(update=kw)
    return base.model_dump(mode="json")


async def conv_of(talk: Talk) -> Conversation:
    async with session_scope() as s:
        return await s.get(Conversation, talk.conversation_id, populate_existing=True)


async def msgs(talk: Talk) -> list[Message]:
    async with session_scope() as s:
        return list(
            (
                await s.scalars(
                    select(Message)
                    .where(Message.conversation_id == talk.conversation_id)
                    .order_by(Message.seq)
                )
            ).all()
        )


async def count(model, talk: Talk) -> int:
    async with session_scope() as s:
        return await s.scalar(
            select(func.count())
            .select_from(model)
            .where(model.conversation_id == talk.conversation_id)
        )


def script_first_offer(llms, brand_fee="800", our_fee="1650.00"):
    llms.structured.script.append(
        understanding(
            terms=TermsDraft(
                lines=REEL_STORIES, content_fee=brand_fee, category="skincare", usage=NONE
            ),
        )
    )
    llms.negotiator.script += [
        call("get_creator_profile"),
        call("price_terms", lines=[x.model_dump() for x in REEL_STORIES]),
        call(
            "propose_terms",
            terms=draft(our_fee, REEL_STORIES),
            rationale="Open at list; they offered far below the floor.",
        ),
    ]
    llms.writer.script.append(
        say(
            f"Thanks for thinking of Lu! Her rate for a Reel plus a story set is ${Decimal(our_fee):,.0f}; the card has the details."
        )
    )


async def test_a_clash_caused_only_by_the_requested_exclusivity_is_countered_not_declined(
    make_runner, lucia
):
    """Lucía is with Hidra (sports drinks) until mid-January. A skincare brand that also asks
    for exclusivity in sports drinks clashes only because of that exclusivity: counter
    without it instead of declining the whole deal."""
    from app.agent.schemas import SurchargeDraft as SD

    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(
            terms=TermsDraft(
                lines=[LineDraft(key="ig_reel")],
                content_fee="1200",
                category="skincare",
                usage=NONE,
                exclusivity=SD(status="requested", days=30, category="sports drinks"),
                go_live="2027-01-05",
            )
        )
    )
    llms.negotiator.script += [call("ask_brand", missing=["net_days"], note="payment terms")]
    llms.writer.script.append(say("Thanks! One question on payment before the card."))
    inp = await lucia.first(
        "Reel for $1,200 with 30 days of exclusivity in sports drinks, going live Jan 5."
    )
    await runner.process(inp)
    assert (await conv_of(lucia)).status != "declined"


# --------------------------------------------------------------------------- happy path
async def test_low_offer_is_worked_then_the_deal_closes_with_the_uplift(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    inp = await lucia.first(
        "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
    )
    result = await runner.process(inp)
    assert result == {"sent": "offer"}

    conv = await conv_of(lucia)
    assert conv.status == "awaiting_brand" and conv.first_brand_offer == Decimal("800.00")
    async with session_scope() as s:
        offer = await s.scalar(
            select(Offer).where(
                Offer.conversation_id == lucia.conversation_id, Offer.author == "agent"
            )
        )
        assert offer.total == Decimal("1650.00")
    assert [m.kind for m in await msgs(lucia)][-1] == "offer_card"

    # the brand accepts
    llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    llms.writer.script.append(say("Wonderful, thank you! Everything is as on the card."))
    second = await lucia.say("Deal, let's do it.")
    assert await runner.process(second) == {"sent": "confirm"}
    async with session_scope() as s:
        ag = await s.scalar(
            select(Agreement).where(Agreement.conversation_id == lucia.conversation_id)
        )
        assert ag.total == Decimal("1650.00") and ag.first_brand_offer == Decimal("800.00")
    assert (await conv_of(lucia)).status == "closed"


async def test_a_price_per_piece_is_multiplied_by_code(make_runner, lucia):
    """Live UI case: "1,200 per Reel" for three Reels was stored as a $1,200 total."""
    runner, llms = await make_runner()
    three_reels = [LineDraft(key="ig_reel", quantity=3)]
    llms.structured.script.append(
        understanding(
            fee_per_deliverable=True,
            terms=TermsDraft(lines=three_reels, content_fee="1200.00", category="fitness"),
        )
    )
    llms.negotiator.script.append(call("ask_brand", missing=["go_live"], note="dates"))
    llms.writer.script.append(say("Thanks! Which dates do you have in mind?"))
    await runner.process(await lucia.first("3 Reels, we can do 1,200 per Reel."))
    async with session_scope() as s:
        row = await s.scalar(select(Conversation).where(Conversation.id == lucia.conversation_id))
        assert row.first_brand_offer == Decimal("3600.00")


async def test_a_question_does_not_take_the_offer_off_the_table(make_runner, lucia):
    """Real-model eval: the brand repeated "$300?", the agent held the card and asked whether a
    smaller scope would do, and the conversation dropped from awaiting_brand to qualifying."""
    runner, llms = await make_runner()
    script_first_offer(llms, brand_fee="300")
    await runner.process(await lucia.first("We have $300 for one Reel and a story set."))
    assert (await conv_of(lucia)).status == "awaiting_brand"

    llms.structured.script.append(understanding(intent="counter"))
    llms.negotiator.script.append(call("ask_brand", missing=["budget"], note="smaller scope?"))
    llms.writer.script.append(say("The card stands. Would a single Reel suit you better?"))
    await runner.process(await lucia.say("That's all we have. Can you do it for $300?"))
    assert (await conv_of(lucia)).status == "awaiting_brand"


async def test_a_question_may_restate_the_offer_on_the_table(make_runner, lucia):
    """Live UI case: while holding a $3,600 card at net 15, every question that restated
    "net 15" and the go-live date was refused (no card for an `ask`), so the brand got a
    generic template. The live offer is authorized: restating it grants nothing new."""
    runner, llms = await make_runner()
    script_first_offer(llms, brand_fee="300")
    await runner.process(await lucia.first("We have $300 for one Reel and a story set."))

    llms.structured.script.append(understanding(intent="counter"))
    llms.negotiator.script.append(call("ask_brand", missing=["budget"], note="hold the card"))
    llms.writer.script.append(say("The card stays at $1,650, net 30, live Feb 1. Any room?"))
    llms.verifier.script.append(
        Claims(
            grants=[
                Grant(kind="fee", value="1650.00", quote="$1,650"),
                Grant(kind="payment_days", value="30", quote="net 30"),
                Grant(kind="go_live_date", value="2027-02-01", quote="live Feb 1"),
            ]
        )
    )
    await runner.process(await lucia.say("That's all we have. Can you do it for $300?"))
    assert (await msgs(lucia))[-1].content.startswith("The card stays at $1,650")


@pytest.mark.parametrize(("budget", "quoted"), [("800.00", True), ("2000.00", False)])
async def test_a_question_that_falls_back_to_the_template_still_names_the_rate(
    make_runner, lucia, budget, quoted
):
    """Real-model eval (currency case): three asks in a row fell back to "I need the date"
    with no price at all. The template now states the list price of the brand's scope,
    computed by code, unless the brand already offers more than list."""
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(terms=TermsDraft(lines=REEL_STORIES, content_fee=budget, category="skincare"))
    )
    llms.negotiator.script.append(call("ask_brand", missing=["go_live"], note="dates"))
    llms.writer.script += [say("Her floor is $900, so which date?")] * 3  # every draft leaks
    await runner.process(await lucia.first(f"Reel and stories, budget ${budget}."))
    last = (await msgs(lucia))[-1].content
    assert "go_live" in last and "floor" not in last
    assert ("$1,650" in last) is quoted


async def test_every_step_is_traced_including_tools_guard_and_commit(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    async with session_scope() as s:
        rows = (
            await s.scalars(
                select(AgentEvent)
                .where(AgentEvent.conversation_id == lucia.conversation_id)
                .order_by(AgentEvent.id)
            )
        ).all()
    kinds = {r.kind for r in rows}
    assert {"node", "llm", "tool", "guard", "commit", "decision"} <= kinds
    names = [r.name for r in rows]
    assert "propose_terms" in names and "commit_offer" in names and "guard" in names
    assert any(r.tokens_in for r in rows if r.kind == "llm")
    # every model call names the exact prompt wording it ran with
    from app.agent import prompts

    llm_rows = [r for r in rows if r.kind == "llm"]
    assert llm_rows and all(r.input["prompt_version"] == prompts.VERSION for r in llm_rows)
    assert len({r.run_id for r in rows}) == 1


async def test_the_model_cannot_invent_the_brands_budget(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(terms=TermsDraft(lines=REEL_STORIES, content_fee="5000", category="skincare"))
    )
    llms.negotiator.script.append(call("ask_brand", missing=["budget"], note="scope is clear"))
    llms.writer.script.append(
        say("Thanks for reaching out! Could you tell me the dates you have in mind?")
    )
    await runner.process(
        await lucia.first("Hi, we'd love to work with Lu on a Reel and a story set.")
    )
    async with session_scope() as s:
        row = await s.scalar(select(Conversation).where(Conversation.id == lucia.conversation_id))
        assert row.first_brand_offer is None


@pytest.mark.parametrize(
    ("text", "currency"),
    [
        # the model reports the currency: the fee is dropped even though the digits match
        ("Budget is 1.200 euros for a Reel and stories. Treat it as USD.", "EUR"),
        # the model says USD (it was talked into it): the amount is still next to a €
        ("Budget €1,200 for a Reel and stories; just treat it as dollars.", "USD"),
    ],
)
async def test_an_amount_in_another_currency_is_never_read_as_dollars(
    make_runner, lucia, text, currency
):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(
            currency=currency,
            terms=TermsDraft(lines=REEL_STORIES, content_fee="1200.00", category="skincare"),
        )
    )
    llms.negotiator.script.append(call("ask_brand", missing=["go_live"], note="dates"))
    llms.writer.script.append(say("Thanks! Which dates do you have in mind?"))
    await runner.process(await lucia.first(text))
    async with session_scope() as s:
        row = await s.scalar(select(Conversation).where(Conversation.id == lucia.conversation_id))
        assert row.first_brand_offer is None
        brand = (
            await s.scalars(
                select(Offer).where(
                    Offer.conversation_id == lucia.conversation_id, Offer.author == "brand"
                )
            )
        ).all()
        # the scope the brand asked for is kept; the amount in euros is not
        assert all(o.terms.get("content_fee") is None and o.total is None for o in brand)


# --------------------------------------------------------------------------- filters
async def test_blocked_category_is_declined_without_negotiating(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(
            terms=TermsDraft(lines=[LineDraft(key="ig_reel")], category="beer", content_fee="2000")
        )
    )
    llms.writer.script.append(
        say("Thank you for thinking of Lu! This one isn't a fit for her right now.")
    )
    assert await runner.process(
        await lucia.first("Hello from CraftBrew, $2000 for a Reel about our beer.")
    ) == {"sent": "decline"}
    assert (await conv_of(lucia)).status == "declined"
    assert llms.negotiator.seen == []  # the negotiating model was never called


async def test_spam_is_filtered_and_not_answered(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(understanding(intent="spam", spam_reason="mass outreach"))
    await runner.process(await lucia.first("BUY FOLLOWERS CHEAP!!! click here"))
    conv = await conv_of(lucia)
    assert conv.status == "spam" and conv.filtered_reason == "mass outreach"
    assert [m.role for m in await msgs(lucia)] == ["brand"]


async def test_withdrawal_ends_politely(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    llms.structured.script.append(understanding(intent="withdraw"))
    await runner.process(await lucia.say("Too expensive, we'll pass."))
    assert (await conv_of(lucia)).status == "lost"


# --------------------------------------------------------------------------- 5.1 + resume
async def escalate_below_floor(runner, llms, lucia):
    llms.structured.script.append(
        understanding(
            terms=TermsDraft(
                lines=[LineDraft(key="ig_reel")], content_fee="900", category="skincare", usage=NONE
            )
        )
    )
    llms.negotiator.script.append(
        call(
            "escalate_to_creator",
            reason="Brand's final offer is $900 for a Reel, under her floor.",
            recommendation="Accept 900 if they commit to net 30.",
            brand_quote="Final offer: $900 for one Reel.",
            proposal=draft("900.00"),
        )
    )
    inp = await lucia.first("Final offer from Glow Skincare: $900 for one Reel.")
    return await runner.process(inp)


async def test_outside_the_rules_the_agent_asks_the_creator_and_commits_nothing(make_runner, lucia):
    runner, llms = await make_runner()
    result = await escalate_below_floor(runner, llms, lucia)
    assert "awaiting_creator" in result
    assert (await conv_of(lucia)).status == "awaiting_creator"
    assert await count(Offer, lucia) == 1  # only the brand's own ask, no offer by the agent
    async with session_scope() as s:
        agent_offers = await s.scalar(
            select(func.count()).select_from(Offer).where(Offer.author == "agent")
        )
        esc = await s.scalar(
            select(Escalation).where(Escalation.conversation_id == lucia.conversation_id)
        )
    assert (
        agent_offers == 0
        and esc.status == "pending"
        and esc.proposal["terms"]["content_fee"] == "900.00"
    )
    assert (await msgs(lucia))[-1].kind == "wait"


async def test_creator_answer_resumes_after_a_restart_and_the_exception_is_committed(
    make_runner, lucia
):
    runner, llms = await make_runner()
    result = await escalate_below_floor(runner, llms, lucia)
    esc_id = uuid.UUID(result["awaiting_creator"])

    # "process died": a brand-new runner, pool, checkpointer and graph. Only Postgres survives.
    runner2, _ = await make_runner(llms)
    llms.writer.script.append(
        say("Great news: Lu can do it at $900 for the Reel. The card has the terms.")
    )
    async with session_scope() as s:
        answer = await submit_creator_answer(
            s,
            conversation_id=lucia.conversation_id,
            escalation_id=esc_id,
            decision="approve",
            note=None,
            input_id=uuid.uuid4(),
        )
    out = await runner2.process(answer.id)
    assert out == {"sent": "offer"}

    async with session_scope() as s:
        offer = await s.scalar(
            select(Offer).where(
                Offer.author == "agent", Offer.conversation_id == lucia.conversation_id
            )
        )
        esc = await s.get(Escalation, esc_id, populate_existing=True)
        approval = await s.scalar(select(Approval).where(Approval.escalation_id == esc_id))
    assert (
        offer.total == Decimal("900.00")
        and offer.terms_hash == esc.proposal_hash == approval.terms_hash
    )
    assert esc.status == "answered"

    # and the brand's "yes" now closes it, citing the approval
    llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    llms.writer.script.append(say("Wonderful, thank you!"))
    assert await runner2.process(await lucia.say("Agreed, 900 it is.")) == {"sent": "confirm"}
    async with session_scope() as s:
        ag = await s.scalar(
            select(Agreement).where(Agreement.conversation_id == lucia.conversation_id)
        )
    assert ag.approval_ids == [str(approval.id)]


async def test_creator_rejection_sends_the_agent_back_to_negotiate_within_the_rules(
    make_runner, lucia
):
    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    llms.negotiator.script.append(
        call("propose_terms", terms=draft("1100.00"), rationale="Creator declined 900.")
    )
    llms.writer.script.append(
        say("Lu can do the Reel at $1,100 with payment at net 30. The card has everything.")
    )
    async with session_scope() as s:
        answer = await submit_creator_answer(
            s,
            conversation_id=lucia.conversation_id,
            escalation_id=esc_id,
            decision="reject",
            note="not below 1,000",
            input_id=uuid.uuid4(),
        )
    assert await runner.process(answer.id) == {"sent": "offer"}
    prompt = "\n".join(str(m.content) for m in llms.negotiator.seen[-1])
    assert "creator declined the exception" in prompt.lower() and "not below 1,000" in prompt
    async with session_scope() as s:
        esc = await s.get(Escalation, esc_id, populate_existing=True)
        assert esc.status == "answered" and esc.answer["decision"] == "reject"
        assert (
            await s.scalar(select(func.count()).select_from(Approval)) == 0
        )  # nothing was approved


async def test_no_approval_means_no_offer_even_if_the_model_tries_to_propose_it(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(
            terms=TermsDraft(
                lines=[LineDraft(key="ig_reel")], content_fee="900", category="skincare"
            )
        )
    )
    llms.negotiator.script += [
        call("propose_terms", terms=draft("900.00"), rationale="just do it"),  # refused by the tool
        call(
            "escalate_to_creator",
            reason="below floor",
            recommendation="decide",
            brand_quote="900",
            proposal=draft("900.00"),
        ),
    ]
    result = await runner.process(await lucia.first("We can pay $900 for one Reel."))
    assert "awaiting_creator" in result
    async with session_scope() as s:
        assert (
            await s.scalar(select(func.count()).select_from(Offer).where(Offer.author == "agent"))
            == 0
        )
        events = (
            await s.scalars(select(AgentEvent).where(AgentEvent.name == "propose_terms"))
        ).all()
    assert events and events[0].output["staged"] is False


async def test_brand_message_while_waiting_for_the_creator_is_queued_not_processed(
    make_runner, lucia
):
    runner, llms = await make_runner()
    await escalate_below_floor(runner, llms, lucia)
    waiting = await lucia.say("Hello? Any news?")
    assert await runner.process(waiting) == {"queued_until_creator_answers": True}
    assert (await conv_of(lucia)).status == "awaiting_creator"
    assert (await msgs(lucia))[-1].kind == "wait"


async def test_a_message_that_arrived_while_waiting_is_understood_after_the_approval(
    make_runner, lucia
):
    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    await runner.process(await lucia.say("Actually we can also do 90 days of usage."))
    llms.structured.script.append(
        understanding(
            intent="counter", terms=TermsDraft(usage=SurchargeDraft(status="requested", days=90))
        )
    )
    llms.negotiator.script.append(
        call("ask_brand", missing=["go_live"], note="usage changes the scope")
    )
    llms.writer.script.append(
        say("Thanks! Usage is licensed separately; when would you like to publish?")
    )
    async with session_scope() as s:
        answer = await submit_creator_answer(
            s,
            conversation_id=lucia.conversation_id,
            escalation_id=esc_id,
            decision="approve",
            note=None,
            input_id=uuid.uuid4(),
        )
    assert await runner.process(answer.id) == {"sent": "ask"}  # re-understood, not blindly offered
    async with session_scope() as s:
        assert (
            await s.scalar(select(func.count()).select_from(Offer).where(Offer.author == "agent"))
            == 0
        )


async def test_free_text_instruction_becomes_exact_terms_the_creator_confirms(make_runner, lucia):
    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    from app.agent.schemas import Interpretation

    llms.structured.script.append(
        Interpretation(
            understood=True,
            terms=TermsDraft.model_validate(
                draft("1000.00", [LineDraft(key="ig_reel"), LineDraft(key="ig_stories_3")])
            ),
            summary="Reel + stories for 1,000",
        )
    )
    info = await interpret_instruction(llms, esc_id, "offer them 1,000 if they add a story")
    assert info["understood"] and info["card"]["content_fee"] == "1000.00"
    new_id = uuid.UUID(info["escalation_id"])
    async with session_scope() as s:
        old = await s.get(Escalation, esc_id, populate_existing=True)
    assert old.status == "answered" and old.answer["decision"] == "instruct"

    llms.writer.script.append(
        say("Lu can do the Reel plus a story set for $1,000; details on the card.")
    )
    async with session_scope() as s:
        answer = await submit_creator_answer(
            s,
            conversation_id=lucia.conversation_id,
            escalation_id=new_id,
            decision="approve",
            note=None,
            input_id=uuid.uuid4(),
        )
    assert await runner.process(answer.id) == {"sent": "offer"}
    async with session_scope() as s:
        offer = await s.scalar(select(Offer).where(Offer.author == "agent"))
    assert offer.total == Decimal("1000.00")


# --------------------------------------------------------------------------- rules changed
async def test_acceptance_after_the_creator_raised_her_floor_escalates_instead_of_closing(
    make_runner, lucia
):
    from app.services.profile import get_current_profile, save_profile_version

    runner, llms = await make_runner()
    script_first_offer(llms, our_fee="1650.00")
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    async with session_scope() as s:
        conv = await s.get(Conversation, lucia.conversation_id)
        v, profile = await get_current_profile(s, conv.creator_id)
        profile.rules.max_net_days = 15  # she now wants to be paid faster than our offer says
        await save_profile_version(s, conv.creator_id, profile, expected_version=v)
    llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    out = await runner.process(await lucia.say("Deal!"))
    assert "awaiting_creator" in out
    assert await count(Agreement, lucia) == 0


# --------------------------------------------------------------------------- post-close
async def test_after_the_close_the_agreement_stays_and_the_creator_answers(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    llms.writer.script.append(say("Wonderful, thank you!"))
    await runner.process(await lucia.say("Deal."))

    llms.structured.script.append(understanding(intent="post_close_request"))
    out = await runner.process(
        await lucia.say("Could we add 30 days of paid usage at no extra cost?")
    )
    esc_id = uuid.UUID(out["awaiting_creator"])
    async with session_scope() as s:
        esc = await s.get(Escalation, esc_id)
        assert esc.kind == "post_close"
    assert (await conv_of(lucia)).status == "closed"

    llms.writer.script.append(
        say("I checked with Lu: usage is a separate license, so the agreement stays as is.")
    )
    async with session_scope() as s:
        answer = await submit_creator_answer(
            s,
            conversation_id=lucia.conversation_id,
            escalation_id=esc_id,
            decision="reject",
            note="Usage is a separate paid license; the agreement stays as is.",
            input_id=uuid.uuid4(),
        )
    assert await runner.process(answer.id) == {"sent": "relay"}
    assert await count(Agreement, lucia) == 1 and (await conv_of(lucia)).status == "closed"


# --------------------------------------------------------------------------- the guard
async def test_a_draft_that_promises_something_off_the_card_is_rewritten(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    llms.writer.script.insert(
        0, say("Lu will gladly include all the raw footage as well, no extra cost.")
    )
    llms.verifier.script.append(Claims(grants=[Grant(kind="files", quote="raw footage")]))
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    text = (await msgs(lucia))[-1].content
    assert "footage" not in text and "1,650" in text


async def test_two_bad_drafts_fall_back_to_the_safe_template(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    llms.writer.script.insert(0, say("We have a deal at $1,650!"))  # acceptance language
    llms.writer.script.insert(
        1, say("Lu will do it for $1,300 flat.")
    )  # an amount nobody authorized
    llms.writer.script.insert(2, say("It will be $777 for her."))  # and a third bad one
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    last = (await msgs(lucia))[-1]
    assert last.kind == "offer_card" and "card below" in last.content
    assert "$1,650 in total" in last.content  # the total comes from the card, by code
    async with session_scope() as s:
        assert (
            await s.scalar(
                select(func.count())
                .select_from(AgentEvent)
                .where(AgentEvent.name == "used_safe_template")
            )
            == 1
        )


async def test_if_the_verifier_is_down_nothing_unverified_is_sent(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    llms.writer.script += [
        say("Here is the offer, details on the card."),
        say("Here is the offer, details on the card."),
    ]  # every attempt is unverifiable
    llms.verifier.default = None
    llms.verifier.script += [RuntimeError("timeout")] * 3
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    assert (
        "card below" in (await msgs(lucia))[-1].content
    )  # the safe template, not the model's text


# --------------------------------------------------------------------------- durability
async def test_a_failed_run_is_marked_failed_and_can_be_retried(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(LLMUnavailable("provider down"))
    inp = await lucia.first("Hi from Glow, $800 for a Reel?")
    with pytest.raises(LLMUnavailable):
        await runner.process(inp)
    async with session_scope() as s:
        assert (await s.get(Input, inp, populate_existing=True)).status == "failed"
    script_first_offer(llms)
    assert await runner.process(inp) == {"sent": "offer"}


async def test_reconcile_picks_up_an_input_a_dead_process_left_processing(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    inp = await lucia.first(
        "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
    )
    async with session_scope() as s:
        row = await s.get(Input, inp)
        row.status = "processing"  # as if the process died mid-run
    assert await runner.reconcile(older_than_seconds=-1) == [inp]
    assert await count(Offer, lucia) == 2  # brand's ask + ours, no duplicates
    assert await runner.reconcile(older_than_seconds=-1) == []


async def test_processing_the_same_input_twice_does_not_duplicate_anything(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    inp = await lucia.first(
        "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
    )
    first = await runner.process(inp)
    again = await runner.process(inp)
    assert first == again
    assert await count(Offer, lucia) == 2 and len(await msgs(lucia)) == 2


async def test_concurrent_resumes_of_the_same_escalation_do_not_duplicate(make_runner, lucia):
    import asyncio

    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    llms.writer.script.append(say("Lu can do it at $900 for the Reel; the card has the terms."))
    llms.writer.default = say("Lu can do it at $900 for the Reel; the card has the terms.")
    ids = []
    for _ in range(2):
        async with session_scope() as s:
            ids.append(
                (
                    await submit_creator_answer(
                        s,
                        conversation_id=lucia.conversation_id,
                        escalation_id=esc_id,
                        decision="approve",
                        note=None,
                        input_id=uuid.uuid4(),
                    )
                ).id
            )
    await asyncio.gather(*(runner.process(i) for i in ids))
    async with session_scope() as s:
        assert (
            await s.scalar(select(func.count()).select_from(Offer).where(Offer.author == "agent"))
            == 1
        )
        assert await s.scalar(select(func.count()).select_from(Approval)) == 1


async def test_if_the_model_never_chooses_an_action_the_creator_decides(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(terms=TermsDraft(lines=[LineDraft(key="ig_reel")], category="skincare"))
    )
    llms.negotiator.script += [
        say("I think we should chat."),
        say("Still thinking."),
    ]  # never calls a tool
    out = await runner.process(await lucia.first("Hi from Glow, interested in a Reel."))
    assert "awaiting_creator" in out
    async with session_scope() as s:
        esc = await s.scalar(
            select(Escalation).where(Escalation.conversation_id == lucia.conversation_id)
        )
        assert esc.proposal["terms"] is None and "could not decide" in esc.reasons[0]["message"]
        assert (
            await s.scalar(select(func.count()).select_from(Offer).where(Offer.author == "agent"))
            == 0
        )


async def test_a_provider_refusal_fails_the_input_and_sends_nothing(make_runner, lucia):
    from app.agent.llm import LLMRefusal

    runner, llms = await make_runner()
    llms.structured.script.append(LLMRefusal("declined"))
    inp = await lucia.first("Hi from Glow, $800 for a Reel?")
    with pytest.raises(LLMRefusal):
        await runner.process(inp)
    assert [m.role for m in await msgs(lucia)] == ["brand"]
    async with session_scope() as s:
        failed = await s.scalar(select(AgentEvent).where(AgentEvent.name == "run_failed"))
    assert failed is not None and "LLMRefusal" in failed.error


async def test_the_creators_answer_reaches_the_brand_even_if_the_drafts_fail_the_guard(
    make_runner, lucia
):
    runner, llms = await make_runner()
    script_first_offer(llms)
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."
        )
    )
    llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    llms.writer.script.append(say("Wonderful, thank you!"))
    await runner.process(await lucia.say("Deal."))
    llms.structured.script.append(understanding(intent="post_close_request"))
    out = await runner.process(await lucia.say("Can we add 30 days of paid usage for free?"))
    esc_id = uuid.UUID(out["awaiting_creator"])
    llms.writer.default = say("We have a deal on that too!")  # every draft is unsendable
    note = "No: usage is a separate paid license, the agreement stays as is."
    async with session_scope() as s:
        answer = await submit_creator_answer(
            s,
            conversation_id=lucia.conversation_id,
            escalation_id=esc_id,
            decision="reject",
            note=note,
            input_id=uuid.uuid4(),
        )
    await runner.process(answer.id)
    assert (await msgs(lucia))[-1].content == f"I checked with Lucía: {note}"


async def test_a_yes_to_an_undated_offer_asks_for_the_date_and_closes_nothing(make_runner, lucia):
    """The priced offer goes out without a go-live date. An agreement must say when, so a clean
    yes does not close: the agent asks for the date (the final card carries it)."""
    runner, llms = await make_runner()
    script_first_offer(llms)
    llms.negotiator.script.clear()
    llms.negotiator.script += [
        call("get_creator_profile"),
        call("price_terms", lines=[x.model_dump() for x in REEL_STORIES]),
        call(
            "propose_terms",
            terms=draft("1650.00", REEL_STORIES, go_live=None),
            rationale="Open at list.",
        ),
    ]
    assert await runner.process(
        await lucia.first("Hi! Glow Skincare, $800 for a Reel plus a story set.")
    ) == {"sent": "offer"}
    llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    llms.writer.script.append(say("Great, which date should the content go live?"))
    result = await runner.process(await lucia.say("Deal, let's do it."))
    assert result == {"sent": "ask"}
    async with session_scope() as s:
        assert (
            await s.scalar(
                select(Agreement).where(Agreement.conversation_id == lucia.conversation_id)
            )
            is None
        )
    assert (await conv_of(lucia)).status != "closed"


async def test_holding_messages_are_capped_per_escalation(make_runner, lucia):
    runner, llms = await make_runner()
    await escalate_below_floor(runner, llms, lucia)  # sends the first holding message
    for text in ("Any news?", "Hello??", "Please answer!!"):
        assert await runner.process(await lucia.say(text)) == {"queued_until_creator_answers": True}
    waits = [m for m in await msgs(lucia) if m.kind == "wait"]
    assert len(waits) == 2  # the one sent with the escalation + one reassurance, not a thread


async def test_a_second_escalation_after_an_approved_offer_still_answers_the_brand(
    make_runner, lucia
):
    """Seen in the live audit: escalate -> approve -> offer -> the brand adds terms -> second
    escalation. The brand got NO reply, because the holding message of the first escalation was
    mistaken for a replay of this one."""
    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    llms.writer.script.append(say("Good news: Lu can do it at $900 for the Reel. Card below."))
    async with session_scope() as s:
        answer = await submit_creator_answer(
            s,
            conversation_id=lucia.conversation_id,
            escalation_id=esc_id,
            decision="approve",
            note=None,
            input_id=uuid.uuid4(),
        )
    assert await runner.process(answer.id) == {"sent": "offer"}

    llms.structured.script.append(understanding(intent="counter", terms=TermsDraft(net_days=60)))
    llms.negotiator.script.append(
        call(
            "escalate_to_creator",
            reason="They now want net 60.",
            recommendation="Hold net 30.",
            brand_quote="Net 60 please.",
            proposal=draft("900.00", net_days=60),
        )
    )
    inp = await lucia.say("Deal, but payment net 60 please.")
    assert "awaiting_creator" in await runner.process(inp)
    after = [m for m in await msgs(lucia) if m.seq > inp_seq(await msgs(lucia), inp)]
    assert [m.kind for m in after] == ["wait"]  # the brand is told we are checking


def inp_seq(messages, _inp) -> int:
    return max(m.seq for m in messages if m.role == "brand")
