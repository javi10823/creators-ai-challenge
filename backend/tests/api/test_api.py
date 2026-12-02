"""The HTTP surface: login, profile editing, the whole negotiation through the API with
server-sent events, the creator's decisions, errors, limits."""

import uuid

import httpx
import pytest
from sqlalchemy import select

from app.agent.schemas import LineDraft, SurchargeDraft, TermsDraft
from app.agent.scripted import call, say, understanding
from app.api import auth
from app.config import get_settings
from app.db import session_scope
from app.main import create_app
from app.models import Creator
from tests.agent.test_graph import NONE, REEL_STORIES, draft, script_first_offer
from tests.api.conftest import parse_sse

pytestmark = pytest.mark.usefixtures("db")
FIRST = "Hi! We're Glow Skincare. Our budget is $800 for a Reel plus a story set."


async def creator_id(api, slug="lucia-ferraro") -> str:
    return next(c["id"] for c in (await api.get("/api/creators")).json() if c["slug"] == slug)


async def stream(api, submitted) -> list[tuple[str, dict]]:
    r = await api.get(
        f"/api/inputs/{submitted['input_id']}/stream", params={"after_seq": submitted["after_seq"]}
    )
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    return parse_sse(r.text)


async def start(api, text=FIRST, brand="Glow Skincare", slug="lucia-ferraro"):
    r = await api.post(
        "/api/conversations",
        json={"creator_id": await creator_id(api, slug), "brand_name": brand, "text": text},
    )
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- auth + errors
async def test_everything_but_health_and_login_needs_the_session():
    auth._attempts.clear()
    app = create_app(with_lifespan=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/health")).json() == {"status": "ok"}
        for path in ("/api/creators", "/api/metrics", f"/api/conversations/{uuid.uuid4()}"):
            r = await c.get(path)
            assert (
                r.status_code == 401
                and r.json()["code"] == "not_authenticated"
                and "message" in r.json()
            )


async def test_login_sets_a_signed_httponly_cookie_and_logout_clears_it():
    auth._attempts.clear()
    app = create_app(with_lifespan=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        bad = await c.post("/api/auth/login", json={"username": "demo", "password": "nope"})
        assert bad.status_code == 401 and bad.json()["code"] == "invalid_credentials"
        ok = await c.post("/api/auth/login", json={"username": "demo", "password": "change-me"})
        assert ok.status_code == 200 and "httponly" in ok.headers["set-cookie"].lower()
        assert (await c.get("/api/auth/me")).json() == {"username": "demo", "role": "admin"}
        await c.post("/api/auth/logout")
        assert (await c.get("/api/auth/me")).status_code == 401


async def test_a_tampered_cookie_is_refused():
    auth._attempts.clear()
    app = create_app(with_lifespan=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://t",
        cookies={"session": "forged.value.here"},
    ) as c:
        assert (await c.get("/api/creators")).status_code == 401


async def test_login_attempts_are_throttled():
    auth._attempts.clear()
    app = create_app(with_lifespan=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("198.51.100.1", 1)), base_url="http://t"
    ) as c:
        codes = [
            (await c.post("/api/auth/login", json={"username": "x", "password": "y"})).status_code
            for _ in range(7)
        ]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]


async def test_errors_share_one_shape(api):
    nf = await api.get("/api/nope")
    assert nf.status_code == 404 and set(nf.json()) == {"code", "message", "details"}
    bad = await api.post("/api/conversations", json={"creator_id": "not-a-uuid"})
    assert (
        bad.status_code == 422
        and bad.json()["code"] == "validation_error"
        and bad.json()["details"]
    )
    missing = await api.get(f"/api/conversations/{uuid.uuid4()}")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"


async def test_without_an_api_key_the_agent_endpoints_say_so_and_the_rest_works():
    auth._attempts.clear()
    app = create_app(with_lifespan=False)  # no runner, as when ANTHROPIC_API_KEY is empty
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await c.post("/api/auth/login", json={"username": "demo", "password": "change-me"})
        assert (await c.get("/api/creators")).status_code == 200
        r = await c.post(
            "/api/conversations",
            json={"creator_id": str(uuid.uuid4()), "brand_name": "B", "text": "hi"},
        )
        assert r.status_code == 503 and r.json()["code"] == "llm_not_configured"


# --------------------------------------------------------------------------- profile
async def test_profile_round_trip_money_is_text_and_edits_are_versioned(api):
    cid = await creator_id(api)
    got = (await api.get(f"/api/creators/{cid}/profile")).json()
    assert got["version"] == 1 and got["data"]["rate_card"][0]["list_price"] == "1200.00"
    data = got["data"]
    data["rate_card"][0]["floor"] = "1000.00"
    ok = await api.put(f"/api/creators/{cid}/profile", json={"expected_version": 1, "data": data})
    assert ok.status_code == 200 and ok.json()["version"] == 2
    stale = await api.put(
        f"/api/creators/{cid}/profile", json={"expected_version": 1, "data": data}
    )
    assert stale.status_code == 409 and stale.json()["code"] == "stale_profile"


async def test_a_floor_above_the_list_price_is_refused(api):
    cid = await creator_id(api)
    data = (await api.get(f"/api/creators/{cid}/profile")).json()["data"]
    data["rate_card"][0]["floor"] = "5000.00"
    r = await api.put(f"/api/creators/{cid}/profile", json={"expected_version": 1, "data": data})
    assert r.status_code == 422 and "floor" in str(r.json()["details"])


async def test_floats_are_not_accepted_for_money(api):
    cid = await creator_id(api)
    data = (await api.get(f"/api/creators/{cid}/profile")).json()["data"]
    data["rate_card"][0]["floor"] = 950.5
    assert (
        await api.put(f"/api/creators/{cid}/profile", json={"expected_version": 1, "data": data})
    ).status_code == 422


# --------------------------------------------------------------------------- a negotiation over HTTP
async def test_negotiate_and_close_through_the_api_with_live_events(api):
    script_first_offer(api.llms)
    sub = await start(api)
    events = await stream(api, sub)
    kinds = [e for e, _ in events]
    assert (
        kinds[0] == "status"
        and "message_delta" in kinds
        and kinds.index("message") > kinds.index("message_delta")
    )
    assert kinds[-1] == "done" and any(e == "deal_sheet" for e in kinds)
    offer_msg = next(d for e, d in events if e == "message")
    assert offer_msg["kind"] == "offer_card" and offer_msg["card"]["total"] == "1650.00"
    labels = [d["label"] for e, d in events if e == "status"]
    assert "Reading your message" in labels and "Double-checking the reply" in labels

    conv = (await api.get(f"/api/conversations/{sub['conversation_id']}")).json()
    assert conv["status"] == "awaiting_brand" and conv["messages"][-1]["card"]["total"] == "1650.00"

    api.llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    api.llms.writer.script.append(say("Wonderful, thank you!"))
    r = await api.post(
        f"/api/conversations/{sub['conversation_id']}/messages", json={"text": "Deal, let's do it."}
    )
    assert r.status_code == 202
    assert [e for e, _ in await stream(api, r.json())][-1] == "done"

    cid = await creator_id(api)
    ag = (await api.get(f"/api/creators/{cid}/agreements")).json()
    assert ag["items"][0]["total"] == "1650.00" and ag["items"][0]["first_brand_offer"] == "800.00"
    assert (
        ag["items"][0]["uplift"] == "2.06"
        and ag["aggregate"]["uplift"] == "2.06"
        and ag["aggregate"]["comparable_count"] == 1
    )


async def test_what_the_brand_sees_never_contains_internal_numbers_or_rules(api):
    script_first_offer(api.llms)
    sub = await start(api)
    await stream(api, sub)
    body = (await api.get(f"/api/conversations/{sub['conversation_id']}")).text.lower()
    # the Reel floor as money ("950.00", "$950"), not any "950" inside a random id or timestamp
    for forbidden in ("floor", "950.00", "$950", "blocked_categories", "needs_approval", "hidra"):
        assert forbidden not in body


async def test_reconnecting_replays_what_was_missed_and_nothing_twice(api):
    script_first_offer(api.llms)
    sub = await start(api)
    first = await stream(api, sub)
    again = await stream(api, sub)  # a second client opening the stream afterwards
    assert [d["seq"] for e, d in again if e == "message"] == [
        d["seq"] for e, d in first if e == "message"
    ]
    caught_up = await stream(api, {**sub, "after_seq": 99})
    assert not [e for e, _ in caught_up if e == "message"] and caught_up[-1][0] == "done"


async def test_retrying_the_same_input_id_does_not_duplicate(api):
    script_first_offer(api.llms)
    body = {
        "creator_id": await creator_id(api),
        "brand_name": "Glow Skincare",
        "text": FIRST,
        "input_id": str(uuid.uuid4()),
    }
    a = (await api.post("/api/conversations", json=body)).json()
    b = (await api.post("/api/conversations", json=body)).json()
    assert a["conversation_id"] == b["conversation_id"]
    await stream(api, a)
    conv = (await api.get(f"/api/conversations/{a['conversation_id']}")).json()
    assert [m["role"] for m in conv["messages"]] == ["brand", "agent"]


async def test_reusing_an_input_id_for_a_different_request_is_a_conflict(api):
    script_first_offer(api.llms)
    shared = str(uuid.uuid4())
    body = {
        "creator_id": await creator_id(api),
        "brand_name": "Glow Skincare",
        "text": FIRST,
        "input_id": shared,
    }
    a = (await api.post("/api/conversations", json=body)).json()
    await stream(api, a)
    # same id, different text -> refused, not silently answered with the old input
    other = await api.post("/api/conversations", json={**body, "text": "A different message"})
    assert other.status_code == 409 and other.json()["code"] == "input_id_conflict"
    # same id on another conversation's message endpoint -> refused too
    r = await api.post(
        f"/api/conversations/{uuid.uuid4()}/messages", json={"text": FIRST, "input_id": shared}
    )
    assert r.status_code in (404, 409)


# --------------------------------------------------------------------------- the creator
async def escalate(api):
    api.llms.structured.script.append(
        understanding(
            terms=TermsDraft(
                lines=[LineDraft(key="ig_reel")], content_fee="900", category="skincare", usage=NONE
            )
        )
    )
    api.llms.negotiator.script.append(
        call(
            "escalate_to_creator",
            reason="Their final offer is under her floor.",
            recommendation="Accept 900 with net 30.",
            brand_quote="Final offer: $900.",
            proposal=draft("900.00"),
        )
    )
    sub = await start(api, "Final offer from Glow Skincare: $900 for one Reel.")
    events = await stream(api, sub)
    assert events[-1][0] == "done" and events[-1][1]["result"]["awaiting_creator"]
    return sub


async def test_the_creator_sees_what_the_brand_said_what_is_proposed_and_why(api):
    await escalate(api)
    cid = await creator_id(api)
    (esc,) = (await api.get(f"/api/creators/{cid}/escalations")).json()
    assert esc["brand_name"] == "Glow Skincare" and esc["brand_quote"].startswith("Final offer")
    assert esc["proposal_total"] == "900.00" and esc["proposal_card"]["content_fee"] == "900.00"
    assert any("floor" in r["message"] for r in esc["reasons"]) and esc["recommendation"]
    inbox = (await api.get(f"/api/creators/{cid}/inbox")).json()
    assert inbox["items"][0]["bucket"] == "attention" and inbox["items"][0]["needs_attention"]


async def test_approving_resumes_the_conversation_and_sends_the_offer(api):
    sub = await escalate(api)
    cid = await creator_id(api)
    (esc,) = (await api.get(f"/api/creators/{cid}/escalations")).json()
    api.llms.writer.script.append(say("Lu can do the Reel at $900; the card has the terms."))
    r = await api.post(f"/api/escalations/{esc['id']}/answer", json={"decision": "approve"})
    assert r.status_code == 202
    events = await stream(api, r.json())
    assert (
        next(d for e, d in events if e == "message")["card"]["total"] == "900.00"
        and events[-1][0] == "done"
    )
    assert (await api.get(f"/api/creators/{cid}/escalations")).json() == []
    again = await api.post(f"/api/escalations/{esc['id']}/answer", json={"decision": "reject"})
    assert again.status_code == 409 and again.json()["code"] == "already_answered"
    assert (await api.get(f"/api/conversations/{sub['conversation_id']}")).json()[
        "awaiting_creator"
    ] is False


async def test_retrying_a_creator_answer_with_its_input_id_is_idempotent(api):
    """Audit finding: a retry of an applied answer returned 409 instead of the stored input, and
    a reused id with a different decision was taken for the original request."""
    import uuid

    await escalate(api)
    cid = await creator_id(api)
    (esc,) = (await api.get(f"/api/creators/{cid}/escalations")).json()
    api.llms.writer.script.append(say("Lu can do the Reel at $900; the card has the terms."))
    body = {"decision": "approve", "input_id": str(uuid.uuid4())}
    first = await api.post(f"/api/escalations/{esc['id']}/answer", json=body)
    await stream(api, first.json())
    retry = await api.post(f"/api/escalations/{esc['id']}/answer", json=body)
    assert retry.status_code == 202 and retry.json()["input_id"] == first.json()["input_id"]
    other = await api.post(
        f"/api/escalations/{esc['id']}/answer", json={**body, "decision": "reject"}
    )
    assert other.status_code == 409 and other.json()["code"] == "input_id_conflict"


async def test_free_text_becomes_exact_terms_that_the_creator_confirms(api):
    from app.agent.schemas import Interpretation

    await escalate(api)
    cid = await creator_id(api)
    (esc,) = (await api.get(f"/api/creators/{cid}/escalations")).json()
    api.llms.structured.script.append(
        Interpretation(
            understood=True,
            terms=TermsDraft.model_validate(draft("1000.00", REEL_STORIES)),
            summary="Reel + stories at 1,000",
        )
    )
    r = await api.post(
        f"/api/escalations/{esc['id']}/interpret",
        json={"text": "offer them 1,000 if they add a story"},
    )
    body = r.json()
    assert (
        body["understood"]
        and body["card"]["content_fee"] == "1000.00"
        and body["escalation_id"] != esc["id"]
    )
    pending = (await api.get(f"/api/creators/{cid}/escalations")).json()
    assert [p["id"] for p in pending] == [body["escalation_id"]]
    # the draft keeps the original card's identity, so the UI shows it in place
    assert (
        pending[0]["derived_from"] == esc["id"]
        and pending[0]["instruction"] == "offer them 1,000 if they add a story"
    )
    # re-interpreting the draft still points at the ROOT request
    api.llms.structured.script.append(
        Interpretation(
            understood=True,
            terms=TermsDraft.model_validate(draft("1100.00", REEL_STORIES)),
            summary="at 1,100",
        )
    )
    again = (
        await api.post(
            f"/api/escalations/{pending[0]['id']}/interpret", json={"text": "make it 1,100"}
        )
    ).json()
    latest = (await api.get(f"/api/creators/{cid}/escalations")).json()
    assert [p["id"] for p in latest] == [again["escalation_id"]] and latest[0][
        "derived_from"
    ] == esc["id"]


async def test_a_reply_to_the_brand_after_the_close_must_have_text(api):
    script_first_offer(api.llms)
    sub = await start(api)
    await stream(api, sub)
    api.llms.structured.script.append(
        understanding(intent="accept_clean", refers_to_current_offer=True)
    )
    api.llms.writer.script.append(say("Wonderful, thank you!"))
    r = await api.post(
        f"/api/conversations/{sub['conversation_id']}/messages", json={"text": "Deal."}
    )
    await stream(api, r.json())
    api.llms.structured.script.append(understanding(intent="post_close_request"))
    r = await api.post(
        f"/api/conversations/{sub['conversation_id']}/messages",
        json={"text": "Add usage for free?"},
    )
    await stream(api, r.json())
    cid = await creator_id(api)
    (esc,) = (await api.get(f"/api/creators/{cid}/escalations")).json()
    assert esc["kind"] == "post_close"
    empty = await api.post(f"/api/escalations/{esc['id']}/answer", json={"decision": "reject"})
    assert empty.status_code == 422 and empty.json()["code"] == "note_required"


async def test_filtered_conversations_are_separate_and_attention_comes_first(api):
    cid = await creator_id(api)
    api.llms.structured.script.append(understanding(intent="spam", spam_reason="follower selling"))
    await stream(api, await start(api, "BUY FOLLOWERS!!!", brand="Spammy"))
    script_first_offer(api.llms)
    await stream(api, await start(api))
    await escalate(api)
    inbox = (await api.get(f"/api/creators/{cid}/inbox")).json()
    assert [i["brand_name"] for i in inbox["filtered"]] == ["Spammy"]
    assert inbox["filtered"][0]["filtered_reason"] == "follower selling"
    assert [i["bucket"] for i in inbox["items"]] == ["attention", "active"]


# --------------------------------------------------------------------------- limits + inspector
async def test_the_hourly_message_limit_protects_the_credits(api, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_messages_per_hour", 1)
    script_first_offer(api.llms)
    await start(api)
    r = await api.post(
        "/api/conversations",
        json={"creator_id": await creator_id(api), "brand_name": "B2", "text": "hello"},
    )
    assert r.status_code == 429 and r.json()["code"] == "rate_limited"


async def test_the_inspector_shows_every_step_and_the_metrics_add_up(api):
    script_first_offer(api.llms)
    sub = await start(api)
    await stream(api, sub)
    trace = (await api.get(f"/api/conversations/{sub['conversation_id']}/trace")).json()
    assert {"node", "llm", "tool", "guard", "commit"} <= {e["kind"] for e in trace}
    assert any(e["name"] == "propose_terms" and e["output"]["staged"] for e in trace)
    m = (await api.get("/api/metrics")).json()
    assert m["llm_calls"] >= 3 and m["conversations_by_status"]["awaiting_brand"] == 1


async def test_creators_endpoint_lists_both(api):
    async with session_scope() as s:
        assert len((await s.scalars(select(Creator))).all()) == 2
    assert {c["slug"] for c in (await api.get("/api/creators")).json()} == {
        "lucia-ferraro",
        "tomas-ibarra",
    }


_ = (SurchargeDraft,)


def test_database_urls_from_hosting_providers_are_normalised():
    from app.config import Settings

    for given in (
        "postgres://u:p@h:5432/db",
        "postgresql://u:p@h:5432/db",
        "postgresql+psycopg://u:p@h:5432/db",
    ):
        s = Settings(database_url=given)
        assert s.database_url == "postgresql+psycopg://u:p@h:5432/db"
        assert s.psycopg_dsn == "postgresql://u:p@h:5432/db"


async def test_the_deal_sheet_is_two_structured_cards_what_they_asked_and_our_offer(api):
    script_first_offer(api.llms)
    sub = await start(api)
    events = await stream(api, sub)
    sheet = next(d for e, d in reversed(events) if e == "deal_sheet")
    assert (
        sheet["brand_card"]["content_fee"] == "800.00"
        and "standard_terms" not in sheet["brand_card"]
    )
    assert [x["label"] for x in sheet["brand_card"]["deliverables"]] == [
        "Instagram Reel",
        "Instagram Stories (set of 3)",
    ]
    assert sheet["offer"]["total"] == "1650.00" and sheet["offer"]["card"]["standard_terms"]
    conv = (await api.get(f"/api/conversations/{sub['conversation_id']}")).json()
    assert conv["deal_sheet"] == sheet


async def test_a_returning_client_is_told_which_run_to_follow(api):
    from app.models import Input

    script_first_offer(api.llms)
    sub = await start(api)
    await stream(api, sub)
    assert (await api.get(f"/api/conversations/{sub['conversation_id']}")).json()[
        "active_input"
    ] is None
    pending_id = uuid.uuid4()
    async with session_scope() as s:
        s.add(
            Input(
                id=pending_id,
                conversation_id=uuid.UUID(sub["conversation_id"]),
                kind="brand_message",
                payload={"text": "x", "attempts": 0},
                status="processing",
            )
        )
    conv = (await api.get(f"/api/conversations/{sub['conversation_id']}")).json()
    assert conv["active_input"] == {"input_id": str(pending_id), "after_seq": conv["last_seq"]}
    async with session_scope() as s:  # leave nothing half-done for the fixture teardown
        (await s.get(Input, pending_id)).status = "applied"


# --------------------------------------------------------------------------- NUL characters
async def test_a_nul_character_from_the_brand_never_reaches_the_database(api):
    """Seen with the real model: a NUL inside text made PostgreSQL reject the whole write."""
    r = await api.post(
        "/api/conversations",
        json={
            "creator_id": await creator_id(api),
            "brand_name": "Nul\x00 Brand",
            "text": FIRST + "\x00",
        },
    )
    assert r.status_code == 201, r.text
    s = r.json()
    await stream(api, s)
    conv = (await api.get(f"/api/conversations/{s['conversation_id']}")).json()
    assert conv["brand_name"] == "Nul Brand"
    assert all("\x00" not in m["content"] for m in conv["messages"])


async def test_brand_role_cannot_reach_creator_side(monkeypatch):
    """A brand login can talk to the agent but never approve, read floors or the Inspector."""
    auth._attempts.clear()
    monkeypatch.setattr(get_settings(), "brand_password", "brand-pw")
    app = create_app(with_lifespan=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/auth/login", json={"username": "brand", "password": "brand-pw"})
        assert r.status_code == 200 and r.json()["role"] == "brand"
        assert (await c.get("/api/creators")).status_code == 200  # names only
        some = uuid.uuid4()
        for method, path in (
            ("GET", f"/api/creators/{some}/profile"),
            ("PUT", f"/api/creators/{some}/profile"),
            ("GET", f"/api/creators/{some}/escalations"),
            ("GET", f"/api/creators/{some}/inbox"),
            ("GET", f"/api/creators/{some}/agreements"),
            ("POST", f"/api/escalations/{some}/answer"),
            ("GET", f"/api/conversations/{some}/trace"),
            ("GET", "/api/metrics"),
        ):
            r = await c.request(method, path, json={})
            assert r.status_code == 403 and r.json()["code"] == "forbidden", (method, path)
        # a disabled role (no password) cannot log in at all
        monkeypatch.setattr(get_settings(), "brand_password", "")
        auth._attempts.clear()
        bad = await c.post("/api/auth/login", json={"username": "brand", "password": ""})
        assert bad.status_code == 401
