"""Live round trip against the real MIND API.

Run:  MIND_LIVE=1 MIND_API_KEY=mind_... pytest -m live -s
Everything this test writes is deleted at the end.
"""

import os
import re
import uuid

import httpx
import pytest

pytestmark = pytest.mark.live

KEY = os.environ.get("MIND_API_KEY", "")
BASE = os.environ.get("MIND_BASE_URL", "https://m-i-n-d.ai/developer/v1").rstrip("/")


@pytest.fixture(autouse=True)
def _need_key():
    if not (KEY and os.environ.get("MIND_LIVE") == "1"):
        pytest.skip("set MIND_LIVE=1 and MIND_API_KEY")


async def _cleanup(marker: str) -> list[str]:
    deleted = []
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{BASE}/entries/search", params={"q": marker, "limit": 20}, headers={"X-API-Key": KEY})
        r.raise_for_status()
        for e in r.json().get("entries") or []:
            d = await c.delete(f"{BASE}/entries/{e['entry_id']}", headers={"X-API-Key": KEY})
            assert d.status_code in (200, 204), d.text
            deleted.append(e["entry_id"])
        r = await c.get(f"{BASE}/entries/search", params={"q": marker, "limit": 20}, headers={"X-API-Key": KEY})
        assert not (r.json().get("entries") or []), "cleanup left entries behind"
    return deleted


async def test_live_round_trip(tool_mod, filter_mod):
    marker = f"owui{uuid.uuid4().hex[:10]}"
    color = f"color-{uuid.uuid4().hex[:6]}"
    tools = tool_mod.Tools()
    tools.valves.MIND_API_KEY = KEY
    tools.valves.MIND_BASE_URL = BASE
    flt = filter_mod.Filter()
    flt.valves.MIND_API_KEY = KEY
    flt.valves.MIND_BASE_URL = BASE
    try:
        # 1. Tool: remember
        saved = await tools.mind_remember(
            f"Open WebUI live test {marker}: the test user's favorite color is {color}.",
            title=f"Open WebUI live test {marker}",
        )
        assert re.match(r"Saved to MIND \(entry [0-9a-f-]{36}\)\.", saved), saved
        print("remember:", saved)

        # 2. Tool: recall (graph query, falls back to entry search while indexing lags)
        recalled = await tools.mind_recall(f"Open WebUI live test {marker}")
        if color not in recalled:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.get(f"{BASE}/entries/search", params={"q": marker, "limit": 5}, headers={"X-API-Key": KEY})
                assert r.json()["entries"], "entry not found by search"
            print("recall: graph not indexed yet; entry present via search")
        else:
            print("recall: found color")

        # 3. Tool: context
        ctx = await tools.mind_context(for_task="live test")
        assert "error" not in ctx.lower()[:40] and len(ctx) > 20
        print("context chars:", len(ctx))

        # 4. Filter inlet: injects MIND memory for a real question
        body = {"messages": [{"role": "user", "content": "What is MIND and what does it remember for me?"}]}
        out = await flt.inlet(body)
        sys = out["messages"][0]
        assert sys["role"] == "system" and "<mind_memory>" in sys["content"], out
        print("inlet injected chars:", len(sys["content"]))

        # 5. Filter outlet: saves the turn
        flt.valves.SAVE_TURNS = True
        await flt.outlet({"messages": [
            {"role": "user", "content": f"Live outlet test {marker}"},
            {"role": "assistant", "content": "Acknowledged."},
        ]})
    finally:
        deleted = await _cleanup(marker)
        print("cleaned up entries:", deleted)
    assert len(deleted) == 2, f"expected tool entry + outlet entry, deleted {deleted}"
