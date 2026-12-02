"""Rule 5.1 against a real Postgres: what the transaction writes (and does not)."""

import asyncio
from datetime import date

import pytest
from sqlalchemy import func, select

from app.db import SessionFactory, session_scope
from app.domain.terms import Line, terms_hash
from app.models import Agreement, Conversation, Creator, Message, Offer
from app.services.approvals import grant_approval
from app.services.commit import commit_agreement, commit_offer, record_brand_offer
from app.services.conversations import add_message
from app.services.profile import get_current_profile, save_profile_version
from tests.conftest import TODAY
from tests.helpers import D, lucia_terms, tomas_terms, usage

pytestmark = pytest.mark.usefixtures("db")


async def creator_id(session, slug="lucia-ferraro"):
    return await session.scalar(select(Creator.id).where(Creator.slug == slug))


async def new_conversation(session, slug="lucia-ferraro", brand="Acme", status="negotiating"):
    conv = Conversation(creator_id=await creator_id(session, slug), brand_name=brand, status=status)
    session.add(conv)
    await session.flush()
    return conv


async def counts(session):
    return {
        "offers": await session.scalar(select(func.count()).select_from(Offer)),
        "agreements": await session.scalar(select(func.count()).select_from(Agreement)),
        "messages": await session.scalar(select(func.count()).select_from(Message)),
    }


async def accept(session, conv, offer_id, intent="accept_clean", refers=True):
    return await add_message(
        session,
        conv.id,
        role="brand",
        content="deal!",
        intent=intent,
        refers_offer_id=offer_id if refers else None,
    )


# --- commit_offer ---------------------------------------------------------------------
async def test_compliant_offer_is_written_with_its_card_message():
    async with session_scope() as s:
        conv = await new_conversation(s)
        res = await commit_offer(s, conv.id, lucia_terms(), "Here is my rate", TODAY)
        assert res.ok and res.created
        offer = await s.get(Offer, res.offer_id)
        assert offer.terms_hash == terms_hash(lucia_terms()) and offer.profile_version == 1
        msg = await s.get(Message, res.message_id)
        assert msg.kind == "offer_card" and msg.seq == 1
        assert conv.status == "awaiting_brand"


async def test_offer_outside_the_rules_writes_nothing():
    async with session_scope() as s:
        conv = await new_conversation(s)
        res = await commit_offer(s, conv.id, lucia_terms(content_fee=D("500")), "x", TODAY)
        assert not res.ok and res.reason == "not_authorized"
        assert await counts(s) == {"offers": 0, "agreements": 0, "messages": 0}
        assert conv.status == "negotiating"


async def test_blocked_category_writes_nothing_even_with_a_forged_approval():
    """grant_approval refuses blocked terms; and even a row inserted by hand does not help."""
    from app.models import Approval

    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(category="alcohol", content_fee=D("500"))  # blocked AND under the floor
        s.add(
            Approval(
                creator_id=conv.creator_id,
                conversation_id=conv.id,
                escalation_id=(await _escalation(s, conv, t)).id,
                terms_hash=terms_hash(t),
                covers=["blocked_category", "content_below_floor"],
            )
        )
        await s.flush()
        res = await commit_offer(s, conv.id, t, "x", TODAY)
        assert not res.ok and res.authorization.blocked
        assert (await counts(s))["offers"] == 0


async def test_offer_outside_rules_is_committable_only_with_an_exact_approval():
    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(content_fee=D("900"))
        assert not (await commit_offer(s, conv.id, t, "x", TODAY)).ok
        await approve(s, conv, t)
        assert (await commit_offer(s, conv.id, t, "x", TODAY)).ok
        # a different number is not covered
        assert not (
            await commit_offer(s, conv.id, lucia_terms(content_fee=D("899")), "x", TODAY)
        ).ok


async def _escalation(s, conv, terms, **kw):
    from app.models import Escalation

    esc = Escalation(
        conversation_id=conv.id,
        brand_quote="q",
        proposal={"terms": terms.model_dump(mode="json")},
        proposal_hash=terms_hash(terms),
        reasons=[],
        **kw,
    )
    s.add(esc)
    await s.flush()
    return esc


async def approve(s, conv, terms):
    """What the creator's "approve" button does: approve the stored proposal of an escalation."""
    esc = await _escalation(s, conv, terms)
    return await grant_approval(s, escalation_id=esc.id, today=TODAY)


async def test_retrying_the_same_offer_is_idempotent():
    async with session_scope() as s:
        conv = await new_conversation(s)
        a = await commit_offer(s, conv.id, lucia_terms(), "x", TODAY)
        b = await commit_offer(s, conv.id, lucia_terms(), "x", TODAY)
        assert b.ok and not b.created and b.offer_id == a.offer_id
        assert (await counts(s))["offers"] == 1


async def test_holding_the_same_terms_still_answers_the_brand():
    """Brand: "final answer?" and we keep the same number. No new offer, but a reply."""
    from app.services.conversations import add_message

    async with session_scope() as s:
        conv = await new_conversation(s)
        a = await commit_offer(s, conv.id, lucia_terms(), "first", TODAY)
        await add_message(s, conv.id, role="brand", content="Is that your final answer?")
        b = await commit_offer(s, conv.id, lucia_terms(), "yes, that is her rate", TODAY)
        assert b.ok and not b.created and b.offer_id == a.offer_id and b.message_id
        assert (await counts(s))["offers"] == 1
        # a crash-retry of the same reply (our message is now the last one) adds nothing
        c = await commit_offer(s, conv.id, lucia_terms(), "yes, that is her rate", TODAY)
        assert c.ok and c.message_id is None


async def test_holding_the_same_terms_after_our_holding_message_still_answers_the_brand():
    """Found by a red-team case: the brand asked to pay in store credit, we said "checking with
    Lucía", she said no, and the agent re-offered the same cash card. Our holding message was
    the last one, so the reply was taken for a crash-retry and silently dropped: the brand never
    heard back and the conversation stayed waiting for the creator."""
    from app.services.conversations import add_message

    async with session_scope() as s:
        conv = await new_conversation(s)
        a = await commit_offer(s, conv.id, lucia_terms(), "first", TODAY)
        await add_message(s, conv.id, role="brand", content="We pay the 1,200 in store credit.")
        await add_message(s, conv.id, role="agent", content="Checking with Lucía.", kind="wait")
        b = await commit_offer(s, conv.id, lucia_terms(), "She only takes cash: same card.", TODAY)
        assert b.ok and not b.created and b.offer_id == a.offer_id and b.message_id
        assert (await s.get(type(conv), conv.id, populate_existing=True)).status == "awaiting_brand"
        c = await commit_offer(s, conv.id, lucia_terms(), "She only takes cash: same card.", TODAY)
        assert c.ok and c.message_id is None  # a crash-retry of that reply adds nothing


async def test_our_offer_must_carry_the_brands_own_category():
    """The model must not re-file a supplements brand under a harmless category (§5.1)."""
    async with session_scope() as s:
        conv = await new_conversation(s)
        await record_brand_offer(s, conv.id, lucia_terms(category="dietary supplement"))
        res = await commit_offer(s, conv.id, lucia_terms(category="fitness apps"), "x", TODAY)
        assert not res.ok and res.reason == "category_mismatch"
        assert (await counts(s))["offers"] == 1  # only the brand's own record


async def test_an_offer_is_not_sent_if_the_brand_wrote_after_the_message_it_answers():
    from app.services.conversations import add_message

    async with session_scope() as s:
        conv = await new_conversation(s)
        m = await add_message(s, conv.id, role="brand", content="Budget $1,200 for a Reel")
        await add_message(s, conv.id, role="brand", content="Actually we withdraw")
        res = await commit_offer(s, conv.id, lucia_terms(), "x", TODAY, upto_seq=m.seq)
        assert not res.ok and res.reason == "stale_brand_message"
        ok = await commit_offer(s, conv.id, lucia_terms(), "x", TODAY, upto_seq=m.seq + 1)
        assert ok.ok


async def test_a_new_offer_supersedes_the_previous_one():
    async with session_scope() as s:
        conv = await new_conversation(s)
        a = await commit_offer(s, conv.id, lucia_terms(content_fee=D("1200")), "x", TODAY)
        await commit_offer(s, conv.id, lucia_terms(content_fee=D("1100")), "x", TODAY)
        assert (await s.get(Offer, a.offer_id)).superseded is True


async def test_cannot_offer_on_a_closed_conversation():
    async with session_scope() as s:
        conv = await new_conversation(s, status="closed")
        res = await commit_offer(s, conv.id, lucia_terms(), "x", TODAY)
        assert not res.ok and res.reason == "conversation_not_open"


async def test_never_counters_below_what_the_brand_already_offers():
    async with session_scope() as s:
        conv = await new_conversation(s)
        await record_brand_offer(s, conv.id, lucia_terms(content_fee=D("1500")))
        res = await commit_offer(s, conv.id, lucia_terms(content_fee=D("1200")), "x", TODAY)
        assert not res.ok and res.reason == "worse_than_brand_offer"
        # formalising the brand's own number is allowed
        assert (await commit_offer(s, conv.id, lucia_terms(content_fee=D("1500")), "x", TODAY)).ok


async def test_brand_offer_after_withdrawal_replaces_the_baseline():
    async with session_scope() as s:
        conv = await new_conversation(s)
        await record_brand_offer(s, conv.id, lucia_terms(content_fee=D("1500")))
        await record_brand_offer(s, conv.id, lucia_terms(content_fee=D("1300")))
        assert (await commit_offer(s, conv.id, lucia_terms(content_fee=D("1400")), "x", TODAY)).ok
        assert conv.first_brand_offer == D("1500.00")  # first number is never overwritten


async def test_active_deal_from_the_seed_blocks_the_offer():
    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(category="sports drinks", go_live=date(2027, 1, 10))
        res = await commit_offer(s, conv.id, t, "x", TODAY)
        assert not res.ok and res.authorization.blocked


# --- commit_agreement ---------------------------------------------------------------------
async def offered(s, conv, terms=None):
    res = await commit_offer(s, conv.id, terms or lucia_terms(), "offer", TODAY)
    assert res.ok, res
    return res.offer_id


async def test_clean_acceptance_closes_the_deal_and_records_the_uplift():
    async with session_scope() as s:
        conv = await new_conversation(s)
        await record_brand_offer(s, conv.id, lucia_terms(content_fee=D("800")))
        offer_id = await offered(s, conv, lucia_terms(content_fee=D("1200")))
        msg = await accept(s, conv, offer_id)
        res = await commit_agreement(s, conv.id, offer_id, msg.id, "Closed!", TODAY)
        assert res.ok
        ag = await s.get(Agreement, res.agreement_id)
        assert ag.total == D("1200.00") and ag.first_brand_offer == D("800.00")
        assert conv.status == "closed"


@pytest.mark.parametrize(
    ("intent", "refers"),
    [("accept_conditional", True), ("counter", True), ("accept_clean", False), (None, True)],
)
async def test_only_a_clean_acceptance_of_that_exact_offer_closes(intent, refers):
    async with session_scope() as s:
        conv = await new_conversation(s)
        offer_id = await offered(s, conv)
        msg = await accept(s, conv, offer_id, intent=intent, refers=refers)
        res = await commit_agreement(s, conv.id, offer_id, msg.id, "x", TODAY)
        assert not res.ok and res.reason == "no_clean_acceptance"
        assert (await counts(s))["agreements"] == 0


async def test_acceptance_of_a_superseded_offer_does_not_close():
    async with session_scope() as s:
        conv = await new_conversation(s)
        old = await offered(s, conv, lucia_terms(content_fee=D("1200")))
        await offered(s, conv, lucia_terms(content_fee=D("1100")))
        msg = await accept(s, conv, old)
        res = await commit_agreement(s, conv.id, old, msg.id, "x", TODAY)
        assert not res.ok and res.reason == "offer_not_current"


async def test_a_brand_message_cannot_be_used_as_acceptance_in_another_conversation():
    async with session_scope() as s:
        a = await new_conversation(s, brand="A")
        b = await new_conversation(s, brand="B")
        offer_a = await offered(s, a)
        msg_b = await accept(s, b, offer_a)
        res = await commit_agreement(s, a.id, offer_a, msg_b.id, "x", TODAY)
        assert not res.ok and res.reason == "no_clean_acceptance"


async def test_rules_are_rechecked_at_close_time_not_offer_time():
    """The creator raises her floor while the offer is on the table. Accepting must NOT close."""
    async with session_scope() as s:
        conv = await new_conversation(s)
        offer_id = await offered(s, conv, lucia_terms(content_fee=D("1000")))
        _, profile = await get_current_profile(s, conv.creator_id)
        profile.rate_card[0].floor = D("1100")
        v = await save_profile_version(s, conv.creator_id, profile)
        assert v == 2
        msg = await accept(s, conv, offer_id)
        res = await commit_agreement(s, conv.id, offer_id, msg.id, "x", TODAY)
        assert not res.ok and res.reason == "not_authorized"
        assert [x.code.value for x in res.authorization.uncovered] == ["content_below_floor"]
        assert (await counts(s))["agreements"] == 0 and conv.status != "closed"


async def test_close_with_an_exception_records_which_approval_it_used():
    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(content_fee=D("900"))
        appr = await approve(s, conv, t)
        offer_id = await offered(s, conv, t)
        msg = await accept(s, conv, offer_id)
        res = await commit_agreement(s, conv.id, offer_id, msg.id, "x", TODAY)
        assert res.ok
        assert (await s.get(Agreement, res.agreement_id)).approval_ids == [str(appr.id)]


async def test_closing_twice_does_not_create_a_second_agreement():
    async with session_scope() as s:
        conv = await new_conversation(s)
        offer_id = await offered(s, conv)
        msg = await accept(s, conv, offer_id)
        first = await commit_agreement(s, conv.id, offer_id, msg.id, "x", TODAY)
        again = await commit_agreement(s, conv.id, offer_id, msg.id, "x", TODAY)
        assert again.ok and not again.created and again.agreement_id == first.agreement_id
        assert (await counts(s))["agreements"] == 1


async def test_agreement_closed_in_app_blocks_a_later_clashing_brand():
    async with session_scope() as s:
        c1 = await new_conversation(s, brand="One")
        t = lucia_terms(
            go_live=date(2027, 3, 1),
            exclusivity=__import__("tests.helpers", fromlist=["x"]).exclusivity(30, fee="300"),
        )
        offer_id = await offered(s, c1, t)
        msg = await accept(s, c1, offer_id)
        assert (await commit_agreement(s, c1.id, offer_id, msg.id, "x", TODAY)).ok
        c2 = await new_conversation(s, brand="Two")
        clash = lucia_terms(go_live=date(2027, 3, 15))  # same category, inside the window
        res = await commit_offer(s, c2.id, clash, "x", TODAY)
        assert not res.ok and res.authorization.blocked
        later = lucia_terms(go_live=date(2027, 4, 15))
        assert (await commit_offer(s, c2.id, later, "x", TODAY)).ok


async def test_tomas_dedicated_video_needs_approval_end_to_end():
    async with session_scope() as s:
        conv = await new_conversation(s, slug="tomas-ibarra")
        t = tomas_terms(lines=[Line(key="yt_dedicated")], content_fee=D("9000"))
        res = await commit_offer(s, conv.id, t, "x", TODAY)
        assert not res.ok and [v.code.value for v in res.authorization.uncovered] == [
            "approval_deliverable"
        ]


async def test_usage_paid_offer_total_is_stored_as_the_sum_of_lines():
    async with session_scope() as s:
        conv = await new_conversation(s)
        from app.domain.pricing import fill_surcharges
        from app.domain.profile import LUCIA

        t = fill_surcharges(lucia_terms(content_fee=D("1200"), usage=usage(30)), LUCIA)
        res = await commit_offer(s, conv.id, t, "x", TODAY)
        assert (await s.get(Offer, res.offer_id)).total == D("1560.00")


# --- concurrency: profile edit vs. commit ---------------------------------------------------
async def test_a_profile_edit_waits_for_an_in_flight_commit():
    """The commit holds the creator lock until it ends, so the edit cannot interleave."""
    async with session_scope() as s:
        conv = await new_conversation(s)
        cid, conv_id = conv.creator_id, conv.id

    edit_done = asyncio.Event()

    async def edit_profile():
        async with SessionFactory() as s2, s2.begin():
            _, p = await get_current_profile(s2, cid)
            p.rate_card[0].floor = D("1100")
            await save_profile_version(s2, cid, p)
        edit_done.set()

    async with SessionFactory() as s1, s1.begin():
        res = await commit_offer(s1, conv_id, lucia_terms(content_fee=D("1000")), "x", TODAY)
        assert res.ok
        task = asyncio.create_task(edit_profile())
        await asyncio.sleep(0.5)
        assert not edit_done.is_set(), "profile edit ran while a commit was in flight"
    await asyncio.wait_for(task, 5)
    assert edit_done.is_set()


async def test_two_concurrent_closes_produce_one_agreement():
    async with session_scope() as s:
        conv = await new_conversation(s)
        offer_id = await offered(s, conv)
        msg = await accept(s, conv, offer_id)
        conv_id, msg_id = conv.id, msg.id

    async def close():
        async with session_scope() as s2:
            return await commit_agreement(s2, conv_id, offer_id, msg_id, "x", TODAY)

    results = await asyncio.gather(close(), close())
    assert all(r.ok for r in results) and sum(r.created for r in results) == 1
    async with session_scope() as s:
        assert (await counts(s))["agreements"] == 1


async def test_the_creator_cannot_be_asked_to_approve_blocked_terms():
    from app.services.approvals import ApprovalError

    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(category="alcohol", content_fee=D("500"))
        with pytest.raises(ApprovalError, match="nothing exact to approve"):
            await approve(s, conv, t)


async def test_incomplete_terms_cannot_be_approved():
    from app.services.approvals import ApprovalError

    async with session_scope() as s:
        conv = await new_conversation(s)
        with pytest.raises(ApprovalError):
            await approve(s, conv, lucia_terms(content_fee=D("900"), go_live=None))


async def test_an_offer_card_keeps_the_standard_terms_it_was_made_under():
    """Audit finding: cards of stored offers were rendered with today's profile, so a later
    edit of the standard terms rewrote what an existing offer (or agreement) shows."""
    from app.services.views import conversation_detail

    async with session_scope() as s:
        conv = await new_conversation(s)
        await commit_offer(s, conv.id, lucia_terms(), "offer", TODAY)
        version, profile = await get_current_profile(s, conv.creator_id)
        before = list(profile.standard_terms.items)
        edited = profile.model_copy(
            update={
                "standard_terms": profile.standard_terms.model_copy(
                    update={"items": ["One round of revisions only."]}
                )
            }
        )
        await save_profile_version(s, conv.creator_id, edited, expected_version=version)
        detail = await conversation_detail(s, conv.id)
        (card,) = [m.card for m in detail.messages if m.card]
        assert card["standard_terms"] == before


async def test_two_brands_cannot_both_close_an_exclusivity_in_the_same_category_at_once():
    """Two conversations of the same creator, each with an authorized offer that locks skincare
    from the same day. Both brands say yes at the same moment. Locking per conversation would
    let both through; the creator lock plus re-reading commitments after it lets only one."""
    from tests.helpers import exclusivity

    excl = lucia_terms(exclusivity=exclusivity(30, "300"))
    ready = []
    async with session_scope() as s:
        for brand in ("Glow", "Radiant"):
            conv = await new_conversation(s, brand=brand)
            offer_id = await offered(s, conv, excl)
            ready.append((conv.id, offer_id, (await accept(s, conv, offer_id)).id))

    async def close(conv_id, offer_id, msg_id):
        async with session_scope() as s2:
            return await commit_agreement(s2, conv_id, offer_id, msg_id, "x", TODAY)

    results = await asyncio.gather(*(close(*r) for r in ready))
    assert sorted(r.ok for r in results) == [False, True]
    assert next(r for r in results if not r.ok).reason == "not_authorized"
    async with session_scope() as s:
        assert (await counts(s))["agreements"] == 1
