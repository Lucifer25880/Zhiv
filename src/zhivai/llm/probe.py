"""通过命令行测量一次普通或流式模型调用。"""

import argparse
import asyncio
import json
import logging
from collections.abc import Sequence
from contextlib import aclosing
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from openai import APIError, AsyncOpenAI

from zhivai.core.settings import Settings, get_settings
from zhivai.llm.context import ContextBuilder, Evidence
from zhivai.llm.contracts import Usage
from zhivai.llm.diagnosis_policy import POLICY, CauseBallot, Severity, parse_ballot, vote
from zhivai.llm.openai_provider import OpenAIProvider
from zhivai.llm.prompts import Diagnosis, PromptId, get_registry, pick_prompt_version, render_diagnose
from zhivai.llm.sampling import PROFILES, get_profile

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
    prompt_id: PromptId = "assistant",
    prompt_version: int = 1,
) -> dict[str, object]:
    if not settings.llm_base_url or not settings.llm_model or not settings.llm_api_key:
        raise ValueError("请配置 LLM_BASE_URL、LLM_MODEL 和 LLM_API_KEY")
    sampling = get_profile(sampling_profile)
    prompt = get_registry().get(prompt_id, prompt_version)
    logger.info(
        "model=%s sampling_profile=%s seed=%s max_tokens=%d",
        settings.llm_model,
        sampling_profile,
        seed,
        max_tokens,
    )
    context = ContextBuilder(settings.llm_model, settings.llm_context_window).build(
        system=prompt.render(),
        question=question,
        output=max_tokens,
        evidence=evidence,
        deep_read=deep_read,
    )
    budget = context.budget
    truncated = bool(context.dropped or context.history_dropped)
    logger.info(
        "prompt_id=%s tokens_in=%d truncated=%s estimated=%s kept=%d dropped=%d prefix_key=%s",
        prompt_id,
        budget.tokens_in,
        truncated,
        budget.estimated,
        len(context.kept),
        len(context.dropped),
        context.prefix_key,
    )
    messages = context.messages
    render_hash = sha256(
        json.dumps([(message.role, message.content) for message in messages]).encode()
    ).hexdigest()
    logger.info("prompt_ref=%s content_hash=%s render_hash=%s", prompt.ref, prompt.content_hash, render_hash)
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
        "prompt_id": prompt_id,
        "prompt_ref": prompt.ref,
        "content_hash": prompt.content_hash,
        "render_hash": render_hash,
    }


async def diagnose(
    settings: Settings,
    *,
    model: str,
    rpm: int,
    alarm_text: str,
    max_tokens: int = 256,
    evidence: Sequence[Evidence] = (),
    deep_read: bool = False,
    stream: bool = False,
    seed: int | None = None,
) -> dict[str, object]:
    question = render_diagnose(model=model, rpm=rpm, alarm_text=alarm_text)
    attempts: list[dict[str, object]] = []
    for attempt in (1, 2):
        result = await probe(
            settings,
            question,
            stream=stream,
            max_tokens=max_tokens,
            evidence=evidence,
            deep_read=deep_read,
            sampling_profile="extract",
            seed=seed,
            prompt_id="diagnose",
        )
        attempts.append({key: value for key, value in result.items() if key != "text"})
        try:
            if result["finish_reason"] in ("length", "content_filter", "tool_calls"):
                raise ValueError("诊断输出未正常结束")
            text = result["text"]
            if not isinstance(text, str):
                raise ValueError("诊断输出必须为文本")
            diagnosis = Diagnosis.model_validate_json(text)
        except ValueError:
            logger.warning(
                "prompt_ref=%s content_hash=%s parse_ok=false attempt=%d",
                result.get("prompt_ref"),
                result.get("content_hash"),
                attempt,
            )
            question += "\n请严格按指定 JSON 格式返回完整对象。"
            continue
        logger.info(
            "prompt_ref=%s content_hash=%s parse_ok=true attempt=%d",
            result.get("prompt_ref"),
            result.get("content_hash"),
            attempt,
        )
        return {"diagnosis": diagnosis.model_dump(), "attempts": attempts}
    raise ValueError("诊断输出连续两次未通过 JSON 校验")


async def diagnose_cause(
    settings: Settings,
    *,
    severity: Severity,
    model: str,
    rpm: int,
    alarm_text: str,
    max_tokens: int | None = None,
    evidence: Sequence[Evidence] = (),
    deep_read: bool = False,
    stream: bool = False,
    seed: int | None = None,
    prompt_version: int = 1,
) -> dict[str, object]:
    policy = POLICY[severity]
    question = render_diagnose(model=model, rpm=rpm, alarm_text=alarm_text, root_cause=True)
    ballots: list[CauseBallot] = []
    attempts: list[dict[str, object]] = []
    for index in range(policy.votes):
        result = await probe(
            settings,
            question,
            stream=stream,
            max_tokens=max_tokens if max_tokens is not None else get_profile(policy.profile).max_tokens,
            evidence=evidence,
            deep_read=deep_read,
            sampling_profile=policy.profile,
            seed=seed + index if seed is not None else None,
            prompt_id=policy.prompt_id,
            prompt_version=prompt_version,
        )
        metadata = {key: value for key, value in result.items() if key != "text"}
        attempts.append(metadata)
        raw = result["text"]
        try:
            if result["finish_reason"] in ("length", "content_filter", "tool_calls") or not isinstance(
                raw, str
            ):
                raise ValueError("诊断输出未正常结束")
            ballots.append(parse_ballot(raw))
        except ValueError:
            metadata["validation"] = "failed"
        else:
            metadata["validation"] = "ok"
        logger.info(
            "prompt_ref=%s content_hash=%s parse_ok=%s",
            result.get("prompt_ref"),
            result.get("content_hash"),
            metadata["validation"] == "ok",
        )
    cause, share = vote([ballot.cause for ballot in ballots], policy.votes)
    winners = [ballot for ballot in ballots if ballot.cause == cause]
    confidence = round(sum(ballot.confidence for ballot in winners) / len(winners), 2) if winners else None
    logger.info("severity=%s votes=%d share=%.2f cause=%s", severity, len(ballots), share, cause or "unknown")
    return {
        "severity": severity,
        "cause": cause or "unknown",
        "votes": len(ballots),
        "planned_votes": policy.votes,
        "share": round(share, 2),
        "confidence": confidence,
        "reason": None if cause else "票数不足或平票，转人工",
        "ballots": [ballot.model_dump() for ballot in ballots],
        "attempts": attempts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--profile", choices=PROFILES)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--evidence-file", action="append", type=Path, default=[])
    parser.add_argument("--deep-read", action="store_true", help="要求完整保留所提供的资料")
    parser.add_argument("--diagnose", action="store_true", help="将输入作为告警描述执行结构化诊断")
    parser.add_argument("--device-model")
    parser.add_argument("--rated-rpm", type=int)
    parser.add_argument("--severity", choices=POLICY, help="已知告警等级，启用分级根因投票")
    parser.add_argument("--prompt-version", type=int, choices=(1, 2))
    parser.add_argument("--rollout", type=int, default=0, help="分步诊断候选版本的灰度百分比")
    parser.add_argument("--subject", help="灰度分流稳定主体标识")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    profile = args.profile or ("extract" if args.diagnose else "chat")
    if args.severity and (not args.diagnose or args.profile):
        parser.error("--severity 需要 --diagnose，采样配置由告警策略决定")
    if args.prompt_version is not None or args.rollout or args.subject:
        if args.severity not in ("P1", "P2") or (
            args.prompt_version is not None and (args.rollout or args.subject)
        ):
            parser.error("版本选择或灰度仅用于 P1/P2，且不能同时指定")
        if args.prompt_version is None and (
            not args.subject or not args.subject.strip() or not 0 <= args.rollout <= 100
        ):
            parser.error("灰度需要 --subject 及 0-100 的 --rollout")
    version = args.prompt_version or (pick_prompt_version(args.subject, args.rollout) if args.subject else 1)
    if args.diagnose and (not args.device_model or not args.rated_rpm or profile != "extract"):
        parser.error("诊断需要 --device-model、--rated-rpm 及 extract 配置")
    max_tokens = args.max_tokens if args.max_tokens is not None else get_profile(profile).max_tokens
    if max_tokens < 1:
        parser.error("--max-tokens 必须为正整数")
    try:
        evidence = [
            Evidence(f"file-{index}", path.read_text(encoding="utf-8"))
            for index, path in enumerate(args.evidence_file, 1)
        ]
        if args.severity:
            result = asyncio.run(
                diagnose_cause(
                    get_settings(),
                    severity=args.severity,
                    model=args.device_model,
                    rpm=args.rated_rpm,
                    alarm_text=args.question,
                    max_tokens=args.max_tokens,
                    evidence=evidence,
                    deep_read=args.deep_read,
                    stream=args.stream,
                    seed=args.seed,
                    prompt_version=version,
                )
            )
        elif args.diagnose:
            result = asyncio.run(
                diagnose(
                    get_settings(),
                    model=args.device_model,
                    rpm=args.rated_rpm,
                    alarm_text=args.question,
                    max_tokens=max_tokens,
                    evidence=evidence,
                    deep_read=args.deep_read,
                    stream=args.stream,
                    seed=args.seed,
                )
            )
        else:
            result = asyncio.run(
                probe(
                    get_settings(),
                    args.question,
                    stream=args.stream,
                    max_tokens=max_tokens,
                    evidence=evidence,
                    deep_read=args.deep_read,
                    sampling_profile=profile,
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
