"""
title: MIND Memory
author: MIND (Astra AI)
author_url: https://m-i-n-d.ai
git_url: https://github.com/theastraway/mind-open-webui
description: Long-term memory for Open WebUI models. Recall facts, save new ones and load your MIND context (m-i-n-d.ai knowledge graph).
required_open_webui_version: 0.6.0
requirements: httpx
version: 0.1.0
licence: MIT
"""

from typing import Any, Awaitable, Callable, Optional

import httpx
from pydantic import BaseModel, Field

DEFAULT_BASE_URL = "https://m-i-n-d.ai/developer/v1"
EmitFn = Optional[Callable[[dict], Awaitable[Any]]]


class Tools:
    class Valves(BaseModel):
        MIND_API_KEY: str = Field(
            default="",
            description="MIND API key (starts with mind_). Create one at m-i-n-d.ai > Settings > Developer > API Keys. Users can override it in their own UserValves.",
        )
        MIND_BASE_URL: str = Field(
            default=DEFAULT_BASE_URL, description="MIND REST base URL."
        )
        RECALL_MAX_TOKENS: int = Field(
            default=4000,
            description="Most retrieved context mind_recall returns (1000-30000 tokens).",
        )
        TIMEOUT_SECONDS: float = Field(default=30.0, description="HTTP timeout.")
        SOURCE_TAG: str = Field(
            default="open-webui", description="Tag added to everything saved."
        )

    class UserValves(BaseModel):
        MIND_API_KEY: str = Field(
            default="",
            description="Your own MIND API key. Leave empty to use the admin's key.",
        )

    def __init__(self):
        self.valves = self.Valves()

    # ---------- helpers (underscore = hidden from the model) ----------

    def _key(self, user: Optional[dict]) -> str:
        uv = (user or {}).get("valves")
        user_key = getattr(uv, "MIND_API_KEY", "") if uv is not None else ""
        if not user_key and isinstance(uv, dict):
            user_key = uv.get("MIND_API_KEY", "")
        return (user_key or self.valves.MIND_API_KEY or "").strip()

    async def _call(
        self, user: Optional[dict], method: str, path: str, **kwargs
    ) -> Any:
        key = self._key(user)
        if not key:
            raise RuntimeError(
                "MIND is not configured: set MIND_API_KEY in this tool's Valves or your UserValves."
            )
        base = (self.valves.MIND_BASE_URL or DEFAULT_BASE_URL).rstrip("/")
        async with httpx.AsyncClient(timeout=self.valves.TIMEOUT_SECONDS) as client:
            resp = await client.request(
                method,
                f"{base}{path}",
                headers={"X-API-Key": key, "Accept": "application/json"},
                **kwargs,
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"MIND {method} {path} -> HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json() if resp.content else {}

    @staticmethod
    async def _status(emit: EmitFn, text: str, done: bool = False) -> None:
        if emit:
            await emit({"type": "status", "data": {"description": text, "done": done}})

    # ---------- tools ----------

    async def mind_recall(
        self,
        query: str,
        __user__: Optional[dict] = None,
        __event_emitter__: EmitFn = None,
    ) -> str:
        """
        Search the user's long-term MIND memory (knowledge graph of their people, projects, decisions, preferences and history). Call this before answering anything about the user's own world, and before saying something is unknown.

        :param query: A specific, full-sentence question naming what you expect to find, e.g. "What seat does the user prefer on flights?"
        """
        await self._status(__event_emitter__, "Searching MIND memory")
        try:
            budget = max(1000, min(30000, int(self.valves.RECALL_MAX_TOKENS)))
            data = await self._call(
                __user__,
                "POST",
                "/query",
                json={"query": query, "retrieve_only": True, "max_context_tokens": budget},
            )
            text = (data.get("response") or "").strip()
            if not text or data.get("empty"):
                # Brand-new memories can take a few minutes to index; fall back to entry search.
                hits = await self._call(
                    __user__, "GET", "/entries/search", params={"q": query, "limit": 5}
                )
                rows = [
                    f"- {e.get('title') or ''}: {e.get('content') or ''}".strip()
                    for e in (hits.get("entries") or [])
                ]
                text = "\n".join(rows)
            await self._status(__event_emitter__, "MIND memory searched", True)
            return text or "MIND returned nothing for that query. Try different wording before concluding it is unknown."
        except Exception as e:  # noqa: BLE001 - tools must return text, not raise
            await self._status(__event_emitter__, "MIND recall failed", True)
            return f"MIND recall error: {e}"

    async def mind_remember(
        self,
        content: str,
        title: str = "",
        __user__: Optional[dict] = None,
        __event_emitter__: EmitFn = None,
    ) -> str:
        """
        Save a durable fact, preference, decision or outcome to the user's private MIND memory so future chats (in any app or agent) can recall it. Only save things worth remembering; state the fact in plain words with names and dates.

        :param content: The fact to remember, written so it can be found later, e.g. "Anna prefers window seats on flights (said 2026-12-10)."
        :param title: Optional short natural-language title.
        """
        await self._status(__event_emitter__, "Saving to MIND")
        try:
            payload: dict = {"content": content, "tags": [self.valves.SOURCE_TAG]}
            if title:
                payload["title"] = title
            data = await self._call(__user__, "POST", "/entries", json=payload)
            entry_id = data.get("entry_id") or data.get("id") or "?"
            await self._status(__event_emitter__, "Saved to MIND", True)
            return f"Saved to MIND (entry {entry_id})."
        except Exception as e:  # noqa: BLE001
            await self._status(__event_emitter__, "MIND save failed", True)
            return f"MIND remember error: {e}"

    async def mind_context(
        self,
        for_task: str = "",
        __user__: Optional[dict] = None,
        __event_emitter__: EmitFn = None,
    ) -> str:
        """
        Load the user's standing MIND context: who they are, their rules and preferences, current priorities and recent activity. Call once at the start of a conversation about the user's work or life.

        :param for_task: Optional one-sentence description of what the user wants, to focus the context.
        """
        await self._status(__event_emitter__, "Loading MIND context")
        try:
            payload: dict = {
                "sections": ["user", "rules", "priorities", "recent"],
                "max_tokens": 3000,
            }
            if for_task:
                payload["for_task"] = for_task
            data = await self._call(__user__, "POST", "/context", json=payload)
            parts = []
            for sec in data.get("sections") or []:
                items = sec.get("items") or []
                if not items:
                    continue
                lines = []
                for it in items:
                    date = f" [{it['date'][:10]}]" if it.get("date") else ""
                    lines.append(f"- {(it.get('text') or '').strip()}{date}")
                parts.append(f"## {sec.get('section', '').upper()}\n" + "\n".join(lines))
            await self._status(__event_emitter__, "MIND context loaded", True)
            return "\n\n".join(parts) or "MIND context is empty for this account."
        except Exception as e:  # noqa: BLE001
            await self._status(__event_emitter__, "MIND context failed", True)
            return f"MIND context error: {e}"
