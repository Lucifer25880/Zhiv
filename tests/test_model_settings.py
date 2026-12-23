import json
from pathlib import Path

import httpx
from fastapi import FastAPI
from openai import AsyncOpenAI
from pydantic import SecretStr

from zhivai.core.model_settings import BAILIAN_URL
from zhivai.core.settings import Settings


async def test_save_models_requires_explicit_key_without_exposing_it(
    app: FastAPI, client: httpx.AsyncClient, tmp_path: Path
) -> None:
    path = tmp_path / ".env.model"
    app.state.model_settings_path = path
    initial = await client.get("/api/v1/model-settings")
    assert initial.json()["key_configured"] is False
    missing = await client.put("/api/v1/model-settings", json={"chat_model": "qwen-plus"})
    assert missing.status_code == 422
    saved = await client.put(
        "/api/v1/model-settings", json={"api_key": "test-key", "chat_model": "qwen-plus"}
    )
    assert saved.status_code == 200 and saved.json()["key_configured"] is True
    assert "test-key" not in saved.text
    assert app.state.settings.llm_api_key == SecretStr("test-key")
    assert app.state.settings.embedding_api_key == SecretStr("test-key")
    assert app.state.settings.embedding_batch_size == 10
    assert path.exists()
    for payload in ({"chat_model": "qwen-flash"}, {"chat_model": "qwen-flash", "api_key": "   "}):
        assert (await client.put("/api/v1/model-settings", json=payload)).status_code == 422
        assert (await client.post("/api/v1/model-settings/test", json=payload)).status_code == 422
    assert app.state.settings.llm_model == "qwen-plus"
    reused = await client.put(
        "/api/v1/model-settings", json={"chat_model": "deepseek-v4.1-flash", "use_saved_key": True}
    )
    assert reused.status_code == 200
    assert reused.json()["chat_model"] == "deepseek-v4.1-flash"
    assert app.state.settings.llm_api_key == SecretStr("test-key")
    switched = await client.put(
        "/api/v1/model-settings", json={"chat_model": "qwen-flash", "api_key": "new-test-key"}
    )
    assert switched.json()["chat_model"] == "qwen-flash"
    restored = Settings(_env_file=path)
    assert restored.llm_model == "qwen-flash"
    assert restored.llm_api_key == SecretStr("new-test-key")
    assert restored.embedding_api_key == SecretStr("new-test-key")
    assert restored.embedding_model == "text-embedding-v4"
    assert "test-key" not in (await client.get("/api/v1/model-settings")).text
    invalid = await client.put(
        "/api/v1/model-settings", json={"chat_model": "qwen-plus", "base_url": "https://example.test"}
    )
    assert invalid.status_code == 422


async def test_model_settings_requires_write_token(
    app: FastAPI, client: httpx.AsyncClient, tmp_path: Path
) -> None:
    app.state.model_settings_path = tmp_path / ".env.model"
    app.state.settings = app.state.settings.model_copy(
        update={
            "device_read_token": SecretStr("read"),
            "device_write_token": SecretStr("write"),
        }
    )
    payload = {"api_key": "test-key", "chat_model": "qwen-plus"}
    assert (await client.put("/api/v1/model-settings", json=payload)).status_code == 401
    assert (
        await client.put("/api/v1/model-settings", json=payload, headers={"Authorization": "Bearer read"})
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/model-settings/test", json=payload, headers={"Authorization": "Bearer read"}
        )
    ).status_code == 403
    assert not app.state.model_settings_path.exists()


async def test_model_catalog_uses_saved_key_and_returns_provider_ids(
    app: FastAPI, client: httpx.AsyncClient, monkeypatch
) -> None:
    app.state.settings = app.state.settings.model_copy(
        update={
            "llm_api_key": SecretStr("test-key"),
            "llm_base_url": BAILIAN_URL,
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/compatible-mode/v1/models"
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"id": name, "object": "model", "created": 1, "owned_by": "provider"}
                    for name in ("qwen-plus", "deepseek-v4.1-flash", "text-embedding-v4")
                ],
            },
        )

    def factory(**kwargs: object) -> AsyncOpenAI:
        assert kwargs["base_url"] == BAILIAN_URL
        return AsyncOpenAI(
            api_key="test-key",
            base_url=BAILIAN_URL,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr("zhivai.api.v1.endpoints.model_settings.AsyncOpenAI", factory)
    result = await client.post("/api/v1/model-settings/models", json={"use_saved_key": True})
    assert result.status_code == 200
    assert result.json()["models"] == ["deepseek-v4.1-flash", "qwen-plus", "text-embedding-v4"]
    assert "test-key" not in result.text
    assert (await client.post("/api/v1/model-settings/models", json={})).status_code == 422


async def test_model_connection_check_is_explicit_and_does_not_save(
    app: FastAPI,
    client: httpx.AsyncClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    app.state.model_settings_path = tmp_path / ".env.model"
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        assert request.headers["Authorization"] == "Bearer test-key"
        payload = json.loads(request.content)
        if request.url.path.endswith("/chat/completions"):
            assert payload["model"] == "qwen-plus"
            return httpx.Response(
                200,
                json={
                    "id": "test",
                    "created": 1,
                    "object": "chat.completion",
                    "model": "qwen-plus",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call",
                                        "type": "function",
                                        "function": {"name": "connection_check", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 15, "completion_tokens": 5, "total_tokens": 20},
                },
            )
        assert payload["model"] == "text-embedding-v4" and payload["dimensions"] == 1024
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "text-embedding-v4",
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
                "data": [{"object": "embedding", "index": 0, "embedding": [0.1] * 1024}],
            },
        )

    def factory(**kwargs: object) -> AsyncOpenAI:
        assert kwargs["base_url"] == BAILIAN_URL
        return AsyncOpenAI(
            api_key="test-key",
            base_url=BAILIAN_URL,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr("zhivai.api.v1.endpoints.model_settings.AsyncOpenAI", factory)
    result = await client.post(
        "/api/v1/model-settings/test", json={"api_key": "test-key", "chat_model": "qwen-plus"}
    )
    assert result.status_code == 200
    body = result.json()
    assert body["chat"]["ok"] and body["chat"]["tokens"] == 20
    assert body["embedding"]["ok"] and body["embedding"]["dimensions"] == 1024
    assert len(requests) == 2 and "test-key" not in result.text
    assert not app.state.model_settings_path.exists()
