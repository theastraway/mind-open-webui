# MIND for Open WebUI

Long-term memory for [Open WebUI](https://openwebui.com) with [MIND](https://m-i-n-d.ai).

Your models remember people, projects, preferences and decisions across chats, and across every other app or agent connected to the same MIND (Claude, ChatGPT, Cursor, n8n and more).

There are two single-file plugins. Paste either or both into Open WebUI:

| File | Type | What it does |
|---|---|---|
| [`tools/mind_memory_tool.py`](tools/mind_memory_tool.py) | **Tool** | Gives the model three tools: `mind_recall` searches memory, `mind_remember` saves a fact and `mind_context` loads the user's profile, rules and priorities. The model decides when to call them. |
| [`functions/mind_memory_filter.py`](functions/mind_memory_filter.py) | **Filter Function** | Runs on every chat with no tool calling needed. **Inlet:** recalls what MIND knows about the user's message and adds it to the system prompt, capped by a token budget. **Outlet (optional):** saves each turn back to MIND. |

![The filter recalls a saved preference in a fresh chat](docs/filter-chat.png)

Both plugins call MIND's REST API (`https://m-i-n-d.ai/developer/v1`) with your key in the `X-API-Key` header, using `httpx`, which ships with Open WebUI. Nothing else is installed.

## 1. Get a MIND API key

Sign in at [m-i-n-d.ai](https://m-i-n-d.ai), then go to **Settings → Developer → API Keys** and create a key. It starts with `mind_`.

## 2. Install the Tool

1. In Open WebUI, open **Workspace → Tools → New Tool** (the **+** button).
2. Paste the whole of [`tools/mind_memory_tool.py`](tools/mind_memory_tool.py). Name, ID and description fill in from the file header.
3. Save it, then click the gear (**Valves**) and set `MIND_API_KEY`.
4. Turn the tool on for a model (**Workspace → Models → edit → Tools → MIND Memory**), or for one chat from the **+** menu beside the message box.

For best results, set the model's **Function Calling** to **Native** under **Advanced Params**. That is Open WebUI's supported mode.

![MIND Memory tool installed](docs/tool-installed.png)

![The model calls mind_recall and answers from MIND](docs/tool-recall.png)

## 3. Install the Filter

1. Open **Admin Panel → Functions → New Function** (the **+** button).
2. Paste the whole of [`functions/mind_memory_filter.py`](functions/mind_memory_filter.py) and save.
3. Click the gear (**Valves**) and set `MIND_API_KEY`.
4. Switch the function **on**. Then either mark it **Global** (⋯ menu → Global), so it runs for every model, or attach it to chosen models under **Workspace → Models → edit → Filters**.

![MIND Memory Filter enabled as a global function](docs/filter-installed.png)

## Settings (Valves)

**Admin Valves.** The admin sets these, and they apply to every user.

| Valve | Tool | Filter | Default | Meaning |
|---|:-:|:-:|---|---|
| `MIND_API_KEY` | ✓ | ✓ | empty | The MIND key used when a user has not set their own. |
| `MIND_BASE_URL` | ✓ | ✓ | `https://m-i-n-d.ai/developer/v1` | The REST base URL. |
| `RECALL_MAX_TOKENS` | ✓ | | `4000` | The most context `mind_recall` returns (1000 to 30000). |
| `RECALL_TOKEN_BUDGET` | | ✓ | `1500` | The most memory, in approximate tokens, injected into the system prompt per turn. |
| `MIN_MESSAGE_CHARS` | | ✓ | `8` | Recall is skipped for shorter messages, such as "ok" or "thanks". |
| `SAVE_TURNS` | | ✓ | `false` | Save each user and assistant turn to MIND as a private entry. |
| `SAVE_MAX_CHARS` | | ✓ | `2000` | The longest turn text that is saved. |
| `TIMEOUT_SECONDS` | ✓ | ✓ | `30` | The HTTP timeout. If the filter times out, the chat carries on without memory. |
| `SOURCE_TAG` | ✓ | ✓ | `open-webui` | A tag added to everything saved. |
| `priority` | | ✓ | `0` | The filter's run order (lower runs first). |

**User Valves.** Each user sets these in **Settings → Tools / Functions**.

- `MIND_API_KEY`: the user's own MIND key. On a shared server, give every user their own key, so each person's chats read and write only their own MIND. If a user leaves it empty, the admin's key is used.
- `ENABLED` (filter): turns MIND memory off for this user's chats.
- `SAVE_TURNS` (filter): overrides the admin's turn-saving setting for this user.

## How the filter behaves

- It sends the last user message to `POST /query` with `retrieve_only: true`. That returns raw graph context, costs 0 MIND credits and uses no MIND LLM.
- It trims the result to `RECALL_TOKEN_BUDGET` (about 4 characters per token) and wraps it in `<mind_memory>…</mind_memory>` inside the system message. If a system message already exists, the block is appended to it. If an earlier MIND block is there, it is replaced, so the filter can run any number of times without stacking copies.
- It never breaks a chat. If there is no key, a timeout or an HTTP error, the chat carries on without memory and the status line says so.
- Recall usually takes 2 to 9 seconds. Very large graphs can take 20 seconds or more; raise `TIMEOUT_SECONDS` if the status line says "MIND memory timed out". A status line ("Recalling from MIND", then "MIND memory added") shows while it runs.

## Privacy

`SAVE_TURNS` is **off** by default. When it is on, each turn is stored as a **private** entry in the user's own MIND. Nothing is ever posted publicly. Treat MIND keys like passwords. Open WebUI can [encrypt valve values at rest](https://docs.openwebui.com/features/extensibility/plugin/development/valves).

## Develop and test

```bash
git clone https://github.com/theastraway/mind-open-webui && cd mind-open-webui
python -m venv .venv && . .venv/bin/activate
pip install httpx pydantic pytest pytest-asyncio
pytest                                     # 23 unit tests, httpx mocked, no network
MIND_LIVE=1 MIND_API_KEY=mind_... pytest -m live -s   # live round trip, cleans up after itself
```

The live test runs the whole flow against the real MIND API: Tool remember → recall → context, then Filter inlet (memory injected) → outlet (turn saved). It deletes every entry it created and checks that nothing is left behind.

Verified on Open WebUI **v0.14.0** (Docker `ghcr.io/open-webui/open-webui:main`, December 2026) with `llama3.1` through Ollama in Native function calling mode.

## Other ways to connect MIND

- **MCP:** Open WebUI can also reach MCP servers through [mcpo](https://github.com/open-webui/mcpo). Point it at MIND's hosted MCP server at `https://www.m-i-n-d.ai/mcp`, or at the npm package `@astramindapp/mcp-server`, to use all 48 MIND tools.
- More integrations: [github.com/theastraway](https://github.com/theastraway?q=mind-).

## License

MIT © Astra AI
