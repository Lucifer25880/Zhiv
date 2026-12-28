import json
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI

from zhiv_sim.main import create_app
from zhivai.llm.tool_contracts import ToolCall, ToolTurn
from zhivai.services.chat import chat_with_tools
from zhivai.services.device_gateway import DeviceGateway
from zhivai.services.tools.device_status import device_count_tool, device_status_tool
from zhivai.services.tools.knowledge import knowledge_tool
from zhivai.services.tools.registry import ToolRegistry
from zhivai.services.tools.telemetry import (
    gateway_configure_tool,
    gateway_state_tool,
    simulation_tool,
    telemetry_tool,
)


async def test_external_fleet_control_and_telemetry(app: FastAPI, client: httpx.AsyncClient) -> None:
    legacy = await client.post(
        "/api/v1/devices",
        json={"code": "ZH-A-000099", "name": "旧台账", "workshop": "旧车间", "status": "online"},
    )
    assert legacy.status_code == 201
    external = create_app()
    transport = httpx.ASGITransport(app=external)
    async with httpx.AsyncClient(transport=transport, base_url="http://simulator") as remote:
        gateway = DeviceGateway("http://simulator", app.state.session_factory, remote)
        app.state.gateway = gateway
        try:
            fleet = (await remote.get("/api/v1/devices")).json()
            assert len(fleet) == 32 and len({item["type"] for item in fleet}) == 8
            assert (await client.get("/api/v1/devices")).json()["items"] == []
            assert len((await client.get("/api/v1/devices/discovery")).json()) == 32
            for item in fleet:
                await gateway.enroll(item["code"])
            listed = (await client.get("/api/v1/devices", params={"limit": 100})).json()["items"]
            assert len(listed) == 32 and all(item["source"] == "external" for item in listed)
            code = "ZH-G-000001"
            asset = next(item for item in listed if item["code"] == code)
            read = await client.get(f"/api/v1/devices/{asset['id']}/telemetry")
            assert read.status_code == 200
            assert "flow_m3_h" in read.json()["points"][-1]["metrics"]
            assert "environment" not in read.json()
            assert fleet[0]["environment"] == "simulation"
            await remote.post(f"/api/v1/devices/{code}/faults/leak")
            assert (await remote.get(f"/api/v1/devices/{code}/alarms")).json()[0]["fault"] == "leak"
            authorize = AsyncMock()
            registry = ToolRegistry(
                [
                    simulation_tool(app.state.session_factory, app.state.device_cache, authorize, gateway),
                    gateway_state_tool(gateway),
                    device_count_tool(app.state.session_factory, gateway),
                    gateway_configure_tool(gateway, authorize),
                    telemetry_tool(app.state.session_factory, app.state.device_cache, gateway),
                    device_status_tool(app.state.session_factory, app.state.device_cache, gateway),
                    knowledge_tool(None, gateway_mode=True),
                ]
            )
            provider = AsyncMock()
            provider.turn.return_value = ToolTurn("当前设备通过网关控制。", finish_reason="stop")
            await chat_with_tools(provider, registry, "哪些设备能控制？", gateway_mode=True)
            messages, definitions = provider.turn.await_args.args
            assert "本地模拟" not in messages[0].content
            assert all(
                "本地模拟" not in definition.description and "演示" not in definition.description
                for definition in definitions
            )
            _, old_status = await registry.run(
                ToolCall("old", "get_device_status", '{"device_code":"ZH-A-000099"}')
            )
            assert not old_status.ok
            stopped, result = await registry.run(
                ToolCall("stop", "control_device", json.dumps({"device_code": code, "action": "stop"}))
            )
            assert result.ok
            assert "environment" not in json.loads(stopped.content)["data"]
            assert (await remote.get(f"/api/v1/devices/{code}/status")).json()["status"] == "offline"
            assert (await client.get(f"/api/v1/devices/{asset['id']}")).json()["status"] == "offline"
            stopped_telemetry = (await client.get(f"/api/v1/devices/{asset['id']}/telemetry")).json()
            assert stopped_telemetry["status"] == "offline"
            counts, counted = await registry.run(ToolCall("count", "count_devices_by_status", "{}"))
            data = json.loads(counts.content)["data"]
            assert counted.ok and data["gateway_connected"] is True
            assert data["by_source"]["external"] == {"online": 23, "offline": 9, "unknown": 0}
            assert data["total"] == 32 and set(data["by_source"]) == {"external"}
            assert data["control_commands"] == ["start", "stop"]
            assert data["observed_at"]

            state, summary = await registry.run(
                ToolCall("state", "get_gateway_device_state", json.dumps({"device_code": code}))
            )
            assert summary.ok and json.loads(state.content)["data"]["alarms"][0]["fault"] == "leak"
            state_data = json.loads(state.content)["data"]["state"]
            assert "environment" not in state_data and "supported_faults" not in state_data
            configuration, configured = await registry.run(
                ToolCall(
                    "cfg",
                    "configure_gateway_device",
                    json.dumps({"device_code": code, "target": 100, "load_pct": 50}),
                )
            )
            assert configured.ok
            assert "environment" not in json.loads(configuration.content)["data"]["state"]
            assert (await remote.get(f"/api/v1/devices/{code}/parameters")).json()["target"] == 100
            assert authorize.await_count == 2
            assert (
                await remote.put(f"/api/v1/devices/{code}/parameters", json={"target": 1000, "load_pct": 50})
            ).status_code == 422
            assert (await remote.post(f"/api/v1/devices/{code}/alarms/ack")).status_code == 200
            assert (await remote.delete(f"/api/v1/devices/{code}/faults")).status_code == 204
            new = (await remote.post("/api/v1/devices", json={"kind": "pump"})).json()
            discovered = (await client.get("/api/v1/devices/discovery")).json()
            assert [item["code"] for item in discovered] == [new["code"]]
            assert len((await client.get("/api/v1/devices", params={"limit": 100})).json()["items"]) == 32
            enrolled = await client.post("/api/v1/devices/enroll", json={"code": new["code"]})
            assert enrolled.status_code == 201 and enrolled.json()["status"] == "offline"
            assert (
                await client.post("/api/v1/devices/enroll", json={"code": new["code"]})
            ).status_code == 409
            assert (await client.delete(f"/api/v1/devices/{enrolled.json()['id']}")).status_code == 204
            assert (
                await client.post("/api/v1/devices/enroll", json={"code": new["code"]})
            ).status_code == 201
        finally:
            app.state.gateway = None
