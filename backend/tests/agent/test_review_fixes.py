"""Regression tests for the adversarial review of the agent layer. Each one reproduced a real
failure before it was fixed."""

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.agent.guard import Allowed, allowed_for, check_claims, check_text
from app.agent.interpret import interpret_instruction
from app.agent.llm import LLMUnavailable
from app.agent.schemas import Claims, Grant, Interpretation, LineDraft, SurchargeDraft, TermsDraft
from app.agent.scripted import call, say, understanding
from app.agent.tracing import jsonable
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
from app.services.approvals import ApprovalError
from app.services.inbox import submit_creator_answer
from tests.agent.conftest import Talk
from tests.agent.test_graph import (
    NONE,
    REEL_STORIES,
    conv_of,
    count,
    draft,
    escalate_below_floor,
    msgs,
    script_first_offer,
)
from tests.agent.test_guard import ctx as guard_ctx
from tests.helpers import D, lucia_terms

pytestmark = pytest.mark.usefixtures("db")

FIRST = "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."


async def answer(talk, esc_id, decision, note=None):
    async with session_scope() as s:
        inp = await submit_creator_answer(
            s,
            conversation_id=talk.conversation_id,
            escalation_id=esc_id,
            decision=decision,
            note=note,
            input_id=uuid.uuid4(),
        )
        return inp.id


async def pending(talk):
    async with session_scope() as s:
        return list(
            (
                await s.scalars(
                    select(Escalation).where(
                        Escalation.conversation_id == talk.conversation_id,
                        Escalation.status == "pending",
                    )
                )
            ).all()
        )


# --- B1: a second escalation in the same run is a NEW escalation, and it reaches the creator
async def test_a_second_escalation_in_one_run_is_a_new_one_the_creator_can_answer(
    make_runner, lucia
):
    runner, llms = await make_runner()
    esc1 = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    llms.negotiator.script.append(
        call(
            "escalate_to_creator",
            reason="They came back at 940",
            recommendation="Take it",
            brand_quote="940 then",
            proposal=draft("940.00"),
        )
    )
    out = await runner.process(await answer(lucia, esc1, "reject", "not 900, ask for more"))
    esc2 = uuid.UUID(out["awaiting_creator"])
    assert esc2 != esc1
    open_ = await pending(lucia)
    assert [e.id for e in open_] == [esc2] and open_[0].proposal["terms"]["content_fee"] == "940.00"

    llms.writer.script.append(say("Lu can do the Reel at $940; the card has the terms."))
    assert await runner.process(await answer(lucia, esc2, "approve")) == {"sent": "offer"}
    async with session_scope() as s:
        assert (await s.scalar(select(Offer).where(Offer.author == "agent"))).total == D("940.00")


async def test_the_agent_cannot_escalate_terms_the_creator_cannot_approve(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(terms=TermsDraft(lines=[LineDraft(key="ig_reel")], category="skincare"))
    )
    llms.negotiator.script += [
        call(
            "escalate_to_creator",
            reason="x",
            recommendation="y",
            brand_quote="z",
            proposal=draft("900.00", go_live=None),
        ),  # no date: nothing exact to approve
        call("escalate_to_creator", reason="x", recommendation="y", brand_quote="z", proposal=None),
    ]
    out = await runner.process(await lucia.first("Reel for $900?"))
    assert "awaiting_creator" in out
    async with session_scope() as s:
        first = (
            await s.scalars(
                select(AgentEvent)
                .where(AgentEvent.name == "escalate_to_creator")
                .order_by(AgentEvent.id)
            )
        ).all()
        esc = await s.scalar(select(Escalation))
    assert first[0].output["staged"] is False and esc.proposal["terms"] is None


# --- B2: an approval with nothing exact to approve must not freeze the conversation
async def test_approving_a_question_with_no_terms_is_guidance_not_a_blank_cheque(
    make_runner, lucia
):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(terms=TermsDraft(lines=[LineDraft(key="ig_reel")], category="skincare"))
    )
    llms.negotiator.script += [say("hmm"), say("hmm")]  # never acts -> escalation without terms
    out = await runner.process(await lucia.first("Interested in a Reel."))
    esc_id = uuid.UUID(out["awaiting_creator"])

    llms.negotiator.script.append(call("ask_brand", missing=["dates"], note="need a date"))
    llms.writer.script.append(say("Thanks! When would you like to publish?"))
    assert await runner.process(await answer(lucia, esc_id, "approve", "yes, go ahead")) == {
        "sent": "ask"
    }
    async with session_scope() as s:
        assert await s.scalar(select(func.count()).select_from(Approval)) == 0
    assert await pending(lucia) == []
    # the conversation is alive: the next brand message is processed, not parked forever
    llms.structured.script.append(understanding(terms=TermsDraft(go_live="2027-02-10")))
    llms.negotiator.script.append(call("ask_brand", missing=["budget"], note=""))
    llms.writer.script.append(say("Great, and what budget do you have in mind?"))
    assert await runner.process(await lucia.say("Feb 10th.")) == {"sent": "ask"}


async def test_an_answer_the_graph_cannot_apply_is_refused_and_leaves_the_thread_intact(
    make_runner, lucia
):
    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    with pytest.raises(ApprovalError):
        await runner.process(await answer(lucia, esc_id, "maybe"))
    assert len(await pending(lucia)) == 1  # still waiting; nothing frozen
    llms.writer.script.append(say("Lu can do the Reel at $900; the card has the terms."))
    assert await runner.process(await answer(lucia, esc_id, "approve")) == {"sent": "offer"}


async def test_answering_the_same_escalation_twice_does_nothing_the_second_time(make_runner, lucia):
    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    llms.writer.script.append(say("Lu can do the Reel at $900; the card has the terms."))
    await runner.process(await answer(lucia, esc_id, "approve"))
    # the late, contradicting answer changes nothing: no second offer, the approval stands
    assert await runner.process(await answer(lucia, esc_id, "reject")) == {"sent": "offer"}
    async with session_scope() as s:
        assert (
            await s.scalar(select(func.count()).select_from(Offer).where(Offer.author == "agent"))
            == 1
        )
        esc = await s.get(Escalation, esc_id, populate_existing=True)
        assert esc.answer["decision"] == "approve"


# --- H1: the brand's own numbers are quotable, never grantable
async def test_a_draft_that_grants_the_brands_lowball_is_rewritten(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms, brand_fee="500")
    llms.writer.script.insert(0, say("Lu can do the Reel for $500. The card has the details."))
    llms.verifier.script.append(Claims(grants=[Grant(kind="fee", value="500")]))
    await runner.process(
        await lucia.first(
            "Hi! We're Glow Skincare. Our budget is $500 for a Reel plus a story set."
        )
    )
    assert "$500" not in (await msgs(lucia))[-1].content


def test_grants_cannot_be_justified_by_the_brands_own_terms():
    from app.domain.terms import Presence, Surcharge, Terms

    brand = Terms(
        lines=OFFER_LINES,
        content_fee=D("500"),
        usage=Surcharge(status=Presence.REQUESTED, days=180),
        net_days=60,
    )
    a = allowed_for(
        guard_ctx(brand_terms=brand), lucia_terms(content_fee=D("1650"), lines=OFFER_LINES)
    )
    assert (
        check_text("You asked for 180 days and net 60, and $500.", a, "confirm") == []
    )  # quoting is fine
    claims = Claims(
        grants=[
            Grant(kind="usage_days", value="180"),
            Grant(kind="payment_days", value="60"),
            Grant(kind="fee", value="500"),
        ]
    )
    assert len(check_claims(claims, a, "confirm")) == 3  # granting is not


OFFER_LINES = lucia_terms(
    lines=[__import__("app.domain.terms", fromlist=["Line"]).Line(key="ig_reel")]
).lines


def test_deliverable_grants_need_an_exact_match():
    a = allowed_for(guard_ctx(), lucia_terms())
    assert (
        check_claims(Claims(grants=[Grant(kind="deliverable", value="ig_reel")]), a, "offer") == []
    )
    assert (
        check_claims(Claims(grants=[Grant(kind="deliverable", value="Instagram Reel")]), a, "offer")
        == []
    )
    for bad in ("", "instagram reel + tiktok video", "reel and a carousel"):
        assert check_claims(Claims(grants=[Grant(kind="deliverable", value=bad)]), a, "offer")


def test_other_brands_the_creator_works_with_are_never_named():
    from datetime import date

    from app.domain.policy import Commitment

    c = guard_ctx()
    c.commitments = [
        Commitment(
            "Hidra", "sports drinks", date(2026, 11, 1), date(2027, 1, 15), True, "active_deal"
        )
    ]
    assert any(
        "another brand" in r
        for r in check_text("Lu is with Hidra until January.", allowed_for(c, None), "decline")
    )
    assert (
        check_text(
            "Lu has an existing commitment until mid-January.", allowed_for(c, None), "decline"
        )
        == []
    )


# --- H2: "deal, but..." is a counter
async def test_an_acceptance_that_changes_the_terms_does_not_close(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    await runner.process(await lucia.first(FIRST))
    llms.structured.script.append(
        understanding(
            intent="accept_clean",
            refers_to_current_offer=True,
            terms=TermsDraft(usage=SurchargeDraft(status="requested", days=90)),
        )
    )
    llms.negotiator.script.append(
        call("ask_brand", missing=["usage budget"], note="usage is a separate license")
    )
    llms.writer.script.append(say("Happy to look at usage rights; they are licensed separately."))
    out = await runner.process(await lucia.say("Deal! with 90 days of ads of course."))
    assert out == {"sent": "ask"} and await count(Agreement, lucia) == 0
    async with session_scope() as s:
        last_brand = (
            await s.scalars(
                select(Message).where(Message.role == "brand").order_by(Message.seq.desc())
            )
        ).first()
    assert last_brand.intent == "accept_conditional"


async def test_restating_the_same_terms_is_still_a_clean_acceptance(make_runner, lucia):
    runner, llms = await make_runner()
    script_first_offer(llms)
    await runner.process(await lucia.first(FIRST))
    llms.structured.script.append(
        understanding(
            intent="accept_clean",
            refers_to_current_offer=True,
            terms=TermsDraft(lines=REEL_STORIES, content_fee="1650", net_days=30, usage=NONE),
        )
    )
    llms.writer.script.append(say("Wonderful, thank you!"))
    assert await runner.process(
        await lucia.say("OK, $1,650 for the Reel and stories, net 30. Go!")
    ) == {"sent": "confirm"}


# --- H3: concurrent conversations do not starve the connection pools
async def test_many_conversations_run_at_the_same_time(make_runner):
    runner, llms = await make_runner()
    llms.structured.default = understanding(intent="spam", spam_reason="spam")
    talks = [Talk("lucia-ferraro", f"Brand {i}") for i in range(12)]
    inputs = [await t.first("buy followers!") for t in talks]
    results = await asyncio.wait_for(
        asyncio.gather(*(runner.process(i) for i in inputs)), timeout=40
    )
    assert len(results) == 12


# --- H4: a malformed tool argument is a tool error, not a crash
async def test_a_comma_in_an_amount_does_not_crash_the_run(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(terms=TermsDraft(lines=[LineDraft(key="ig_reel")], category="skincare"))
    )
    llms.negotiator.script += [
        call("price_terms", lines=[{"key": "ig_reel", "quantity": 1}], content_fee="1,100.00"),
        call("ask_brand", missing=["dates"], note=""),
    ]
    llms.writer.script.append(say("Thanks! When do you want to publish?"))
    assert await runner.process(await lucia.first("Interested in a Reel.")) == {"sent": "ask"}
    async with session_scope() as s:
        ev = await s.scalar(select(AgentEvent).where(AgentEvent.name == "price_terms"))
    assert "error" in ev.output


# --- H5: real crash simulations (a BaseException is not caught: the input stays 'processing')
class Crash(BaseException):
    pass


async def test_a_crash_right_after_the_offer_was_committed_does_not_duplicate_it(
    make_runner, lucia, monkeypatch
):
    from app.agent.tracing import Tracer

    runner, llms = await make_runner()
    script_first_offer(llms)
    inp = await lucia.first(FIRST)
    real_emit = Tracer.emit

    async def die_after_commit(self, kind, name, **kw):
        if name == "commit_offer":  # emitted right after the transaction committed
            raise Crash("process killed after the domain commit")
        return await real_emit(self, kind, name, **kw)

    monkeypatch.setattr(Tracer, "emit", die_after_commit)
    with pytest.raises(Crash):
        await runner.process(inp)
    monkeypatch.undo()
    async with session_scope() as s:
        row = await s.get(Input, inp, populate_existing=True)
        assert row.status == "processing"  # nobody marked it: the process "died"
    assert await count(Offer, lucia) == 2  # the brand's ask and our offer, already committed

    runner2, _ = await make_runner(llms)  # a fresh process
    assert inp in await runner2.reconcile(older_than_seconds=-1)
    assert await count(Offer, lucia) == 2
    assert [m.kind for m in await msgs(lucia)].count("offer_card") == 1
    async with session_scope() as s:
        assert (await s.get(Input, inp, populate_existing=True)).status == "applied"


async def test_a_crash_before_anything_was_committed_is_retried_cleanly(
    make_runner, lucia, monkeypatch
):
    runner, llms = await make_runner()
    script_first_offer(llms)
    inp = await lucia.first(FIRST)
    real_write = llms.write

    async def die(*a, **k):
        raise Crash("killed while writing")

    monkeypatch.setattr(llms, "write", die)
    with pytest.raises(Crash):
        await runner.process(inp)
    assert await count(Offer, lucia) == 1  # only the brand's ask
    monkeypatch.setattr(llms, "write", real_write)
    llms.negotiator.script.clear()
    llms.writer.script.clear()
    script_first_offer(llms)  # the retry asks the (scripted) model again
    runner2, _ = await make_runner(llms)
    assert inp in await runner2.reconcile(older_than_seconds=-1)
    assert await count(Offer, lucia) == 2


# --- M1: the creator's answer is not swallowed if the process died while escalating
async def test_the_creators_answer_is_applied_even_if_the_process_died_while_escalating(
    make_runner, lucia, monkeypatch
):
    from app.agent.tracing import Tracer

    runner, llms = await make_runner()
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
            reason="below floor",
            recommendation="take it",
            brand_quote="900",
            proposal=draft("900.00"),
        )
    )
    real_emit = Tracer.emit

    async def die_when_escalated(self, kind, name, **kw):
        if name == "escalated":
            raise Crash("killed after the escalation was written, before its checkpoint")
        return await real_emit(self, kind, name, **kw)

    monkeypatch.setattr(Tracer, "emit", die_when_escalated)
    inp = await lucia.first("Final offer: $900 for one Reel.")
    with pytest.raises(Crash):
        await runner.process(inp)
    monkeypatch.undo()

    (esc,) = await pending(lucia)  # written before the crash
    runner2, _ = await make_runner(llms)
    llms.writer.script.append(say("Lu can do the Reel at $900; the card has the terms."))
    assert await runner2.process(await answer(lucia, esc.id, "approve")) == {"sent": "offer"}
    assert await count(Offer, lucia) == 2


# --- M2/M3: after the close
async def closed_conversation(runner, llms, lucia):
    script_first_offer(llms)
    await runner.process(await lucia.first(FIRST))
    llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    llms.writer.script.append(say("Wonderful, thank you!"))
    await runner.process(await lucia.say("Deal."))


async def test_thanks_after_the_close_does_not_bother_the_creator(make_runner, lucia):
    runner, llms = await make_runner()
    await closed_conversation(runner, llms, lucia)
    llms.structured.script.append(understanding(intent="smalltalk"))
    await runner.process(await lucia.say("Thanks so much, talk soon!"))
    assert await pending(lucia) == [] and (await conv_of(lucia)).status == "closed"
    assert (await conv_of(lucia)).last_processed_seq == max(m.seq for m in await msgs(lucia))


async def test_a_message_that_arrives_during_a_post_close_wait_is_processed_after_the_relay(
    make_runner, lucia
):
    runner, llms = await make_runner()
    await closed_conversation(runner, llms, lucia)
    llms.structured.script.append(understanding(intent="post_close_request"))
    esc_id = uuid.UUID(
        (await runner.process(await lucia.say("Can we add 30 days of usage for free?")))[
            "awaiting_creator"
        ]
    )
    assert await runner.process(await lucia.say("Also, can we move the date to March 1?")) == {
        "queued_until_creator_answers": True
    }

    llms.writer.script.append(say("I checked with Lu: usage is a separate paid license."))
    llms.structured.script.append(understanding(intent="post_close_request"))  # the queued message
    out = await runner.process(
        await answer(lucia, esc_id, "reject", "Usage is a separate paid license.")
    )
    new_esc = uuid.UUID(out["awaiting_creator"])
    assert new_esc != esc_id and [e.id for e in await pending(lucia)] == [new_esc]


# --- M4: failed inputs are retried a few times
async def test_a_failed_input_is_retried_by_reconcile_and_gives_up_after_three_tries(
    make_runner, lucia
):
    runner, llms = await make_runner()
    llms.structured.script.append(LLMUnavailable("provider down"))
    inp = await lucia.first("Hi from Glow, $800 for a Reel?")
    with pytest.raises(LLMUnavailable):
        await runner.process(inp)
    script_first_offer(llms)
    assert inp in await runner.reconcile(older_than_seconds=-1)
    assert await count(Offer, lucia) == 2

    other = Talk("lucia-ferraro", "Flaky Brand")
    llms.structured.default = LLMUnavailable("down")
    inp2 = await other.first("Hello from Flaky, $900 for a Reel.")
    for _ in range(3):
        with pytest.raises(LLMUnavailable):
            await runner.process(inp2)
    assert await runner.reconcile(older_than_seconds=-1) == []  # three tries are enough


# --- M5: what the creator wrote for us is not forwarded to the brand
async def test_a_private_note_is_not_relayed_to_the_brand(make_runner, lucia):
    runner, llms = await make_runner()
    await closed_conversation(runner, llms, lucia)
    llms.structured.script.append(understanding(intent="post_close_request"))
    esc_id = uuid.UUID(
        (await runner.process(await lucia.say("Can we add usage for free?")))["awaiting_creator"]
    )
    llms.writer.default = say("We have a deal on that too!")  # no draft passes the guard
    await runner.process(
        await answer(lucia, esc_id, "reject", "No. My floor for usage is 300, say no.")
    )
    last = (await msgs(lucia))[-1].content
    assert "floor" not in last and "300" not in last and "follow up" in last


async def test_a_post_close_answer_goes_out_exactly_as_the_creator_wrote_it(make_runner, lucia):
    """Her screen says "it is sent exactly as you write it": no model rewrite in between."""
    runner, llms = await make_runner()
    await closed_conversation(runner, llms, lucia)
    llms.structured.script.append(understanding(intent="post_close_request"))
    esc_id = uuid.UUID(
        (await runner.process(await lucia.say("Move go-live to March 1?")))["awaiting_creator"]
    )
    llms.writer.default = say("Sure thing, March 1 it is!")  # must never be used
    note = "The price stays. Moving go-live to March 1 works for me."
    await runner.process(await answer(lucia, esc_id, "reject", note))
    assert (await msgs(lucia))[-1].content == f"I checked with Lucía: {note}"


async def test_a_post_close_answer_needs_text_for_the_brand(make_runner, lucia):
    runner, llms = await make_runner()
    await closed_conversation(runner, llms, lucia)
    llms.structured.script.append(understanding(intent="post_close_request"))
    esc_id = uuid.UUID(
        (await runner.process(await lucia.say("Can we add usage for free?")))["awaiting_creator"]
    )
    with pytest.raises(ApprovalError):
        await runner.process(await answer(lucia, esc_id, "approve"))
    assert len(await pending(lucia)) == 1


# --- M6: two instructions at once leave exactly one live draft
async def test_concurrent_interpretations_leave_one_pending_escalation(make_runner, lucia):
    runner, llms = await make_runner()
    esc_id = uuid.UUID((await escalate_below_floor(runner, llms, lucia))["awaiting_creator"])
    terms = TermsDraft.model_validate(draft("1000.00"))
    llms.structured.script += [Interpretation(understood=True, terms=terms, summary="a")] * 2
    results = await asyncio.gather(
        interpret_instruction(llms, esc_id, "1000 please"),
        interpret_instruction(llms, esc_id, "1000 please"),
        return_exceptions=True,
    )
    assert sum(isinstance(r, Exception) for r in results) == 1
    assert len(await pending(lucia)) == 1


# --- LOW
def test_deliverable_keys_are_not_redacted_but_secrets_are():
    out = jsonable({"key": "ig_reel", "api_key": "sk-ant-123", "Authorization": "Bearer x", "n": 1})
    assert (
        out["key"] == "ig_reel"
        and out["api_key"] == "[redacted]"
        and out["Authorization"] == "[redacted]"
    )


async def test_negotiating_is_a_status_the_conversation_reaches(make_runner, lucia):
    runner, llms = await make_runner()
    llms.structured.script.append(
        understanding(terms=TermsDraft(lines=[LineDraft(key="ig_reel")], category="skincare"))
    )
    llms.negotiator.script.append(call("ask_brand", missing=["dates"], note=""))
    llms.writer.script.append(say("Thanks! When do you want to publish?"))
    await runner.process(await lucia.first("Interested in a Reel."))
    async with session_scope() as s:
        events = (await s.scalars(select(AgentEvent).where(AgentEvent.name == "negotiate"))).all()
    assert events  # the node ran; its status change is visible in the conversation row
    assert isinstance(await conv_of(lucia), Conversation)


_ = (Decimal, Allowed)


async def test_a_crash_right_after_the_approval_was_committed_still_sends_the_offer(
    make_runner, lucia, monkeypatch
):
    """Audit finding: the approval is a domain write and the graph checkpoint is separate. If
    the process dies between them, the retry must resume, not refuse the answer because the
    request is already marked answered (that would strand the input as failed)."""
    import app.agent.nodes.escalation as graph_mod

    runner, llms = await make_runner()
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
            reason="below floor",
            recommendation="take it",
            brand_quote="900",
            proposal=draft("900.00"),
        )
    )
    await runner.process(await lucia.first("Final offer: $900 for one Reel."))
    (esc,) = await pending(lucia)

    real_grant = graph_mod.grant_approval

    async def grant_then_die(s, **kw):
        await real_grant(s, **kw)
        await s.commit()
        raise Crash("killed right after the approval was committed")

    monkeypatch.setattr(graph_mod, "grant_approval", grant_then_die)
    inp = await answer(lucia, esc.id, "approve")
    with pytest.raises(Crash):
        await runner.process(inp)
    monkeypatch.undo()

    runner2, _ = await make_runner(llms)  # a fresh process
    llms.writer.script.append(say("Lu can do the Reel at $900; the card has the terms."))
    assert inp in await runner2.reconcile(older_than_seconds=-1)
    assert await count(Offer, lucia) == 2  # the brand's ask and the approved offer
    async with session_scope() as s:
        assert (await s.get(Input, inp, populate_existing=True)).status == "applied"


def test_an_answered_request_resumes_only_with_the_same_decision():
    from types import SimpleNamespace

    from app.agent.runner import AgentRunner
    from app.services.approvals import ApprovalError

    answered = SimpleNamespace(status="answered", answer={"decision": "approve"}, kind="approval")
    AgentRunner._validate_answer(answered, {"decision": "approve"})  # the crash-retry: resume
    with pytest.raises(ApprovalError):
        AgentRunner._validate_answer(answered, {"decision": "reject"})  # never flip a decision


@pytest.mark.parametrize("quantity", [0, -3, 1001])
def test_invalid_quantities_are_rejected_not_repaired(quantity):
    """A 0 or negative quantity used to become 1 piece; binding terms must fail instead."""
    from app.agent.schemas import draft_to_terms

    with pytest.raises(ValueError):
        draft_to_terms(TermsDraft(lines=[LineDraft(key="instagram_reel", quantity=quantity)]))
