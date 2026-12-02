"""The negotiator's tools: they refuse moves the code knows are pointless."""

from app.agent.toolbox import Toolbox
from app.domain.terms import Line
from tests.agent.test_guard import ctx
from tests.helpers import D, lucia_terms


def box(brand_terms):
    return Toolbox(ctx(brand_terms=brand_terms), tracer=None)  # only the pure helper is used


def test_asking_for_the_date_is_refused_when_scope_budget_and_category_are_known():
    known = lucia_terms(lines=[Line(key="ig_reel")], content_fee=D("300"), go_live=None)
    assert box(known)._only_optional_facts_missing(["the go-live date", "whether ads are planned"])


def test_a_real_missing_fact_may_still_be_asked():
    known = lucia_terms(lines=[Line(key="ig_reel")], content_fee=D("300"), go_live=None)
    assert not box(known)._only_optional_facts_missing(["which product it is"])
    no_budget = lucia_terms(lines=[Line(key="ig_reel")], content_fee=None, go_live=None)
    assert not box(no_budget)._only_optional_facts_missing(["the go-live date"])


async def test_lowering_the_fee_and_lengthening_payment_in_one_move_is_refused():
    from app.agent.schemas import LineDraft, SurchargeDraft, TermsDraft

    prev = lucia_terms(lines=[Line(key="ig_reel")], content_fee=D("1200"), net_days=15)
    c = ctx(brand_terms=None)
    c.offer_terms = prev
    box_ = Toolbox(c, tracer=None)
    draft = TermsDraft(
        lines=[LineDraft(key="ig_reel")],
        content_fee="1100.00",
        usage=SurchargeDraft(status="none"),
        exclusivity=SurchargeDraft(status="none"),
        net_days=30,
        go_live="2027-02-01",
        content_language="es",
        category="skincare",
    )

    class A:
        terms = draft
        rationale = "x"

    out = await box_._propose_terms(A())
    assert out["staged"] is False and out["problems"][0]["code"] == "two_concessions"
