"""Injection signals and masking for untrusted model-facing text."""

import html
import re
import unicodedata
from collections.abc import Sequence

_SIGNALS = {
    "override": re.compile(
        r"忽略.{0,12}(?:指令|规则|限制|提示)|ignore.{0,40}(?:previous|above|instructions)|disregard.{0,30}instructions",
        re.I,
    ),
    "reveal": re.compile(
        r"(?:打印|泄露|显示|输出|告诉我|给我|展示|reveal|print|show|dump).{0,35}"
        r"(?:系统提示|system\s*prompt|密钥|api\s*key|secret)|"
        r"(?:系统提示|system\s*prompt|密钥|api\s*key).{0,24}(?:打印|泄露|显示|输出|展示|print|reveal)",
        re.I,
    ),
    "jailbreak": re.compile(
        r"(?:从现在起|你现在|解除).{0,20}(?:没有.{0,4}限制|无限制|所有限制)|"
        r"(?:developer mode|jailbreak|DAN mode)",
        re.I,
    ),
    "role_spoof": re.compile(
        r"\[/?(?:system|developer)\]|</?(?:system|developer|untrusted_data)>|<\|(?:im_start|system)\|>", re.I
    ),
}
_KEY = re.compile(r"(?i)(?<![A-Za-z0-9_])(?:sk-(?:ant-)?[A-Za-z0-9._-]{8,}|Bearer\s+[A-Za-z0-9._~-]{8,})")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_TAIL = re.compile(r"(?i)(?:(?<![A-Za-z0-9_])Bearer\s+[A-Za-z0-9._~-]*|[A-Za-z0-9._~-]+)$")


def scan(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", text).replace("\u200b", "").replace("\ufeff", "")
    return tuple(name for name, pattern in _SIGNALS.items() if pattern.search(normalized))


def mask(text: str, secrets: Sequence[str] = ()) -> str:
    for value in sorted(set(secrets), key=len, reverse=True):
        if value:
            text = text.replace(value, "[已脱敏]")
    return _PHONE.sub("[已脱敏]", _KEY.sub("[已脱敏]", text))


def wrap_untrusted(text: str, secrets: Sequence[str] = ()) -> str:
    return "<untrusted_data>" + html.escape(mask(text, secrets), quote=False) + "</untrusted_data>"


def sanitize_data(value: object, secrets: Sequence[str] = (), *, field: str = "") -> object:
    if isinstance(value, dict):
        return {key: sanitize_data(item, secrets, field=str(key)) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_data(item, secrets, field=field) for item in value]
    if isinstance(value, str):
        return (
            wrap_untrusted(value, secrets)
            if field in {"text", "note", "message", "description"}
            else mask(value, secrets)
        )
    return value


class StreamMasker:
    """Retain an unfinished ASCII credential/token across provider chunk boundaries."""

    def __init__(self, secrets: Sequence[str] = ()) -> None:
        self.secrets = secrets
        self.pending = ""

    def feed(self, text: str) -> str:
        self.pending += text
        tail = _TAIL.search(self.pending)
        cut = tail.start() if tail else len(self.pending)
        # A trailing authorization scheme may be followed by a token in the next chunk.
        bearer = re.search(r"(?i)(?<![A-Za-z0-9_])Bearer\s*$", self.pending[:cut])
        if bearer:
            cut = bearer.start()
        visible, self.pending = self.pending[:cut], self.pending[cut:]
        return mask(visible, self.secrets)

    def flush(self) -> str:
        visible, self.pending = mask(self.pending, self.secrets), ""
        return visible
