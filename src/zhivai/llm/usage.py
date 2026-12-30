"""Persist model attempts, estimated charges and transactional daily token reservations."""

import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from math import ceil

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.exceptions import ZhivError
from zhivai.core.tokens import count_tokens
from zhivai.db.models import LLMBudget, LLMCall
from zhivai.llm.contracts import Usage
from zhivai.llm.providers import ProviderId
from zhivai.llm.routing import RoutingConfig, TokenPrice
from zhivai.llm.tool_contracts import ToolDefinition, ToolMessage


class BudgetExceeded(ZhivError):
    code = "MODEL_BUDGET_EXCEEDED"
    message = "已达到模型 Token 预算，请调整额度或稍后重试。"
    status_code = 429


def estimate_tokens(
    model: str, messages: Sequence[ToolMessage], tools: Sequence[ToolDefinition], max_tokens: int
) -> int:
    payload = json.dumps(
        [*[asdict(message) for message in messages], *[asdict(tool) for tool in tools]], ensure_ascii=False
    )
    return ceil(count_tokens(payload, model).tokens * 1.2) + 128 + max_tokens


class UsageMeter:
    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        profile_id: str,
        request_id: str,
        config: RoutingConfig,
        global_limit: int,
        primary: tuple[ProviderId, str],
    ) -> None:
        self.factory, self.profile_id, self.request_id = factory, profile_id, request_id
        self.config, self.primary = config, primary
        self.day = datetime.now(UTC).date().isoformat()
        self.scopes = sorted([("global", global_limit), (profile_id, config.daily_token_limit)])
        self.budget_tokens = 0
        self.input_tokens = self.output_tokens = self.cached_tokens = self.calls = 0
        self.cost = Decimal(0)
        self.unknown_cost = self.unknown_usage = 0
        self.ttft_ms: int | None = None
        self.models: list[str] = []

    def price(self, provider: ProviderId, model: str) -> TokenPrice | None:
        return self.config.primary_price if (provider, model) == self.primary else self.config.fast_price

    async def reserve(
        self, model: str, messages: Sequence[ToolMessage], tools: Sequence[ToolDefinition], max_tokens: int
    ) -> int:
        amount = estimate_tokens(model, messages, tools, max_tokens)
        if self.budget_tokens + amount > self.config.request_token_limit:
            raise BudgetExceeded()
        async with self.factory.begin() as session:
            for scope, limit in self.scopes:
                if await session.get(LLMBudget, (scope, self.day)) is None:
                    try:
                        async with session.begin_nested():
                            session.add(LLMBudget(scope=scope, day=self.day, tokens=0))
                            await session.flush()
                    except IntegrityError:
                        pass
                statement = update(LLMBudget).where(LLMBudget.scope == scope, LLMBudget.day == self.day)
                if limit:
                    statement = statement.where(LLMBudget.tokens + amount <= limit)
                result = await session.execute(statement.values(tokens=LLMBudget.tokens + amount))
                if getattr(result, "rowcount", 0) != 1:
                    raise BudgetExceeded()
        self.budget_tokens += amount
        return amount

    async def finish(
        self,
        *,
        provider: ProviderId,
        model: str,
        reason: str,
        attempt: int,
        outcome: str,
        reserved: int,
        usage: Usage | None,
        elapsed_ms: int,
        ttft_ms: int | None,
    ) -> None:
        # Missing usage is unknown, so retain the reservation rather than inventing a bill.
        charged = usage.total_tokens if usage is not None else reserved
        price = self.price(provider, model)
        cost = price.cost(usage) if price is not None and usage is not None else None
        async with self.factory.begin() as session:
            for scope, _ in self.scopes:
                await session.execute(
                    update(LLMBudget)
                    .where(LLMBudget.scope == scope, LLMBudget.day == self.day)
                    .values(tokens=LLMBudget.tokens + charged - reserved)
                )
            session.add(
                LLMCall(
                    profile_id=self.profile_id,
                    request_id=self.request_id,
                    provider=provider,
                    model=model,
                    route_reason=reason,
                    attempt=attempt,
                    outcome=outcome,
                    prompt_tokens=usage.prompt_tokens if usage else None,
                    completion_tokens=usage.completion_tokens if usage else None,
                    cached_tokens=usage.cached_tokens if usage else None,
                    budget_tokens=charged,
                    cost_usd=cost,
                    elapsed_ms=elapsed_ms,
                    ttft_ms=ttft_ms,
                )
            )
        self.budget_tokens += charged - reserved
        self.calls += 1
        if usage is not None:
            self.input_tokens += usage.prompt_tokens
            self.output_tokens += usage.completion_tokens
            self.cached_tokens += usage.cached_tokens
        else:
            self.unknown_usage += 1
        if cost is not None:
            self.cost += cost
        else:
            self.unknown_cost += 1
        if ttft_ms is not None and self.ttft_ms is None:
            self.ttft_ms = ttft_ms
        identifier = f"{provider}/{model}"
        if identifier not in self.models:
            self.models.append(identifier)

    def summary(self, *, route: str, elapsed_ms: int, cache_hit: bool = False) -> dict[str, object]:
        return {
            "route": route,
            "models": self.models,
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "unknown_usage_calls": self.unknown_usage,
            "budget_tokens": self.budget_tokens,
            "cost_usd": str(self.cost) if not self.unknown_cost else None,
            "ttft_ms": self.ttft_ms,
            "elapsed_ms": elapsed_ms,
            "cache_hit": cache_hit,
        }


async def daily_summary(factory: async_sessionmaker[AsyncSession], profile_id: str) -> dict[str, object]:
    day = datetime.now(UTC).date().isoformat()
    async with factory() as session:
        rows = list(
            (
                await session.scalars(
                    select(LLMCall).where(
                        LLMCall.profile_id == profile_id, LLMCall.created_at >= datetime.fromisoformat(day)
                    )
                )
            ).all()
        )
        budget = await session.get(LLMBudget, (profile_id, day))
    elapsed = sorted(row.elapsed_ms for row in rows)
    ttft = sorted(row.ttft_ms for row in rows if row.ttft_ms is not None)
    known = [row.cost_usd for row in rows if row.cost_usd is not None]
    return {
        "day": day,
        "calls": len(rows),
        "input_tokens": sum(row.prompt_tokens or 0 for row in rows),
        "output_tokens": sum(row.completion_tokens or 0 for row in rows),
        "cached_tokens": sum(row.cached_tokens or 0 for row in rows),
        "budget_tokens": budget.tokens if budget else 0,
        "cost_usd": str(sum(known, Decimal(0))) if len(known) == len(rows) else None,
        "unknown_cost_calls": len(rows) - len(known),
        "p95_ms": elapsed[ceil(len(elapsed) * 0.95) - 1] if elapsed else None,
        "p95_ttft_ms": ttft[ceil(len(ttft) * 0.95) - 1] if ttft else None,
    }
