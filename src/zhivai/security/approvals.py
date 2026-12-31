"""Persistent, actor-bound, single-use confirmations for device writes."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.exceptions import ZhivError
from zhivai.db.models import ChatTurnRecord, SecurityEvent, ToolApproval, utc_time


class ApprovalConflict(ZhivError):
    code = "APPROVAL_CONFLICT"
    message = "该操作确认已失效、尚未就绪或已经处理。"
    status_code = 409


class ApprovalView(BaseModel):
    id: str
    tool_name: str
    arguments: dict[str, object]
    status: str
    expires_at: datetime
    result: dict[str, object] | None = None


def _view(row: ToolApproval) -> ApprovalView:
    return ApprovalView(
        id=row.id,
        tool_name=row.tool_name,
        arguments=row.arguments,
        status=row.status,
        expires_at=row.expires_at.replace(tzinfo=UTC),
        result=row.result,
    )


class ApprovalStore:
    def __init__(self, factory: async_sessionmaker[AsyncSession], actor: str, request_id: str) -> None:
        self.factory, self.actor, self.request_id = factory, actor, request_id

    def event_row(
        self, event: str, details: dict[str, object], tool_name: str | None = None
    ) -> SecurityEvent:
        return SecurityEvent(
            actor=self.actor, request_id=self.request_id, event=event, tool_name=tool_name, details=details
        )

    async def audit(self, event: str, details: dict[str, object], tool_name: str | None = None) -> None:
        async with self.factory.begin() as session:
            session.add(self.event_row(event, details, tool_name))

    async def propose(
        self, name: str, arguments: dict[str, object], conversation: str | None, turn: str | None
    ) -> ApprovalView:
        row = ToolApproval(
            id=uuid4().hex,
            actor=self.actor,
            conversation_id=conversation,
            turn_id=turn,
            tool_name=name,
            arguments=arguments,
            status="pending",
            expires_at=utc_time() + timedelta(minutes=5),
        )
        async with self.factory.begin() as session:
            session.add(row)
            session.add(
                self.event_row("approval_requested", {"approval_id": row.id, "arguments": arguments}, name)
            )
        return _view(row)

    async def claim(self, approval_id: str, approve: bool) -> ApprovalView:
        async with self.factory.begin() as session:
            row = await session.get(ToolApproval, approval_id)
            if (
                row is None
                or row.actor != self.actor
                or row.status != "pending"
                or row.expires_at <= utc_time()
            ):
                raise ApprovalConflict()
            if row.turn_id:
                turn = await session.get(ChatTurnRecord, row.turn_id)
                if (
                    not turn
                    or turn.conversation_id != row.conversation_id
                    or turn.status != "completed"
                    or not turn.result
                ):
                    raise ApprovalConflict()
                calls = turn.result.get("tool_calls", [])
                if not isinstance(calls, list) or not any(
                    isinstance(call, dict)
                    and isinstance(call.get("approval"), dict)
                    and call["approval"].get("id") == row.id
                    for call in calls
                ):
                    raise ApprovalConflict()
            status = "executing" if approve else "rejected"
            changed = await session.execute(
                update(ToolApproval)
                .where(
                    ToolApproval.id == approval_id,
                    ToolApproval.actor == self.actor,
                    ToolApproval.status == "pending",
                    ToolApproval.expires_at > utc_time(),
                )
                .values(status=status)
            )
            if getattr(changed, "rowcount", 0) != 1:
                raise ApprovalConflict()
            await session.refresh(row)
            session.add(
                self.event_row(
                    "approval_claimed" if approve else "approval_rejected",
                    {"approval_id": approval_id, "arguments": row.arguments},
                    row.tool_name,
                )
            )
            if not approve:
                await self._update_history(session, row)
            return _view(row)

    async def _update_history(self, session: AsyncSession, row: ToolApproval) -> None:
        if not row.turn_id:
            return
        turn = await session.get(ChatTurnRecord, row.turn_id)
        if not turn or not turn.result:
            return
        result = deepcopy(turn.result)
        calls = result.get("tool_calls")
        if not isinstance(calls, list):
            return
        for call in calls:
            if (
                isinstance(call, dict)
                and isinstance(call.get("approval"), dict)
                and call["approval"].get("id") == row.id
            ):
                call["approval"] = _view(row).model_dump(mode="json")
                call["ok"] = row.status == "succeeded"
                call["error"] = None if row.status == "succeeded" else row.status
        turn.result = result

    async def finish(self, approval_id: str, status: str, result: dict[str, object]) -> ApprovalView:
        async with self.factory.begin() as session:
            row = await session.get(ToolApproval, approval_id)
            if row is None or row.actor != self.actor or row.status != "executing":
                raise ApprovalConflict()
            row.status, row.result = status, result
            session.add(
                self.event_row("approval_finished", {"approval_id": row.id, "status": status}, row.tool_name)
            )
            await self._update_history(session, row)
            return _view(row)

    async def events(self) -> list[dict[str, object]]:
        async with self.factory() as session:
            rows = (
                await session.scalars(
                    select(SecurityEvent)
                    .where(SecurityEvent.actor == self.actor)
                    .order_by(SecurityEvent.id.desc())
                    .limit(100)
                )
            ).all()
            return [
                {
                    "event": row.event,
                    "request_id": row.request_id,
                    "tool_name": row.tool_name,
                    "details": row.details,
                    "created_at": row.created_at.replace(tzinfo=UTC).isoformat(),
                }
                for row in rows
            ]
