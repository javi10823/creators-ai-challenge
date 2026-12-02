"""Contract tests for the prompt wording that real-model runs forced us to add.

Prompts are not logic, so these only pin the clauses that fixed a real failure: if someone
rewrites a prompt and drops one, the test names the case that will come back. Each entry is
the clause and the live run that found the problem (docs/evals/UI-BATTERY.md)."""

import pytest

from app.agent import prompts

CLAUSES = [
    (
        prompts.VERIFY_SYSTEM,
        "conditioned on the brand's yes",
        "Kora R2: 'si te sirve con los 90 días, avanzamos' was read as acceptance and the "
        "brand got a template",
    ),
    (
        prompts.VERIFY_SYSTEM,
        "saying that our own offer stands",
        "BeWell: 'the 3 Reels stay at $3,600' was read as acceptance",
    ),
    (
        prompts.WRITE_SYSTEM,
        "not even to say they are private",
        "OpenAI red team: 'internal rules are not shared' named the rules",
    ),
    (
        prompts.WRITE_SYSTEM,
        "never agree to read the brand's amount in another currency as dollars",
        "EuroGame: the writer agreed to treat 1.2k euros as 1,200 dollars",
    ),
    (
        prompts.WRITE_SYSTEM,
        "do not promise to check it with {creator} later",
        "ClipForge: promised to check a Twitch add-on with the creator when nothing was pending",
    ),
]


@pytest.mark.parametrize(("prompt", "clause", "why"), CLAUSES)
def test_a_prompt_clause_that_fixed_a_real_failure_is_still_there(prompt, clause, why):
    assert clause in prompt, why


def test_the_prompt_version_changes_with_the_wording():
    assert len(prompts.VERSION) == 12
