"""设备、工单和标签的持久化模型。"""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utc_time() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=utc_time)


class Device(TimestampMixin, Base):
    __tablename__ = "device"
    __table_args__ = (
        UniqueConstraint("code"),
        Index("ix_device_workshop_status", "workshop", "status"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(64))
    workshop: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), server_default="offline")
    source: Mapped[str] = mapped_column(String(16), server_default="manual")
    source_ref: Mapped[str | None] = mapped_column(String(255))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    work_orders: Mapped[list["WorkOrder"]] = relationship(back_populates="device", lazy="raise")
    tags: Mapped[list["Tag"]] = relationship(secondary="device_tag", back_populates="devices", lazy="raise")


class WorkOrder(TimestampMixin, Base):
    __tablename__ = "work_order"
    __table_args__ = (Index("ix_work_order_state_created_at", "state", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id"), index=True)
    title: Mapped[str] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(String(16), server_default="open")
    device: Mapped[Device] = relationship(back_populates="work_orders", lazy="raise")


class Tag(Base):
    __tablename__ = "tag"
    __table_args__ = (UniqueConstraint("name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    devices: Mapped[list[Device]] = relationship(secondary="device_tag", back_populates="tags", lazy="raise")


class DeviceTag(Base):
    __tablename__ = "device_tag"

    device_id: Mapped[int] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class ChatConversation(TimestampMixin, Base):
    __tablename__ = "chat_conversation"
    __table_args__ = (Index("ix_chat_conversation_owner_updated_at", "owner", "updated_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(80), default="新问答")
    turns: Mapped[list["ChatTurnRecord"]] = relationship(
        back_populates="conversation", lazy="raise", order_by="ChatTurnRecord.position"
    )


class ChatTurnRecord(TimestampMixin, Base):
    __tablename__ = "chat_turn"
    __table_args__ = (
        Index("ix_chat_turn_conversation_created_at", "conversation_id", "created_at"),
        UniqueConstraint("conversation_id", "position", name="uq_chat_turn_conversation_position"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("chat_conversation.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column()
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(24), default="server")
    conversation: Mapped[ChatConversation] = relationship(back_populates="turns", lazy="raise")


class ModelConfiguration(Base):
    __tablename__ = "model_configuration"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    api_key: Mapped[str] = mapped_column(String(512))
    chat_model: Mapped[str] = mapped_column(String(160))
    provider: Mapped[str] = mapped_column(String(24), default="bailian", server_default="bailian")
    embedding_api_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    embedding_model: Mapped[str] = mapped_column(
        String(160), default="text-embedding-v4", server_default="text-embedding-v4"
    )
    routing: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    fast_api_key: Mapped[str | None] = mapped_column(String(512), nullable=True)


class LLMCall(Base):
    __tablename__ = "llm_call"
    __table_args__ = (Index("ix_llm_call_profile_created_at", "profile_id", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(24))
    model: Mapped[str] = mapped_column(String(160))
    route_reason: Mapped[str] = mapped_column(String(48))
    attempt: Mapped[int] = mapped_column()
    outcome: Mapped[str] = mapped_column(String(32))
    prompt_tokens: Mapped[int | None] = mapped_column()
    completion_tokens: Mapped[int | None] = mapped_column()
    cached_tokens: Mapped[int | None] = mapped_column()
    budget_tokens: Mapped[int] = mapped_column()
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 10))
    elapsed_ms: Mapped[int] = mapped_column()
    ttft_ms: Mapped[int | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_time)


class LLMBudget(Base):
    __tablename__ = "llm_budget"
    scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    tokens: Mapped[int] = mapped_column(default=0)


class ToolApproval(Base):
    __tablename__ = "tool_approval"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36))
    turn_id: Mapped[str | None] = mapped_column(String(36))
    tool_name: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict[str, object]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    result: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_time)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class SecurityEvent(Base):
    __tablename__ = "security_event"
    __table_args__ = (Index("ix_security_event_actor_created_at", "actor", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str] = mapped_column(String(64))
    event: Mapped[str] = mapped_column(String(40))
    tool_name: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, object]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_time)


class DeviceTelemetry(Base):
    __tablename__ = "device_telemetry"

    device_id: Mapped[int] = mapped_column(ForeignKey("device.id", ondelete="CASCADE"), primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    samples: Mapped[int] = mapped_column()
    metrics: Mapped[dict[str, dict[str, float]]] = mapped_column(JSON)
