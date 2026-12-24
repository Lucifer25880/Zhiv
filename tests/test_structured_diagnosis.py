import json

import httpx
from fastapi import FastAPI
from openai import AsyncOpenAI

from zhivai.core.structured import to_strict_schema
from zhivai.services.diagnosis import DiagnosisOutput


def test_strict_schema_preserves_required_nullable_fields() -> None:
    schema = to_strict_schema(DiagnosisOutput)
    for obj in [schema, *schema["$defs"].values()]:
        assert set(obj["required"]) == set(obj["properties"])
        assert obj["additionalProperties"] is False
    report = schema["$defs"]["DiagnosisReport"]["properties"]
    assert {"type": "null"} in report["probable_cause"]["anyOf"]
    assert "minimum" not in report["confidence"]


async def test_diagnosis_api_fallback_repair_and_truncation(
    app: FastAPI,
    client: httpx.AsyncClient,
    monkeypatch,
) -> None:
    created = await client.post(
        "/api/v1/devices",
        json={
            "code": "ZH-S-000001",
            "name": "Pump",
            "workshop": "Demo",
            "source": "simulated",
            "status": "online",
        },
    )
    device_id = created.json()["id"]
    saved = await client.put(
        "/api/v1/model-settings", json={"api_key": "test-key", "chat_model": "qwen-plus"}
    )
    assert saved.status_code == 200
    requests = []
    output = {
        "report": {
            "device_code": "ZH-S-000001",
            "severity": "low",
            "probable_cause": None,
            "confidence": 0.4,
            "evidence_ids": ["sensor-1"],
            "next_action": "Review readings.",
        },
        "work_order": {
            "device_code": "ZH-S-000001",
            "title": "Inspect pump",
            "priority": "low",
            "description": "Review vibration readings.",
        },
    }

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        attempt = len(requests)
        if attempt == 1:
            return httpx.Response(400, json={"error": {"message": "json_schema is not supported"}})
        content = json.loads(json.dumps(output))
        if attempt == 2:
            content["report"]["evidence_ids"] = ["missing"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length" if attempt == 4 else "stop",
                        "message": {"role": "assistant", "content": json.dumps(content)},
                    }
                ]
            },
        )

    def factory(**kwargs: object) -> AsyncOpenAI:
        assert kwargs["api_key"] == "test-key"
        return AsyncOpenAI(
            api_key="test-key",
            base_url="https://example.test",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        )

    monkeypatch.setattr("zhivai.api.v1.endpoints.devices.AsyncOpenAI", factory)
    response = await client.post(f"/api/v1/devices/{device_id}/diagnosis", json={})
    assert response.status_code == 200
    data = response.json()
    assert data["mode"] == "json_object"
    assert data["schema_version"] == 1
    assert data["work_order"]["title"] == "Inspect pump"
    assert set(data["evidence"]) == {"sensor-1"}
    assert [body["response_format"]["type"] for body in requests] == [
        "json_schema",
        "json_object",
        "json_object",
    ]
    assert "report.evidence_ids" in requests[-1]["messages"][-1]["content"]

    response = await client.post(f"/api/v1/devices/{device_id}/diagnosis", json={})
    assert response.status_code == 200
    assert response.json()["mode"] == "manual_review"
    assert response.json()["report"]["severity"] == "unknown"
    assert len(requests) == 4
    async with app.state.session_factory() as session:
        from sqlalchemy import func, select

        from zhivai.db.models import WorkOrder

        assert await session.scalar(select(func.count()).select_from(WorkOrder)) == 0
