"""OneBot v11 WebSocket client and message parser (private-DM-only outgoing)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection

logger = logging.getLogger(__name__)

CQ_PATTERN = re.compile(r"\[CQ:([a-zA-Z0-9_]+)(?:,([^\]]*))?\]")


@dataclass(slots=True)
class ParsedMessage:
    """Normalized representation of an incoming OneBot v11 message event."""

    message_id: str
    post_type: str
    message_type: str
    group_id: int | None
    user_id: int
    raw_text: str
    at_targets: list[str] = field(default_factory=list)
    reply_message_id: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)
    timestamp: int = 0


def parse_onebot_event(payload: dict[str, Any]) -> ParsedMessage | None:
    """Parse an OneBot v11 event dict into ParsedMessage, or return None if not a message."""
    if payload.get("post_type") != "message":
        return None

    message_type = str(payload.get("message_type", ""))
    if message_type not in {"group", "private"}:
        return None

    user_id = int(payload.get("user_id", 0))
    if user_id <= 0:
        return None

    group_id = int(payload["group_id"]) if payload.get("group_id") is not None else None
    message_id = str(payload.get("message_id", ""))
    timestamp = int(payload.get("time", 0))

    raw_msg = payload.get("message")
    text_parts: list[str] = []
    at_targets: list[str] = []
    reply_message_id: str | None = None
    attachments: list[dict[str, Any]] = []

    if isinstance(raw_msg, list):
        for seg in raw_msg:
            if not isinstance(seg, dict):
                continue
            seg_type = seg.get("type")
            data = seg.get("data") or {}
            if seg_type == "text":
                text_parts.append(str(data.get("text", "")))
            elif seg_type == "at":
                qq_val = str(data.get("qq", ""))
                if qq_val:
                    at_targets.append(qq_val)
                    text_parts.append(f"@{qq_val} ")
            elif seg_type == "reply":
                reply_message_id = str(data.get("id", "")) or None
            elif seg_type in {"image", "file", "record", "video"}:
                attachments.append({"type": seg_type, "data": data})
                label = data.get("name") or data.get("file") or seg_type
                text_parts.append(f"[{seg_type}:{label}]")
    else:
        raw_str = str(raw_msg or payload.get("raw_message") or "")
        pos = 0
        for match in CQ_PATTERN.finditer(raw_str):
            if match.start() > pos:
                text_parts.append(raw_str[pos : match.start()])
            cq_type = match.group(1)
            params_str = match.group(2) or ""
            params = _parse_cq_params(params_str)
            if cq_type == "at":
                qq_val = params.get("qq", "")
                if qq_val:
                    at_targets.append(qq_val)
                    text_parts.append(f"@{qq_val} ")
            elif cq_type == "reply":
                reply_message_id = params.get("id") or None
            elif cq_type in {"image", "file", "record", "video"}:
                attachments.append({"type": cq_type, "data": params})
                label = params.get("name") or params.get("file") or cq_type
                text_parts.append(f"[{cq_type}:{label}]")
            pos = match.end()
        if pos < len(raw_str):
            text_parts.append(raw_str[pos:])

    cleaned_text = "".join(text_parts).strip()
    return ParsedMessage(
        message_id=message_id,
        post_type="message",
        message_type=message_type,
        group_id=group_id,
        user_id=user_id,
        raw_text=cleaned_text,
        at_targets=at_targets,
        reply_message_id=reply_message_id,
        attachments=attachments,
        timestamp=timestamp,
    )


def _parse_cq_params(params_str: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in params_str.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def split_message(text: str, max_len: int = 1800) -> list[str]:
    """Split long text into chunks <= max_len, preferring newline boundaries."""
    stripped = text.strip()
    if not stripped:
        return []
    if len(stripped) <= max_len:
        return [stripped]

    chunks: list[str] = []
    remaining = stripped
    while len(remaining) > max_len:
        split_at = remaining.rfind("\n", 0, max_len)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, max_len)
        if split_at <= 0:
            split_at = max_len
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


class OneBotClient:
    """Async OneBot v11 WebSocket client with auto-reconnect and private-message sending."""

    def __init__(
        self,
        ws_url: str,
        access_token: str = "",
        on_message: Callable[[ParsedMessage], Awaitable[None]] | None = None,
    ) -> None:
        self.ws_url = ws_url
        self.access_token = access_token
        self.on_message = on_message
        self._ws: ClientConnection | None = None
        self._stop_event = asyncio.Event()
        self._send_lock = asyncio.Lock()

    async def run_forever(self) -> None:
        """Connect to OneBot WS and dispatch incoming message events with backoff."""
        backoff = 1
        while not self._stop_event.is_set():
            headers: dict[str, str] = {}
            if self.access_token:
                headers["Authorization"] = f"Bearer {self.access_token}"

            try:
                logger.info("Connecting to OneBot WebSocket: %s", self.ws_url)
                async with websockets.connect(
                    self.ws_url,
                    additional_headers=headers or None,
                    ping_interval=30,
                    ping_timeout=10,
                ) as ws:
                    self._ws = ws
                    backoff = 1
                    logger.info("Connected to OneBot WebSocket")
                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        await self._handle_raw_frame(raw)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("OneBot WebSocket disconnected: %s (retry in %ss)", exc, backoff)
            finally:
                self._ws = None

            if not self._stop_event.is_set():
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def close(self) -> None:
        """Signal the client loop to stop and close any active socket."""
        self._stop_event.set()
        if self._ws is not None:
            await self._ws.close()

    async def send_private_msg(self, user_id: int, text: str) -> None:
        """Send a private message (chunked if long) to the specified QQ user."""
        chunks = split_message(text)
        if not chunks:
            return
        for chunk in chunks:
            payload = {
                "action": "send_private_msg",
                "params": {
                    "user_id": user_id,
                    "message": chunk,
                },
                "echo": str(uuid.uuid4()),
            }
            await self._send_json(payload)

    async def _send_json(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            if self._ws is None:
                raise RuntimeError("OneBot WebSocket is not connected")
            await self._ws.send(json.dumps(payload, ensure_ascii=False))

    async def _handle_raw_frame(self, raw: str | bytes) -> None:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.debug("Ignored non-JSON OneBot frame")
            return

        if not isinstance(data, dict):
            return

        # Ignore API echo responses and meta/heartbeat events
        if "echo" in data and "post_type" not in data:
            return

        parsed = parse_onebot_event(data)
        if parsed is None or self.on_message is None:
            return

        try:
            await self.on_message(parsed)
        except Exception:
            logger.exception("Unhandled error in on_message callback")
