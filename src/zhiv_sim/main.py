"""Standalone HTTP API and operator workstation for simulated equipment."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from zhiv_sim.fleet import Fleet, Machine, Parameters


def create_app() -> FastAPI:
    fleet = Fleet()

    async def run() -> None:
        while True:
            await asyncio.sleep(1)
            for machine in fleet.devices.values():
                machine.tick()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(run())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Zhiv Industrial Simulator", lifespan=lifespan)

    def device(code: str) -> Machine:
        machine = fleet.devices.get(code)
        if machine is None:
            raise HTTPException(404, "设备不存在")
        return machine

    @app.get("/api/v1/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "devices": len(fleet.devices)}

    @app.get("/api/v1/devices")
    async def devices() -> list[dict[str, object]]:
        return [machine.snapshot() for machine in fleet.devices.values()]

    @app.get("/api/v1/devices/{code}")
    @app.get("/api/v1/devices/{code}/status")
    async def status(code: str) -> dict[str, object]:
        return device(code).snapshot()

    @app.get("/api/v1/devices/{code}/telemetry")
    async def telemetry(code: str, limit: int = Query(60, ge=1, le=1800)) -> dict[str, object]:
        machine = device(code)
        return {
            "device_code": code,
            "points": list(machine.history)[-limit:],
            "note": "设备接口最近采样，每秒更新。",
            "environment": "simulation",
        }

    @app.get("/api/v1/devices/{code}/parameters")
    async def parameters(code: str) -> dict[str, object]:
        machine = device(code)
        return machine.parameters.model_dump()

    @app.put("/api/v1/devices/{code}/parameters")
    async def configure(code: str, payload: Parameters) -> dict[str, object]:
        machine = device(code)
        if not machine.profile.minimum <= payload.target <= machine.profile.maximum:
            raise HTTPException(422, "目标参数超出此设备范围")
        machine.parameters = payload
        machine.event("configure", "设备参数已更新")
        return machine.snapshot()

    @app.post("/api/v1/devices/{code}/commands/{action}")
    async def command(code: str, action: Literal["start", "stop", "reset"]) -> dict[str, object]:
        machine = device(code)
        if action == "reset":
            machine.fault = None
            machine.acknowledged = False
        else:
            machine.running = action == "start"
        machine.event(action, "控制指令执行成功")
        return machine.snapshot()

    @app.get("/api/v1/devices/{code}/faults")
    async def faults(code: str) -> dict[str, object]:
        machine = device(code)
        return {"supported": machine.supported_faults, "active": machine.fault}

    @app.post("/api/v1/devices/{code}/faults/{fault}")
    async def inject(
        code: str, fault: Literal["overheat", "overload", "vibration", "leak", "sensor_failure"]
    ) -> dict[str, object]:
        machine = device(code)
        if fault not in machine.supported_faults:
            raise HTTPException(422, "此设备不支持该故障类型")
        machine.fault = fault
        machine.acknowledged = False
        machine.event("inject_fault", fault)
        return machine.snapshot()

    @app.delete("/api/v1/devices/{code}/faults", status_code=204)
    async def clear_fault(code: str) -> None:
        machine = device(code)
        machine.fault = None
        machine.acknowledged = False
        machine.event("clear_fault", "故障已清除")

    @app.get("/api/v1/devices/{code}/alarms")
    async def alarms(code: str) -> list[dict[str, object]]:
        machine = device(code)
        return [{"fault": machine.fault, "acknowledged": machine.acknowledged}] if machine.fault else []

    @app.post("/api/v1/devices/{code}/alarms/ack")
    async def acknowledge(code: str) -> dict[str, object]:
        machine = device(code)
        if not machine.fault:
            raise HTTPException(409, "当前没有告警")
        machine.acknowledged = True
        machine.event("ack", "告警已确认")
        return {"acknowledged": True}

    @app.get("/api/v1/devices/{code}/events")
    async def events(code: str) -> list[dict[str, object]]:
        return list(device(code).events)

    web = Path(__file__).with_name("web")
    app.mount("/assets", StaticFiles(directory=web), name="assets")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(web / "index.html")

    return app


app = create_app()
