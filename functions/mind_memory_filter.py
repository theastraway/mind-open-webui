"""
title: MIND Memory Filter
author: MIND (Astra AI)
author_url: https://m-i-n-d.ai
git_url: https://github.com/theastraway/mind-open-webui
description: Automatic long-term memory. Before each turn, recalls what MIND (m-i-n-d.ai) knows about the user's message and adds it to the system prompt within a token budget. Optionally saves each turn back to MIND.
required_open_webui_version: 0.6.0
requirements: httpx
version: 0.1.0
licence: MIT
"""

import re
from typing import Any, Awaitable, Callable, Optional

import httpx
from pydantic import BaseModel, Field

DEFAULT_BASE_URL = "https://m-i-n-d.ai/developer/v1"
BLOCK_START = "<mind_memory>"
BLOCK_END = "</mind_memory>"
_BLOCK_RE = re.compile(re.escape(BLOCK_START) + r".*?" + re.escape(BLOCK_END), re.S)
EmitFn = Optional[Callable[[dict], Awaitable[Any]]]


def _text_of(content: Any) -> str:
    """Message content may be a string or a list of OpenAI-style parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


def _last(messages: list, role: str) -> str:
    for m in reversed(messages or []):
        if m.get("role") == role:
            return _text_of(m.get("content")).strip()
    return ""


def _trim(text: str, max_tokens: int) -> str:
    """Rough budget: ~4 characters per token. Cut on a line boundary when possible."""
    limit = max(0, int(max_tokens)) * 4
    if len(text) <= limit:
        return text
    cut = text[:limit]
    nl = cut.rfind("\n")
    if nl > limit * 0.6:
        cut = cut[:nl]
    return cut.rstrip() + "\n[...trimmed to token budget]"


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Filter order. Lower runs first.")
        MIND_API_KEY: str = Field(
            default="",
            description="MIND API key (starts with mind_). Users can override it in their UserValves.",
        )
        MIND_BASE_URL: str = Field(default=DEFAULT_BASE_URL, description="MIND REST base URL.")
        RECALL_TOKEN_BUDGET: int = Field(
            default=1500,
            description="Most MIND context (approx. tokens) injected into the system prompt per turn.",
        )
        MIN_MESSAGE_CHARS: int = Field(
            default=8, description="Skip recall for very short messages like 'ok' or 'thanks'."
        )
        SAVE_TURNS: bool = Field(
            default=False,
            description="Save each user/assistant turn to MIND as a private entry (outlet).",
        )
        SAVE_MAX_CHARS: int = Field(
            default=2000, description="Longest turn text saved when SAVE_TURNS is on."
        )
        TIMEOUT_SECONDS: float = Field(
            default=30.0, description="HTTP timeout. On timeout the chat continues without memory."
        )
        SOURCE_TAG: str = Field(default="open-webui", description="Tag on saved turns.")

    class UserValves(BaseModel):
        MIND_API_KEY: str = Field(
            default="", description="Your own MIND API key. Empty = use the admin's key."
        )
        ENABLED: bool = Field(default=True, description="Use MIND memory in my chats.")
        SAVE_TURNS: Optional[bool] = Field(
            default=None, description="Override the admin SAVE_TURNS setting for me."
        )

    def __init__(self):
        self.valves = self.Valves()

    # ---------- helpers ----------

    @staticmethod
    def _uv(user: Optional[dict], name: str, default: Any = None) -> Any:
        uv = (user or {}).get("valves")
        if uv is None:
            return default
        if isinstance(uv, dict):
            return uv.get(name, default)
        return getattr(uv, name, default)

    def _key(self, user: Optional[dict]) -> str:
        return (self._uv(user, "MIND_API_KEY", "") or self.valves.MIND_API_KEY or "").strip()

    async def _post(self, key: str, path: str, payload: dict) -> dict:
        base = (self.valves.MIND_BASE_URL or DEFAULT_BASE_URL).rstrip("/")
        async with httpx.AsyncClient(timeout=self.valves.TIMEOUT_SECONDS) as client:
            resp = await client.post(
                f"{base}{path}",
                json=payload,
                headers={"X-API-Key": key, "Accept": "application/json"},
            )
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    @staticmethod
    async def _status(emit: EmitFn, text: str, done: bool = True) -> None:
        if emit:
            try:
                await emit({"type": "status", "data": {"description": text, "done": done}})
            except Exception:  # noqa: BLE001 - status is cosmetic
                pass

    @staticmethod
    def _inject(body: dict, block: str) -> None:
        """Idempotent: replace an earlier MIND block, otherwise append to / create the system message."""
        messages = body.setdefault("messages", [])
        for m in messages:
            if m.get("role") == "system" and isinstance(m.get("content"), str):
                cleaned = _BLOCK_RE.sub("", m["content"]).rstrip()
                m["content"] = f"{cleaned}\n\n{block}" if cleaned else block
                return
        messages.insert(0, {"role": "system", "content": block})

    # ---------- hooks ----------

    async def inlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __event_emitter__: EmitFn = None,
    ) -> dict:
        try:
            if self._uv(__user__, "ENABLED", True) is False:
                return body
            key = self._key(__user__)
            if not key:
                return body
            query = _last(body.get("messages", []), "user")
            if len(query) < self.valves.MIN_MESSAGE_CHARS:
                return body
            budget = max(200, int(self.valves.RECALL_TOKEN_BUDGET))
            await self._status(__event_emitter__, "Recalling from MIND", done=False)
            data = await self._post(
                key,
                "/query",
                {
                    "query": query,
                    "retrieve_only": True,
                    # The API floor is 1000; we trim locally to the real budget.
                    "max_context_tokens": max(1000, min(30000, budget)),
                },
            )
            text = (data.get("response") or "").strip()
            if not text or data.get("empty"):
                await self._status(__event_emitter__, "No MIND memory for this message")
                return body
            block = (
                f"{BLOCK_START}\n"
                "Long-term memory retrieved from the user's MIND knowledge graph for this message. "
                "Use it when relevant, prefer newer dated facts, and do not invent anything it does not say.\n\n"
                f"{_trim(text, budget)}\n{BLOCK_END}"
            )
            self._inject(body, block)
            await self._status(__event_emitter__, "MIND memory added")
        except Exception as e:  # noqa: BLE001 - never break the chat over memory
            print(f"[mind-memory-filter] inlet skipped: {type(e).__name__}: {e}")
            reason = "timed out" if isinstance(e, httpx.TimeoutException) else "unavailable"
            await self._status(__event_emitter__, f"MIND memory {reason}, continuing without it")
        return body

    async def outlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __event_emitter__: EmitFn = None,
    ) -> dict:
        try:
            save = self._uv(__user__, "SAVE_TURNS", None)
            if save is None:
                save = self.valves.SAVE_TURNS
            if not save or self._uv(__user__, "ENABLED", True) is False:
                return body
            key = self._key(__user__)
            if not key:
                return body
            messages = body.get("messages", [])
            user_text = _last(messages, "user")
            reply = _last(messages, "assistant")
            if not user_text or not reply:
                return body
            n = max(200, int(self.valves.SAVE_MAX_CHARS))
            half = n // 2
            title = re.sub(r"\s+", " ", user_text)[:80].strip()
            content = f"User asked: {user_text[:half]}\n\nAssistant answered: {reply[:half]}"
            await self._post(
                key,
                "/entries",
                {
                    "title": f"Open WebUI chat - {title}",
                    "content": content,
                    "tags": [self.valves.SOURCE_TAG, "chat-turn"],
                },
            )
            await self._status(__event_emitter__, "Turn saved to MIND")
        except Exception as e:  # noqa: BLE001
            print(f"[mind-memory-filter] outlet skipped: {type(e).__name__}: {e}")
        return body
