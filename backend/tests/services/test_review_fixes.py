"""Regression tests for the adversarial review of block 2 (service level, real Postgres)."""

import asyncio

import pytest
from sqlalchemy import select

from app.db import SessionFactory, session_scope
from app.domain.terms import terms_hash
from app.models import Approval, Escalation, Offer
from app.services.approvals import ApprovalError, grant_approval, load_approvals, reject_escalation
from app.services.commit import commit_agreement, commit_offer, record_brand_offer
from app.services.conversations import add_message
from app.services.profile import (
    StaleProfileError,
    get_current_profile,
    save_profile_version,
)
from tests.conftest import TODAY
from tests.helpers import D, lucia_terms
from tests.services.test_commit import _escalation, accept, approve, new_conversation, offered

pytestmark = pytest.mark.usefixtures("db")


# --- H2: an approval is the escalation's stored proposal, nothing else ------------------------
async def test_grant_approval_reads_terms_from_the_escalation_not_from_the_caller():
    async with session_scope() as s:
        conv = await new_conversation(s)
        shown = lucia_terms(content_fee=D("900"))
        esc = await _escalation(s, conv, shown)
        appr = await grant_approval(s, escalation_id=esc.id, today=TODAY)
        assert appr.terms_hash == terms_hash(shown)  # exactly what the creator was shown
        wilder = lucia_terms(content_fee=D("1"), net_days=120)
        assert not (await commit_offer(s, conv.id, wilder, "x", TODAY)).ok


async def test_grant_approval_refuses_a_tampered_proposal():
    async with session_scope() as s:
        conv = await new_conversation(s)
        esc = await _escalation(s, conv, lucia_terms(content_fee=D("900")))
        esc.proposal = {"terms": lucia_terms(content_fee=D("1")).model_dump(mode="json")}
        await s.flush()
        with pytest.raises(ApprovalError, match="hash"):
            await grant_approval(s, escalation_id=esc.id, today=TODAY)


async def test_grant_approval_is_single_use_and_only_for_pending_approval_requests():
    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(content_fee=D("900"))
        esc = await _escalation(s, conv, t)
        await grant_approval(s, escalation_id=esc.id, today=TODAY)
        with pytest.raises(ApprovalError):
            await grant_approval(s, escalation_id=esc.id, today=TODAY)  # already answered
        post = await _escalation(s, conv, t, kind="post_close")
        with pytest.raises(ApprovalError):
            await grant_approval(s, escalation_id=post.id, today=TODAY)
        with pytest.raises(ApprovalError):
            await grant_approval(s, escalation_id=post.id.__class__(int=1), today=TODAY)


async def test_rejecting_an_escalation_voids_its_approvals():
    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(content_fee=D("900"))
        esc = await _escalation(s, conv, t)
        await grant_approval(s, escalation_id=esc.id, today=TODAY)
        # grant answered it already, so create a second pending one and approve via DB directly
        esc2 = await _escalation(s, conv, t)
        s.add(
            Approval(
                creator_id=conv.creator_id,
                conversation_id=conv.id,
                escalation_id=esc2.id,
                terms_hash=terms_hash(t),
                covers=["content_below_floor"],
            )
        )
        await s.flush()
        await reject_escalation(s, escalation_id=esc2.id)
        views = {v.id: v for v in await load_approvals(s, conv.id)}
        assert sum(v.revoked for v in views.values()) == 1
        assert (await s.get(Escalation, esc2.id)).answer == {"decision": "reject"}


# --- H3: reads after the lock must be fresh even if the session already holds the rows ---------
async def test_a_superseded_offer_cannot_close_even_if_the_session_cached_it():
    async with session_scope() as s:
        conv = await new_conversation(s)
        o1 = await offered(s, conv, lucia_terms(content_fee=D("1200")))
        msg = await accept(s, conv, o1)
        conv_id, msg_id = conv.id, msg.id

    async with SessionFactory() as s1, s1.begin():
        cached = await s1.get(Offer, o1)  # this session now holds O1 in its identity map
        assert cached.superseded is False
        async with session_scope() as s2:  # someone else supersedes it
            r = await commit_offer(s2, conv_id, lucia_terms(content_fee=D("1100")), "x", TODAY)
            assert r.ok
        res = await commit_agreement(s1, conv_id, o1, msg_id, "x", TODAY)
        assert not res.ok and res.reason == "offer_not_current"


async def test_a_revoked_approval_is_not_honoured_even_if_the_session_cached_it():
    async with session_scope() as s:
        conv = await new_conversation(s)
        t = lucia_terms(content_fee=D("900"))
        appr = await approve(s, conv, t)
        conv_id, appr_id = conv.id, appr.id

    async with SessionFactory() as s1, s1.begin():
        held = (await s1.scalars(select(Approval))).all()  # strong refs: stays in the identity map
        assert held[0].revoked_at is None
        async with session_scope() as s2:
            row = await s2.get(Approval, appr_id)
            from datetime import UTC, datetime

            row.revoked_at = datetime.now(UTC)
        res = await commit_offer(s1, conv_id, t, "x", TODAY)
        assert not res.ok and res.reason == "not_authorized"
        assert held  # keep the cached rows alive until after the commit attempt


# --- H4: a retracted acceptance does not close ---------------------------------------------------
async def test_acceptance_followed_by_a_brand_counter_does_not_close():
    async with session_scope() as s:
        conv = await new_conversation(s)
        o1 = await offered(s, conv)
        msg = await accept(s, conv, o1)
        await add_message(
            s, conv.id, role="brand", content="wait, we also need 90 days of ads", intent="counter"
        )
        res = await commit_agreement(s, conv.id, o1, msg.id, "x", TODAY)
        assert not res.ok and res.reason == "acceptance_not_current"


async def test_acceptance_is_still_valid_if_only_the_agent_spoke_after_it():
    async with session_scope() as s:
        conv = await new_conversation(s)
        o1 = await offered(s, conv)
        msg = await accept(s, conv, o1)
        await add_message(s, conv.id, role="agent", content="great, let me confirm")
        assert (await commit_agreement(s, conv.id, o1, msg.id, "x", TODAY)).ok


# --- M4: lock order -------------------------------------------------------------------------------
async def test_message_handling_and_offer_commits_do_not_deadlock():
    async with session_scope() as s:
        conv = await new_conversation(s)
        conv_id = conv.id

    async def brand_side(i: int):
        async with session_scope() as s:
            await add_message(s, conv_id, role="brand", content=f"m{i}", intent="counter")
            await record_brand_offer(s, conv_id, lucia_terms(content_fee=D(1000 + i)))

    async def agent_side(i: int):
        async with session_scope() as s:
            await commit_offer(s, conv_id, lucia_terms(content_fee=D(1300 + i)), "x", TODAY)

    for round_ in range(8):
        results = await asyncio.gather(
            brand_side(round_),
            agent_side(round_),
            brand_side(round_ + 100),
            agent_side(round_ + 100),
            return_exceptions=True,
        )
        errors = [r for r in results if isinstance(r, Exception)]
        assert not errors, errors


# --- L3: concurrent profile edits ---
async def test_profile_save_refuses_to_overwrite_a_newer_version():
    async with session_scope() as s:
        conv = await new_conversation(s)
        cid = conv.creator_id
        v, profile = await get_current_profile(s, cid)
        assert await save_profile_version(s, cid, profile, expected_version=v) == v + 1
        with pytest.raises(StaleProfileError):
            await save_profile_version(s, cid, profile, expected_version=v)  # editor still on v
        assert (await s.scalars(select(Offer))).all() == []


async def test_an_approval_is_refused_when_the_profile_changed_what_the_creator_read():
    """She saw "below your floor" with the old floor. The floor was raised since: same code,
    different number. The approval must not cover a request she did not read."""
    async with session_scope() as s:
        conv = await new_conversation(s)
        esc = await _escalation(s, conv, lucia_terms(content_fee=D("900")))
        version, profile = await get_current_profile(s, conv.creator_id)
        esc.proposal = {**esc.proposal, "profile_version": version}
        rate_card = [
            i.model_copy(update={"floor": i.list_price}) if i.key == "ig_reel" else i
            for i in profile.rate_card
        ]
        await save_profile_version(
            s, conv.creator_id, profile.model_copy(update={"rate_card": rate_card}), version
        )
        with pytest.raises(ApprovalError, match="edited after"):
            await grant_approval(s, escalation_id=esc.id, today=TODAY)
