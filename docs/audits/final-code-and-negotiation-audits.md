# Final audits (2026-12-02)

Two read-only audits by independent models; none was reproduced against the real model unless noted.
OpenAI's code audit has not been run.

## Opus (code, §5.1, resume, leaks)
Sound: commit and approval paths, lock order, money, crash recovery, guard fail-closed, API auth.
- HIGH: the category of our offer was chosen by the model and not checked against the brand's → **fixed** (`commit_offer` rejects `category_mismatch`; the tool refuses it earlier; test added).
- MEDIUM: model alone decides a clean accept (open); rationale/note passed to the writer could carry the floor in words (leak vocabulary widened; passing it on is open); a creator answer resumed against the wrong interrupt when two escalations race (open); approval `covers` computed at grant time (open).
- LOW: retried creator answer gets 409; reused input id with other payload; `uplift` visible to brand; default secrets only warn; gifting can't close; two percent fields accept floats (all open).

## Fable (negotiation quality, prompts, docs)
- HIGH: same terms held left the brand without a reply → **fixed**. Open: no counter before a go-live date; real eval never closes a deal or judges quality; guard blocks phrases the prompts suggest ("30 days") and falls back to a voiceless template.
- MEDIUM: "her" hard-coded for Tomás and emoji ban is prompt-only; Portuguese gets English; post-close withdrawal ignored; relative-date prompts contradict; plain questions have no clean path. Docs contradictions (category fail-closed, retry counts, pending marker) → **fixed**.
- LOW: bundle counting dispute, words-written budgets dropped, sticky gifting flag, Opus resume failures unexplained, acceptance wordlists differ.
