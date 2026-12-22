"""通过 OpenAI Chat Completions 兼容协议访问文本模型。"""

from collections.abc import AsyncGenerator, Sequence

from openai import AsyncOpenAI
from openai.types import CompletionUsage
from openai.types.chat import ChatCompletionMessageParam

from zhivai.llm.contracts import Capability, Completion, Message, Usage
from zhivai.llm.sampling import SamplingProfile


def _messages(messages: Sequence[Message]) -> list[ChatCompletionMessageParam]:
    payload: list[ChatCompletionMessageParam] = []
    for message in messages:
        if message.role == "system":
            payload.append({"role": "system", "content": message.content})
        elif message.role == "user":
            payload.append({"role": "user", "content": message.content})
        else:
            payload.append({"role": "assistant", "content": message.content})
    return payload


def _usage(usage: CompletionUsage | None) -> Usage | None:
    return Usage(usage.prompt_tokens, usage.completion_tokens) if usage is not None else None


class OpenAIProvider:
    def __init__(
        self,
        client: AsyncOpenAI,
        model: str,
        *,
        context_window: int | None = None,
        stream_usage: bool = True,
        sampling: SamplingProfile | None = None,
        seed: int | None = None,
    ) -> None:
        self.client = client
        self.name = model
        self.cap = Capability(context_window=context_window)
        self.stream_usage = stream_usage
        self.sampling = sampling
        self.seed = seed

    async def chat(self, messages: Sequence[Message], *, max_tokens: int) -> Completion:
        response = await self.client.chat.completions.create(
            model=self.name,
            messages=_messages(messages),
            max_tokens=max_tokens,
            n=1,
            extra_body=self.sampling.parameters(self.seed) if self.sampling else None,
        )
        if not response.choices:
            raise ValueError("模型响应缺少候选文本")
        choice = response.choices[0]
        return Completion(
            response.model, choice.message.content or "", choice.finish_reason, _usage(response.usage)
        )

    async def stream(
        self, messages: Sequence[Message], *, max_tokens: int
    ) -> AsyncGenerator[Completion, None]:
        if self.stream_usage:
            response = await self.client.chat.completions.create(
                model=self.name,
                messages=_messages(messages),
                max_tokens=max_tokens,
                n=1,
                stream=True,
                stream_options={"include_usage": True},
                extra_body=self.sampling.parameters(self.seed) if self.sampling else None,
            )
        else:
            response = await self.client.chat.completions.create(
                model=self.name,
                messages=_messages(messages),
                max_tokens=max_tokens,
                n=1,
                stream=True,
                extra_body=self.sampling.parameters(self.seed) if self.sampling else None,
            )
        async with response:
            async for chunk in response:
                choice = chunk.choices[0] if chunk.choices else None
                yield Completion(
                    chunk.model,
                    (choice.delta.content or "") if choice else "",
                    choice.finish_reason if choice else None,
                    _usage(chunk.usage),
                )
