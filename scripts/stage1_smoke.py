"""在新启动的本地栈上验证设备与依赖的完整链路。"""

import asyncio
from argparse import ArgumentParser
from secrets import randbelow

import httpx


async def check(base_url: str, *, expect_rate_limit: bool) -> None:
    async with httpx.AsyncClient(base_url=base_url) as client:
        ready = await client.get("/api/v1/health/ready")
        ready.raise_for_status()
        assert {item["name"]: item["status"] for item in ready.json()["checks"]} == {
            "mysql": "ok",
            "redis": "ok",
        }
        schema = (await client.get("/openapi.json")).raise_for_status().json()
        assert "/api/v1/devices" in schema["paths"]

        code = f"ZH-Z-{randbelow(1_000_000):06d}"
        payload = {"code": code, "name": "验收循环泵", "workshop": "验收泵站", "status": "online"}
        first, second = await asyncio.gather(
            client.post("/api/v1/devices", json=payload), client.post("/api/v1/devices", json=payload)
        )
        assert sorted([first.status_code, second.status_code]) == [201, 409]
        created, conflict = (first, second) if first.status_code == 201 else (second, first)
        assert conflict.json()["code"] == "DEVICE_CODE_DUPLICATED"
        location = created.headers["location"]
        try:
            cached = (await client.get(location)).raise_for_status()
            assert cached.json()["status"] == "online"
            assert (
                await client.get(location, headers={"If-None-Match": cached.headers["etag"]})
            ).status_code == 304
            update = await client.patch(location, json={"status": "offline"})
            assert update.raise_for_status().json()["status"] == "offline"
            assert (await client.get(location)).raise_for_status().json()["status"] == "offline"
            page = (await client.get("/api/v1/devices", params={"q": code})).raise_for_status().json()
            assert len(page["items"]) == 1
            events = (await client.get(location + "/events")).raise_for_status()
            assert "event: snapshot" in events.text and "event: done" in events.text
        finally:
            assert (await client.delete(location)).status_code == 204
        assert (await client.get(location)).status_code == 404
        if expect_rate_limit:
            limited = await client.post("/api/v1/devices", json=payload)
            assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMIT_EXCEEDED"
        print("Compose smoke passed: MySQL, Redis, concurrent CRUD, cache invalidation, SSE.")


async def check_gateway(base_url: str, gateway_url: str, *, expect_rate_limit: bool) -> None:
    async with (
        httpx.AsyncClient(base_url=base_url) as client,
        httpx.AsyncClient(base_url=gateway_url) as gateway,
    ):
        ready = (await client.get("/api/v1/health/ready")).raise_for_status().json()
        assert {item["name"]: item["status"] for item in ready["checks"]} == {"mysql": "ok", "redis": "ok"}
        schema = (await client.get("/openapi.json")).raise_for_status().json()
        assert "/api/v1/devices/enroll" in schema["paths"]

        new = (await gateway.post("/api/v1/devices", json={"kind": "pump"})).raise_for_status().json()
        code = new["code"]
        discovered = (await client.get("/api/v1/devices/discovery")).raise_for_status().json()
        assert code in {item["code"] for item in discovered}
        payload = {"code": code}
        first, second = await asyncio.gather(
            client.post("/api/v1/devices/enroll", json=payload),
            client.post("/api/v1/devices/enroll", json=payload),
        )
        assert sorted([first.status_code, second.status_code]) == [201, 409], (
            first.status_code,
            second.status_code,
        )
        created, conflict = (first, second) if first.status_code == 201 else (second, first)
        assert conflict.json()["code"] == "DEVICE_CODE_DUPLICATED"
        device = created.json()
        assert device["code"] == code and device["source"] == "external" and device["status"] == "offline"
        location = f"/api/v1/devices/{device['id']}"
        try:
            initial = (await client.get(location)).raise_for_status()
            assert (
                await client.get(location, headers={"If-None-Match": initial.headers["etag"]})
            ).status_code == 304
            assert (await client.patch(location, json={"status": "online"})).status_code == 403

            (await gateway.post(f"/api/v1/devices/{code}/commands/start")).raise_for_status()
            started = (await client.get(location)).raise_for_status()
            assert started.json()["status"] == "online" and started.headers["etag"] != initial.headers["etag"]
            telemetry = (await client.get(location + "/telemetry")).raise_for_status().json()
            assert telemetry["points"] and "flow_m3_h" in telemetry["points"][-1]["metrics"]
            page = (await client.get("/api/v1/devices", params={"q": code})).raise_for_status().json()
            assert page["total"] == 1 and page["items"][0]["id"] == device["id"]
            events = (await client.get(location + "/events")).raise_for_status()
            assert "event: snapshot" in events.text and "event: done" in events.text
        finally:
            (await gateway.post(f"/api/v1/devices/{code}/commands/stop")).raise_for_status()
            assert (await client.delete(location)).status_code == 204

        assert (await client.get(location)).status_code == 404
        discovered = (await client.get("/api/v1/devices/discovery")).raise_for_status().json()
        assert code in {item["code"] for item in discovered}
        if expect_rate_limit:
            limited = await client.post("/api/v1/devices/enroll", json=payload)
            assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMIT_EXCEEDED"
        print(
            "Compose smoke passed: MySQL, Redis, gateway discovery, "
            "concurrent enrollment, telemetry, SSE, detach."
        )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--expect-rate-limit", action="store_true")
    parser.add_argument(
        "--gateway-url", help="Verify the current gateway-connected deployment using this device API URL"
    )
    args = parser.parse_args()
    if args.gateway_url:
        asyncio.run(check_gateway(args.base_url, args.gateway_url, expect_rate_limit=args.expect_rate_limit))
    else:
        asyncio.run(check(args.base_url, expect_rate_limit=args.expect_rate_limit))
