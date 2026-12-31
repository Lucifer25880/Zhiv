"""Bind tool proposals and audit events to the authenticated request."""

import asyncio
import json
from collections.abc import Callable, Sequence

from zhivai.core.exceptions import ZhivError
from zhivai.security.approvals import ApprovalStore, ApprovalView
from zhivai.security.guard import sanitize_data, scan
from zhivai.security.policies import WRITE_TOOLS, ToolPolicy


class WriteIntentRequired(ZhivError):
    code = "WRITE_INTENT_REQUIRED"
    message = "当前问题未明确授权此设备操作。"
    status_code = 403


class ToolGuard:
    def __init__(
        self,
        store: ApprovalStore,
        policy: ToolPolicy,
        authorize: Callable[[], None],
        conversation: str | None,
        turn: str | None,
        secrets: Sequence[str] = (),
    ) -> None:
        self.store, self.policy, self.authorize = store, policy, authorize
        self.conversation, self.turn, self.secrets = conversation, turn, secrets
        self.lock = asyncio.Lock()
        self.proposed = False
        self.suspicious_data = False

    def advertised(self, name: str) -> bool:
        if name == "control_device":
            return bool(self.policy.actions & {"start", "stop"})
        if name == "configure_gateway_device":
            return "configure" in self.policy.actions
        return True

    async def before(self, name: str, args: dict[str, object]) -> ApprovalView | None:
        if name not in WRITE_TOOLS:
            return None
        if self.suspicious_data or not self.policy.permits(name, args):
            raise WriteIntentRequired()
        self.authorize()
        async with self.lock:
            if self.proposed:
                raise WriteIntentRequired("每轮只提交一个设备控制操作。")
            approval = await self.store.propose(name, args, self.conversation, self.turn)
            self.proposed = True
            return approval

    async def sanitize(self, name: str, data: dict[str, object]) -> object:
        signals = scan(json.dumps(data, ensure_ascii=False))
        if signals:
            self.suspicious_data = True
            await self.store.audit("untrusted_content_signal", {"signals": list(signals)}, name)
        return sanitize_data(data, self.secrets)

    async def record(self, name: str, args: dict[str, object], outcome: str) -> None:
        await self.store.audit(
            "tool_call", {"arguments": sanitize_data(args, self.secrets), "outcome": outcome}, name
        )
