import importlib.util
import json
import pathlib

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def tool_mod():
    return _load("tools/mind_memory_tool.py", "mind_memory_tool")


@pytest.fixture
def filter_mod():
    return _load("functions/mind_memory_filter.py", "mind_memory_filter")


class Recorder:
    """Routes httpx.AsyncClient requests to canned responses and records them."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "path": request.url.path,
                "headers": dict(request.headers),
                "json": body,
                "params": dict(request.url.params),
            }
        )
        resp = self.routes.get((request.method, request.url.path))
        if resp is None:
            return httpx.Response(404, json={"detail": "no route"})
        if callable(resp):
            return resp(request)
        status, payload = resp
        return httpx.Response(status, json=payload)


@pytest.fixture
def mock_http(monkeypatch):
    def install(module, routes):
        rec = Recorder(routes)
        real = httpx.AsyncClient

        def factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(rec.handler)
            return real(*args, **kwargs)

        monkeypatch.setattr(module.httpx, "AsyncClient", factory)
        return rec

    return install


class Emitter:
    def __init__(self):
        self.events = []

    async def __call__(self, event):
        self.events.append(event)


@pytest.fixture
def emitter():
    return Emitter()
