"""A scripted chat model: the caller decides exactly what the "LLM" says, so the graph, tools,
guard and commit logic run for real without any network. Used by the tests and to generate
the sample conversations at seed time (no API key needed)."""

from collections.abc import Iterator
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, Field

from app.agent.llm import LLMs
from app.agent.schemas import Claims, Understanding


class ScriptedChat(BaseChatModel):
    script: list[Any] = Field(default_factory=list)
    default: Any = None
    seen: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _next(self) -> Any:
        if self.script:
            return self.script.pop(0)
        if self.default is not None:
            return self.default
        raise AssertionError("ScriptedChat ran out of scripted responses")

    def _generate(
        self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs
    ) -> ChatResult:
        self.seen.append(messages)
        item = self._next()
        if isinstance(item, BaseException):
            raise item
        assert isinstance(item, AIMessage), f"expected AIMessage, got {type(item)}"
        return ChatResult(generations=[ChatGeneration(message=item)])

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        def run(messages):
            self.seen.append(messages)
            item = self._next()
            if isinstance(item, BaseException):
                raise item
            assert isinstance(item, BaseModel), f"expected a {schema.__name__}, got {type(item)}"
            return {
                "raw": AIMessage(
                    content="",
                    usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                ),
                "parsed": item,
                "parsing_error": None,
            }

        return RunnableLambda(run)


def say(text: str) -> AIMessage:
    return AIMessage(
        content=text, usage_metadata={"input_tokens": 12, "output_tokens": 8, "total_tokens": 20}
    )


def call(name: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}"}])


def scripted() -> LLMs:
    return LLMs(
        negotiator=ScriptedChat(),
        writer=ScriptedChat(),
        structured=ScriptedChat(),
        verifier=ScriptedChat(default=Claims(grants=[])),
        names={
            "negotiator": "fake",
            "writer": "fake",
            "structured": "fake",
            "verifier": "fake-small",
        },
    )


def understanding(**kw: Any) -> Understanding:
    base: dict[str, Any] = {"intent": "new_offer", "language": "en", "summary": "test"}
    base.update(kw)
    return Understanding.model_validate(base)


def lines(iterator: Iterator[str]) -> list[str]:
    return list(iterator)
