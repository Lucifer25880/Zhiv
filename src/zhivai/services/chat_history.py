"""数据库中的会话、问答及工具记录。"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from zhivai.core.exceptions import ZhivError
from zhivai.db.models import ChatConversation, ChatTurnRecord, utc_time
from zhivai.services.chat import ChatResult

ChatId = Annotated[str, StringConstraints(pattern=r"^[a-fA-F0-9-]{16,36}$")]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ConversationNotFound(ZhivError):
    code = "CONVERSATION_NOT_FOUND"
    message = "问答会话不存在"
    status_code = 404


class TurnConflict(ZhivError):
    code = "CHAT_TURN_CONFLICT"
    message = "该问答已提交或正在处理，请刷新历史"
    status_code = 409


class TurnView(BaseModel):
    id: str
    question: str
    status: Literal["pending", "completed", "failed", "cancelled"]
    result: ChatResult | None = None
    error: str | None = None
    source: str


class ConversationView(BaseModel):
    id: str
    title: str
    updated_at: datetime
    turns: list[TurnView]


class ImportedTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Question
    result: ChatResult | None = None
    error: Annotated[str, StringConstraints(max_length=2000)] | None = None


class ImportedConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: ChatId
    title: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    updated_at: datetime
    turns: list[ImportedTurn] = Field(max_length=500)


class ImportHistory(BaseModel):
    conversations: list[ImportedConversation] = Field(max_length=100)


def _turn_view(turn: ChatTurnRecord) -> TurnView:
    result = ChatResult.model_validate(turn.result) if turn.result is not None else None
    status: Literal["pending", "completed", "failed", "cancelled"] = "pending"
    error = turn.error
    if turn.status == "completed":
        status = "completed"
    elif turn.status == "failed":
        status = "failed"
    elif turn.status == "cancelled":
        status = "cancelled"
    elif turn.updated_at < utc_time() - timedelta(minutes=10):
        status = "failed"
        error = "请求未完成，请重新发送。"
    return TurnView(
        id=turn.id, question=turn.question, status=status, result=result, error=error, source=turn.source
    )


def _conversation_view(conversation: ChatConversation) -> ConversationView:
    return ConversationView(
        id=conversation.id,
        title=conversation.title,
        updated_at=conversation.updated_at.replace(tzinfo=UTC),
        turns=[_turn_view(turn) for turn in conversation.turns],
    )


class ChatHistory:
    def __init__(self, session: AsyncSession, owner: str) -> None:
        self.session = session
        self.owner = owner

    async def list_conversations(self) -> list[ConversationView]:
        query = (
            select(ChatConversation)
            .where(ChatConversation.owner == self.owner)
            .options(selectinload(ChatConversation.turns))
            .order_by(ChatConversation.updated_at.desc())
        )
        return [_conversation_view(row) for row in (await self.session.scalars(query)).all()]

    async def _conversation(self, conversation_id: str, *, lock: bool = False) -> ChatConversation | None:
        query = select(ChatConversation).where(
            ChatConversation.id == conversation_id, ChatConversation.owner == self.owner
        )
        if lock:
            query = query.with_for_update()
        return (await self.session.scalars(query)).one_or_none()

    async def create(self, conversation_id: str) -> None:
        if await self._conversation(conversation_id) is not None:
            return
        self.session.add(ChatConversation(id=conversation_id, owner=self.owner, title="新问答"))
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            if await self._conversation(conversation_id) is None:
                raise ConversationNotFound() from exc

    async def remove(self, conversation_id: str) -> None:
        conversation = await self._conversation(conversation_id, lock=True)
        if conversation is None:
            raise ConversationNotFound()
        pending = await self.session.scalar(
            select(ChatTurnRecord.id)
            .where(
                ChatTurnRecord.conversation_id == conversation_id,
                ChatTurnRecord.status == "pending",
                ChatTurnRecord.updated_at >= utc_time() - timedelta(minutes=10),
            )
            .limit(1)
        )
        if pending is not None:
            raise TurnConflict("请等待当前回答完成后再删除。")
        # Explicitly clear child records on SQLite connections without foreign-key enforcement.
        await self.session.execute(
            delete(ChatTurnRecord).where(ChatTurnRecord.conversation_id == conversation_id)
        )
        await self.session.delete(conversation)
        await self.session.commit()

    async def begin(self, conversation_id: str, turn_id: str, question: str) -> ChatResult | None:
        conversation = await self._conversation(conversation_id, lock=True)
        if conversation is None:
            raise ConversationNotFound()
        existing = await self.session.get(ChatTurnRecord, turn_id)
        if existing is not None:
            if (
                existing.conversation_id == conversation_id
                and existing.question == question
                and existing.status == "completed"
                and existing.result
            ):
                return ChatResult.model_validate(existing.result)
            raise TurnConflict()
        if conversation.title == "新问答":
            conversation.title = question[:80]
        conversation.updated_at = utc_time()
        position = await self.session.scalar(
            select(func.max(ChatTurnRecord.position)).where(ChatTurnRecord.conversation_id == conversation_id)
        )
        self.session.add(
            ChatTurnRecord(
                id=turn_id,
                conversation_id=conversation_id,
                position=(position or 0) + 1,
                question=question,
                status="pending",
                source="server",
            )
        )
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise TurnConflict() from exc
        return None

    async def finish(
        self,
        conversation_id: str,
        turn_id: str,
        result: ChatResult | None,
        error: str | None = None,
        *,
        cancelled: bool = False,
    ) -> None:
        conversation = await self._conversation(conversation_id)
        turn = await self.session.get(ChatTurnRecord, turn_id)
        if conversation is None or turn is None or turn.conversation_id != conversation_id:
            raise ConversationNotFound()
        if turn.status != "pending":
            return
        turn.result = result.model_dump(mode="json") if result is not None else None
        turn.status = (
            "cancelled" if cancelled else "completed" if result is not None and error is None else "failed"
        )
        turn.error = error
        conversation.updated_at = utc_time()
        await self.session.commit()

    async def import_history(self, items: list[ImportedConversation]) -> None:
        try:
            for item in items:
                if await self._conversation(item.id) is not None:
                    continue
                updated = item.updated_at.astimezone(UTC).replace(tzinfo=None)
                conversation = ChatConversation(
                    id=item.id, owner=self.owner, title=item.title, created_at=updated, updated_at=updated
                )
                self.session.add(conversation)
                await self.session.flush()
                for position, turn in enumerate(item.turns):
                    self.session.add(
                        ChatTurnRecord(
                            id=uuid5(NAMESPACE_URL, f"{item.id}:{position}").hex,
                            conversation_id=item.id,
                            position=position + 1,
                            question=turn.question,
                            status="completed" if turn.result else "failed",
                            result=turn.result.model_dump(mode="json") if turn.result else None,
                            error=(turn.error or "旧版回答未完成。") if turn.result is None else None,
                            source="browser_import",
                            created_at=updated,
                            updated_at=updated,
                        )
                    )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise TurnConflict() from exc
