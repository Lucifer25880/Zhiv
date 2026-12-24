from datetime import datetime
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI

from zhivai.db.models import Device, DeviceTelemetry
from zhivai.llm.tool_contracts import ToolCall
from zhivai.services.tools.registry import ToolRegistry
from zhivai.services.tools.telemetry import simulation_tool, telemetry_tool


async def test_real_history_and_simulated_control(app: FastAPI, client: httpx.AsyncClient) -> None:
    async with app.state.session_factory.begin() as session:
        asset = Device(
            code="ZH-M-000001",
            name="Historical compressor",
            workshop="History",
            source="metropt",
            status="unknown",
        )
        session.add(asset)
        await session.flush()
        historical_id = asset.id
        session.add(
            DeviceTelemetry(
                device_id=asset.id,
                observed_at=datetime(2020, 2, 1, 12),
                samples=2,
                metrics={"pressure_bar": {"mean": 8.0, "min": 7.0, "max": 9.0}},
            )
        )
    created = await client.post(
        "/api/v1/devices",
        json={
            "code": "ZH-S-000001",
            "name": "Simulated pump",
            "workshop": "Workshop",
            "source": "simulated",
            "status": "online",
        },
    )
    assert created.status_code == 201
    sim_id = created.json()["id"]
    history = (await client.get(f"/api/v1/devices/{historical_id}/telemetry")).json()
    assert history["mode"] == "historical"
    assert history["points"][0]["observed_at"] == "2020-02-01T12:00:00"
    assert history["points"][0]["metrics"]["pressure_bar"]["mean"] == 8.0
    assert (
        await client.patch(f"/api/v1/devices/{historical_id}", json={"status": "online"})
    ).status_code == 403
    authorize = AsyncMock()
    registry = ToolRegistry(
        [
            telemetry_tool(app.state.session_factory, app.state.device_cache),
            simulation_tool(app.state.session_factory, app.state.device_cache, authorize),
        ]
    )
    _, rejected = await registry.run(
        ToolCall("a", "control_simulated_device", '{"device_code":"ZH-M-000001","action":"start"}')
    )
    assert not rejected.ok and rejected.error == "PERMISSION_DENIED"
    _, stopped = await registry.run(
        ToolCall("b", "control_simulated_device", '{"device_code":"ZH-S-000001","action":"stop"}')
    )
    assert stopped.ok
    data = (await client.get(f"/api/v1/devices/{sim_id}/telemetry")).json()
    assert data["mode"] == "simulated"
    assert data["points"][0]["metrics"]["motor_current_a"]["mean"] == 0
    assert (await client.get(f"/api/v1/devices/{sim_id}")).json()["status"] == "offline"
    assert authorize.await_count == 2


async def test_uconn_uses_relative_time(app: FastAPI, client: httpx.AsyncClient) -> None:
    async with app.state.session_factory.begin() as session:
        asset = Device(
            code="ZH-U-000001", name="Historical motor", workshop="History", source="uconn", status="unknown"
        )
        session.add(asset)
        await session.flush()
        asset_id = asset.id
        session.add(
            DeviceTelemetry(
                device_id=asset_id,
                observed_at=datetime(1970, 1, 2, 1),
                samples=2,
                metrics={"vibration": {"mean": 0.1, "min": 0.05, "max": 0.15}},
            )
        )
    history = (await client.get(f"/api/v1/devices/{asset_id}/telemetry", params={"elapsed_hour": 25})).json()
    assert history["points"][0]["elapsed_hour"] == 25
    assert "observed_at" not in history["points"][0]
    assert history["coverage"]["first"] == 25
