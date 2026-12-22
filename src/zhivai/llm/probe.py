"""通过命令行测量一次普通或流式模型调用。"""

import argparse
import asyncio
import json
import logging
from contextlib import aclosing
from time import perf_counter

from openai import APIError, AsyncOpenAI

from zhivai.core.settings import Settings, get_settings
from zhivai.core.tokens import HistoryTrimmer
from zhivai.llm.contracts import Message, Usage
from zhivai.llm.openai_provider import OpenAIProvider

SYSTEM_PROMPT = "你是智维平台的设备运维助手。仅根据给定证据回答，信息不足时说明需要查询监控系统。"
logger = logging.getLogger(__name__)


async def probe(settings: Settings, question: str, *, stream: bool, max_tokens: int) -> dict[str, object]:
    if not settings.llm_base_url or not settings.llm_model or not settings.llm_api_key:
        raise ValueError("请配置 LLM_BASE_URL、LLM_MODEL 和 LLM_API_KEY")
    history, budget, truncated = HistoryTrimmer(settings.llm_model, settings.llm_context_window).trim(
        system=SYSTEM_PROMPT, history=[], retrieved=[], question=question, output=max_tokens
    )
    logger.info("tokens_in=%d truncated=%s estimated=%s", budget.tokens_in, truncated, budget.estimated)
    if budget.remaining is not None and budget.remaining < 0:
        raise ValueError(f"请求预计超出窗口 {-budget.remaining} token。{budget.advice}")
    messages = [Message("system", SYSTEM_PROMPT), *history, Message("user", question)]
    first_ms: float | None = None
    usage: Usage | None = None
    finish_reason: str | None = None
    parts: list[str] = []
    model = settings.llm_model
    async with AsyncOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key.get_secret_value(),
        max_retries=0,
        timeout=30,
    ) as client:
        provider = OpenAIProvider(client, model, stream_usage=settings.llm_stream_usage)
        start = perf_counter()
        if stream:
            async with aclosing(provider.stream(messages, max_tokens=max_tokens)) as events:
                async for event in events:
                    if event.text:
                        if first_ms is None:
                            first_ms = (perf_counter() - start) * 1000
                        parts.append(event.text)
                    model = event.model
                    usage = event.usage or usage
                    finish_reason = event.finish_reason or finish_reason
        else:
            result = await provider.chat(messages, max_tokens=max_tokens)
            parts.append(result.text)
            model, usage, finish_reason = result.model, result.usage, result.finish_reason
        total_ms = (perf_counter() - start) * 1000

    inputs, outputs = settings.llm_input_price_usd, settings.llm_output_price_usd
    cost = (
        usage.cost_usd(inputs, outputs)
        if usage is not None and inputs is not None and outputs is not None
        else None
    )
    return {
        "model": model,
        "text": "".join(parts),
        "finish_reason": finish_reason,
        "prompt_tokens": usage.prompt_tokens if usage is not None else None,
        "completion_tokens": usage.completion_tokens if usage is not None else None,
        "ttft_ms": round(first_ms, 2) if first_ms is not None else None,
        "total_ms": round(total_ms, 2),
        "estimated_cost_usd": str(cost) if cost is not None else None,
        "estimated_prompt_tokens": budget.tokens_in,
        "token_count_estimated": budget.estimated,
        "context_remaining": budget.remaining,
        "truncated": truncated,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--max-tokens", type=int, default=256)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.max_tokens < 1:
        parser.error("--max-tokens 必须为正整数")
    try:
        result = asyncio.run(
            probe(get_settings(), args.question, stream=args.stream, max_tokens=args.max_tokens)
        )
    except ValueError as exc:
        parser.exit(1, f"配置或响应无效：{exc}\n")
    except APIError as exc:
        parser.exit(1, f"模型调用失败：{type(exc).__name__}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
