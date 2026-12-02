"""The model layer. Thin, generic code over LangChain chat models, so the same logic runs
against Claude in production and a scripted fake in tests.

Rules from the Claude API for this model family (Sonnet 5.5 / Haiku 5.5):
* never set temperature/top_p/top_k;
* never force tool_choice (it returns 400): structured outputs use `json_schema`, and the
  tool loop uses auto tool choice and nudges the model if it forgets to call an action;
* effort goes through `output_config.effort`; thinking is left at its default;
* a `refusal` stop reason is a normal outcome: it raises LLMRefusal and the caller fails closed.
"""

from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from pydantic import BaseModel

from app.agent import prompts
from app.agent.context import Ctx
from app.agent.schemas import Claims, Interpretation, Understanding
from app.agent.tool_specs import tool_specs
from app.agent.toolbox import Toolbox
from app.agent.tracing import Tracer
from app.config import Settings
from app.textutil import clean_deep, clean_text

MAX_TOOL_STEPS = 8


class LLMRefusal(Exception):
    """The provider declined the request (stop_reason == 'refusal')."""


class LLMUnavailable(Exception):
    """No usable model (missing key, provider error after retries)."""


def _usage(msg: BaseMessage) -> tuple[int | None, int | None]:
    u = getattr(msg, "usage_metadata", None) or {}
    return u.get("input_tokens"), u.get("output_tokens")


def _traced_input(**fields: Any) -> dict[str, Any]:
    """What an `llm` trace event records as input, tagged with the prompt version."""
    return {"prompt_version": prompts.VERSION, **fields}


def _check_refusal(msg: BaseMessage) -> None:
    if (getattr(msg, "response_metadata", None) or {}).get("stop_reason") == "refusal":
        raise LLMRefusal("model refused the request")


@dataclass
class LLMs:
    """The five model roles. In production each is a ChatAnthropic; tests inject scripted ones."""

    negotiator: BaseChatModel
    writer: BaseChatModel
    structured: BaseChatModel  # understanding and interpretation
    verifier: BaseChatModel
    names: dict[str, str]

    async def _structured(
        self,
        model: BaseChatModel,
        schema: type[BaseModel],
        messages: list[BaseMessage],
        tracer: Tracer,
        name: str,
        role: str,
    ) -> Any:
        async with tracer.span(
            "llm", name, input=_traced_input(messages=[m.content for m in messages])
        ) as sp:
            sp.model = self.names.get(role)
            runnable = model.with_structured_output(schema, method="json_schema", include_raw=True)
            out = await runnable.ainvoke(messages)
            raw = out["raw"]
            sp.tokens_in, sp.tokens_out = _usage(raw)
            _check_refusal(raw)
            if out.get("parsing_error") or out.get("parsed") is None:
                raise LLMUnavailable(f"unparseable structured output: {out.get('parsing_error')}")
            # strip NULs the model may have put inside quoted strings (Postgres rejects them)
            parsed = schema.model_validate(clean_deep(out["parsed"].model_dump()))
            sp.output = parsed
            return parsed

    async def understand(self, ctx: Ctx, tracer: Tracer) -> Understanding:
        return await self._structured(
            self.structured,
            Understanding,
            prompts.understand_messages(ctx),
            tracer,
            "understand",
            "structured",
        )

    async def interpret(
        self, ctx: Ctx, proposal: Any, instruction: str, tracer: Tracer
    ) -> Interpretation:
        return await self._structured(
            self.structured,
            Interpretation,
            prompts.interpret_messages(ctx, proposal, instruction),
            tracer,
            "interpret_instruction",
            "structured",
        )

    async def verify(
        self, text: str, facts: dict[str, Any], keys: dict[str, str], tracer: Tracer
    ) -> Claims:
        return await self._structured(
            self.verifier,
            Claims,
            prompts.verify_messages(text, facts, keys),
            tracer,
            "verify_claims",
            "verifier",
        )

    async def write(
        self,
        ctx: Ctx,
        plan: dict[str, Any],
        language: str,
        feedback: list[str] | None,
        tracer: Tracer,
    ) -> str:
        messages = prompts.write_messages(ctx, plan, language, feedback)
        async with tracer.span(
            "llm", "write_reply", input=_traced_input(plan=plan.get("kind"), feedback=feedback)
        ) as sp:
            sp.model = self.names.get("writer")
            ai = await self.writer.ainvoke(messages)
            sp.tokens_in, sp.tokens_out = _usage(ai)
            _check_refusal(ai)
            text = ai.text.strip() if hasattr(ai, "text") else str(ai.content).strip()
            text = clean_text(text)
            sp.output = text
            return text

    async def negotiate(
        self, ctx: Ctx, toolbox: Toolbox, tracer: Tracer, creator_note: str | None = None
    ) -> dict[str, Any] | None:
        """Tool loop (bounded). Returns the staged action, or None if the model never chose one."""
        model = self.negotiator.bind_tools(tool_specs())
        messages: list[BaseMessage] = list(prompts.negotiate_messages(ctx, creator_note))
        nudged = False
        for step in range(MAX_TOOL_STEPS):
            async with tracer.span("llm", "negotiate_step", input=_traced_input(step=step)) as sp:
                sp.model = self.names.get("negotiator")
                ai: AIMessage = await model.ainvoke(messages)
                sp.tokens_in, sp.tokens_out = _usage(ai)
                _check_refusal(ai)
                sp.output = {
                    "tool_calls": [c["name"] for c in ai.tool_calls],
                    "text": ai.text if hasattr(ai, "text") else "",
                }
            messages.append(ai)
            if not ai.tool_calls:
                if nudged:
                    return None
                nudged = True
                messages.append(
                    HumanMessage(
                        "Call exactly one action tool now: propose_terms, escalate_to_creator, "
                        "decline or ask_brand."
                    )
                )
                continue
            for call in ai.tool_calls:
                out = await toolbox.run(call["name"], clean_deep(call["args"]))
                messages.append(
                    ToolMessage(content=out, tool_call_id=call["id"], name=call["name"])
                )
            if toolbox.action is not None:
                return toolbox.action
        return None


def build_llms(settings: Settings) -> LLMs:
    """Production wiring. Everything configurable by environment variable."""
    if not settings.anthropic_api_key:
        raise LLMUnavailable("ANTHROPIC_API_KEY is not set")
    from langchain_anthropic import ChatAnthropic

    def make(model: str, effort: str, max_tokens: int) -> ChatAnthropic:
        return ChatAnthropic(
            model=model,
            api_key=settings.anthropic_api_key,
            effort=effort,
            max_tokens=max_tokens,
            timeout=90,
            max_retries=2,
        )

    main, verifier = settings.llm_model, settings.llm_verifier_model
    cap = settings.llm_max_tokens_per_turn
    return LLMs(
        negotiator=make(main, settings.llm_effort, cap),
        writer=make(main, settings.llm_writer_effort, cap),
        structured=make(main, settings.llm_effort, cap),
        verifier=make(verifier, settings.llm_verifier_effort, cap),
        names={"negotiator": main, "writer": main, "structured": main, "verifier": verifier},
    )
