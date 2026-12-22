"""通过命令行测量一次普通或流式模型调用。"""

import argparse
import asyncio
import json
import logging
from collections.abc import Sequence
from contextlib import aclosing
from pathlib import Path
from time import perf_counter

from openai import APIError, AsyncOpenAI

from zhivai.core.settings import Settings, get_settings
from zhivai.llm.context import ContextBuilder, Evidence
from zhivai.llm.contracts import Usage
from zhivai.llm.openai_provider import OpenAIProvider
from zhivai.llm.sampling import PROFILES, get_profile

SYSTEM_PROMPT = "你是智维平台的设备运维助手。仅根据给定证据回答，信息不足时说明需要查询监控系统。"
logger = logging.getLogger(__name__)


async def probe(
    settings: Settings,
    question: str,
    *,
    stream: bool,
    max_tokens: int,
    evidence: Sequence[Evidence] = (),
    deep_read: bool = False,
    sampling_profile: str = "chat",
    seed: int | None = None,
) -> dict[str, object]:
    if not settings.llm_base_url or not settings.llm_model or not settings.llm_api_key:
        raise ValueError("请配置 LLM_BASE_URL、LLM_MODEL 和 LLM_API_KEY")
    sampling = get_profile(sampling_profile)
    logger.info(
        "model=%s sampling_profile=%s seed=%s max_tokens=%d",
        settings.llm_model,
        sampling_profile,
        seed,
        max_tokens,
    )
    context = ContextBuilder(settings.llm_model, settings.llm_context_window).build(
        system=SYSTEM_PROMPT, question=question, output=max_tokens, evidence=evidence, deep_read=deep_read
    )
    budget = context.budget
    truncated = bool(context.dropped or context.history_dropped)
    logger.info(
        "tokens_in=%d truncated=%s estimated=%s kept=%d dropped=%d prefix_key=%s",
        budget.tokens_in,
        truncated,
        budget.estimated,
        len(context.kept),
        len(context.dropped),
        context.prefix_key,
    )
    messages = context.messages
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
        provider = OpenAIProvider(
            client, model, stream_usage=settings.llm_stream_usage, sampling=sampling, seed=seed
        )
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
        "evidence_kept": context.kept,
        "evidence_dropped": context.dropped,
        "prefix_key": context.prefix_key,
        "sampling_profile": sampling_profile,
        "seed": seed,
        "max_tokens": max_tokens,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--profile", choices=PROFILES, default="chat")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--evidence-file", action="append", type=Path, default=[])
    parser.add_argument("--deep-read", action="store_true", help="要求完整保留所提供的资料")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    max_tokens = args.max_tokens if args.max_tokens is not None else get_profile(args.profile).max_tokens
    if max_tokens < 1:
        parser.error("--max-tokens 必须为正整数")
    try:
        evidence = [
            Evidence(f"file-{index}", path.read_text(encoding="utf-8"))
            for index, path in enumerate(args.evidence_file, 1)
        ]
        result = asyncio.run(
            probe(
                get_settings(),
                args.question,
                stream=args.stream,
                max_tokens=max_tokens,
                evidence=evidence,
                deep_read=args.deep_read,
                sampling_profile=args.profile,
                seed=args.seed,
            )
        )
    except OSError as exc:
        parser.exit(1, f"读取资料失败：{type(exc).__name__}\n")
    except ValueError as exc:
        parser.exit(1, f"配置或响应无效：{exc}\n")
    except APIError as exc:
        parser.exit(1, f"模型调用失败：{type(exc).__name__}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
