import ast
import pathlib

BASE = "/developer/v1"


def make_tool(tool_mod, key="mind_admin"):
    t = tool_mod.Tools()
    t.valves.MIND_API_KEY = key
    return t


def test_frontmatter_and_async_public_methods():
    src = pathlib.Path(__file__).resolve().parents[1] / "tools" / "mind_memory_tool.py"
    tree = ast.parse(src.read_text())
    doc = ast.get_docstring(tree)
    for field in ("title:", "description:", "requirements:", "version:", "licence: MIT"):
        assert field in doc
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Tools")
    public = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
              and not n.name.startswith("_")]
    assert {n.name for n in public} == {"mind_recall", "mind_remember", "mind_context"}
    assert all(isinstance(n, ast.AsyncFunctionDef) for n in public)


async def test_recall_sends_key_header_and_retrieve_only(tool_mod, mock_http, emitter):
    t = make_tool(tool_mod)
    rec = mock_http(tool_mod, {("POST", f"{BASE}/query"): (200, {"response": "User prefers window seats.", "empty": False})})
    out = await t.mind_recall("seat preference?", __user__={}, __event_emitter__=emitter)
    assert out == "User prefers window seats."
    call = rec.calls[0]
    assert call["url"].startswith("https://m-i-n-d.ai/developer/v1/query")
    assert call["headers"]["x-api-key"] == "mind_admin"
    assert call["json"]["retrieve_only"] is True
    assert call["json"]["max_context_tokens"] == 4000
    assert emitter.events[-1]["data"]["done"] is True


async def test_recall_clamps_budget(tool_mod, mock_http):
    t = make_tool(tool_mod)
    t.valves.RECALL_MAX_TOKENS = 50
    rec = mock_http(tool_mod, {("POST", f"{BASE}/query"): (200, {"response": "x"})})
    await t.mind_recall("q")
    assert rec.calls[0]["json"]["max_context_tokens"] == 1000


async def test_recall_falls_back_to_entry_search(tool_mod, mock_http):
    t = make_tool(tool_mod)
    rec = mock_http(tool_mod, {
        ("POST", f"{BASE}/query"): (200, {"response": "", "empty": True}),
        ("GET", f"{BASE}/entries/search"): (200, {"entries": [{"title": "Seat", "content": "window"}]}),
    })
    out = await t.mind_recall("seat")
    assert "Seat: window" in out
    assert rec.calls[1]["params"] == {"q": "seat", "limit": "5"}


async def test_user_valve_key_overrides_admin(tool_mod, mock_http):
    t = make_tool(tool_mod)
    rec = mock_http(tool_mod, {("POST", f"{BASE}/query"): (200, {"response": "ok"})})
    UV = tool_mod.Tools.UserValves
    await t.mind_recall("q", __user__={"valves": UV(MIND_API_KEY="mind_user")})
    assert rec.calls[0]["headers"]["x-api-key"] == "mind_user"


async def test_missing_key_returns_message_no_http(tool_mod, mock_http):
    t = make_tool(tool_mod, key="")
    rec = mock_http(tool_mod, {})
    out = await t.mind_recall("q")
    assert "not configured" in out
    assert rec.calls == []


async def test_http_error_is_returned_as_text(tool_mod, mock_http):
    t = make_tool(tool_mod)
    mock_http(tool_mod, {("POST", f"{BASE}/query"): (401, {"detail": "bad key"})})
    out = await t.mind_recall("q")
    assert out.startswith("MIND recall error") and "401" in out


async def test_remember_posts_entry_with_tag(tool_mod, mock_http):
    t = make_tool(tool_mod)
    rec = mock_http(tool_mod, {("POST", f"{BASE}/entries"): (200, {"entry_id": "e1"})})
    out = await t.mind_remember("Anna likes tea", title="Anna drink")
    assert out == "Saved to MIND (entry e1)."
    assert rec.calls[0]["json"] == {"content": "Anna likes tea", "tags": ["open-webui"], "title": "Anna drink"}


async def test_custom_base_url(tool_mod, mock_http):
    t = make_tool(tool_mod)
    t.valves.MIND_BASE_URL = "https://sandbox.m-i-n-d.ai/developer/v1/"
    rec = mock_http(tool_mod, {("POST", f"{BASE}/entries"): (200, {"id": "e2"})})
    await t.mind_remember("x")
    assert rec.calls[0]["url"] == "https://sandbox.m-i-n-d.ai/developer/v1/entries"


async def test_context_renders_sections(tool_mod, mock_http):
    t = make_tool(tool_mod)
    rec = mock_http(tool_mod, {("POST", f"{BASE}/context"): (200, {"sections": [
        {"section": "user", "status": "ok", "items": [{"text": "Anna, designer", "date": "2026-12-01T10:00:00Z"}]},
        {"section": "rules", "status": "ok", "items": []},
    ]})})
    out = await t.mind_context(for_task="plan trip")
    assert "## USER" in out and "Anna, designer [2026-12-01]" in out
    assert "RULES" not in out
    assert rec.calls[0]["json"]["for_task"] == "plan trip"
