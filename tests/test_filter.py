import httpx

BASE = "/developer/v1"


def make_filter(filter_mod, key="mind_admin"):
    f = filter_mod.Filter()
    f.valves.MIND_API_KEY = key
    return f


def body(*msgs):
    return {"messages": [{"role": r, "content": c} for r, c in msgs]}


async def test_inlet_injects_new_system_message(filter_mod, mock_http, emitter):
    f = make_filter(filter_mod)
    rec = mock_http(filter_mod, {("POST", f"{BASE}/query"): (200, {"response": "Anna likes tea."})})
    out = await f.inlet(body(("user", "What should I order for Anna?")), __user__={}, __event_emitter__=emitter)
    sys = out["messages"][0]
    assert sys["role"] == "system"
    assert "<mind_memory>" in sys["content"] and "Anna likes tea." in sys["content"]
    assert rec.calls[0]["json"]["query"] == "What should I order for Anna?"
    assert rec.calls[0]["json"]["retrieve_only"] is True
    assert rec.calls[0]["json"]["max_context_tokens"] == 1500
    assert rec.calls[0]["headers"]["x-api-key"] == "mind_admin"


async def test_inlet_appends_to_existing_system_and_is_idempotent(filter_mod, mock_http):
    f = make_filter(filter_mod)
    mock_http(filter_mod, {("POST", f"{BASE}/query"): (200, {"response": "fact v2"})})
    b = body(("system", "You are helpful.\n\n<mind_memory>\nfact v1\n</mind_memory>"), ("user", "tell me about Anna"))
    out = await f.inlet(b)
    out = await f.inlet(out)
    sys = out["messages"][0]["content"]
    assert sys.startswith("You are helpful.")
    assert sys.count("<mind_memory>") == 1
    assert "fact v2" in sys and "fact v1" not in sys
    assert len(out["messages"]) == 2


async def test_inlet_trims_to_token_budget(filter_mod, mock_http):
    f = make_filter(filter_mod)
    f.valves.RECALL_TOKEN_BUDGET = 200  # ~800 chars
    long = "\n".join(f"line {i} " + "x" * 50 for i in range(200))
    mock_http(filter_mod, {("POST", f"{BASE}/query"): (200, {"response": long})})
    out = await f.inlet(body(("user", "what do you know about me?")))
    content = out["messages"][0]["content"]
    inner = content.split("<mind_memory>")[1]
    assert len(inner) < 800 + 400  # budget + fixed preamble
    assert "trimmed to token budget" in content


async def test_inlet_handles_multimodal_content(filter_mod, mock_http):
    f = make_filter(filter_mod)
    rec = mock_http(filter_mod, {("POST", f"{BASE}/query"): (200, {"response": "r"})})
    b = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "Describe this for Anna"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}},
    ]}]}
    await f.inlet(b)
    assert rec.calls[0]["json"]["query"] == "Describe this for Anna"


async def test_inlet_skips_short_messages_and_missing_key(filter_mod, mock_http):
    rec = mock_http(filter_mod, {})
    f = make_filter(filter_mod)
    b = body(("user", "ok"))
    assert await f.inlet(b) == b
    f2 = make_filter(filter_mod, key="")
    b2 = body(("user", "a long enough message"))
    assert await f2.inlet(b2) == b2
    assert rec.calls == []


async def test_inlet_respects_user_disable(filter_mod, mock_http):
    rec = mock_http(filter_mod, {})
    f = make_filter(filter_mod)
    uv = filter_mod.Filter.UserValves(ENABLED=False)
    b = body(("user", "a long enough message"))
    assert await f.inlet(b, __user__={"valves": uv}) == b
    assert rec.calls == []


async def test_inlet_empty_result_leaves_body(filter_mod, mock_http):
    f = make_filter(filter_mod)
    mock_http(filter_mod, {("POST", f"{BASE}/query"): (200, {"response": "", "empty": True})})
    b = body(("user", "unknown topic here"))
    out = await f.inlet(b)
    assert all(m["role"] != "system" for m in out["messages"])


async def test_inlet_never_breaks_chat_on_error(filter_mod, mock_http, emitter):
    f = make_filter(filter_mod)

    def boom(request):
        raise httpx.ConnectTimeout("timeout")

    mock_http(filter_mod, {("POST", f"{BASE}/query"): boom})
    b = body(("user", "what is my plan today?"))
    out = await f.inlet(b, __event_emitter__=emitter)
    assert out["messages"] == [{"role": "user", "content": "what is my plan today?"}]
    assert "timed out" in emitter.events[-1]["data"]["description"]


async def test_inlet_http_error_reports_unavailable(filter_mod, mock_http, emitter):
    f = make_filter(filter_mod)
    mock_http(filter_mod, {("POST", f"{BASE}/query"): (500, {"detail": "boom"})})
    b = body(("user", "what is my plan today?"))
    out = await f.inlet(b, __event_emitter__=emitter)
    assert out["messages"] == [{"role": "user", "content": "what is my plan today?"}]
    assert "unavailable" in emitter.events[-1]["data"]["description"]


def test_filter_default_timeout_covers_large_graphs(filter_mod):
    assert filter_mod.Filter().valves.TIMEOUT_SECONDS >= 30


async def test_outlet_off_by_default(filter_mod, mock_http):
    rec = mock_http(filter_mod, {})
    f = make_filter(filter_mod)
    await f.outlet(body(("user", "hi there friend"), ("assistant", "hello")))
    assert rec.calls == []


async def test_outlet_saves_turn_when_enabled(filter_mod, mock_http):
    f = make_filter(filter_mod)
    f.valves.SAVE_TURNS = True
    rec = mock_http(filter_mod, {("POST", f"{BASE}/entries"): (200, {"entry_id": "e9"})})
    b = body(("user", "Book a table for Anna"), ("assistant", "Booked at 7pm."))
    out = await f.outlet(b)
    assert out == b
    j = rec.calls[0]["json"]
    assert j["title"] == "Open WebUI chat - Book a table for Anna"
    assert "User asked: Book a table for Anna" in j["content"]
    assert "Assistant answered: Booked at 7pm." in j["content"]
    assert j["tags"] == ["open-webui", "chat-turn"]


async def test_outlet_user_override_and_error_swallowed(filter_mod, mock_http):
    f = make_filter(filter_mod)
    uv = filter_mod.Filter.UserValves(SAVE_TURNS=True, MIND_API_KEY="mind_user")
    rec = mock_http(filter_mod, {("POST", f"{BASE}/entries"): (500, {"detail": "down"})})
    b = body(("user", "remember this"), ("assistant", "noted"))
    out = await f.outlet(b, __user__={"valves": uv})
    assert out == b
    assert rec.calls[0]["headers"]["x-api-key"] == "mind_user"
