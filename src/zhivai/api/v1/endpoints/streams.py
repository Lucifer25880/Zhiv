"""设备快照的 SSE 与 WebSocket 传输。"""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Header, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.api.deps import authorize, require_read
from zhivai.api.v1.endpoints.devices import DeviceId, ServiceDep
from zhivai.core.exceptions import ZhivError
from zhivai.services.device_cache import DeviceCache
from zhivai.services.device_service import DeviceService

router = APIRouter(prefix="/devices", tags=["device streams"])


@router.get("/{device_id}/events", dependencies=[Depends(require_read)], response_class=StreamingResponse)
async def device_events(
    device_id: DeviceId, service: ServiceDep, last_event_id: Annotated[int, Header(ge=0)] = 0
) -> Response:
    device = await service.get(device_id)
    if last_event_id >= 2:
        return Response(status_code=204)

    async def events() -> AsyncIterator[str]:
        if last_event_id < 1:
            yield f"id: 1\nevent: snapshot\ndata: {device.model_dump_json()}\n\n"
            await asyncio.sleep(0)
        yield "id: 2\nevent: done\ndata: {}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.websocket("/{device_id}/events/ws")
async def device_events_ws(socket: WebSocket, device_id: DeviceId) -> None:
    scheme, _, value = socket.headers.get("authorization", "").partition(" ")
    token = value if scheme.lower() == "bearer" else socket.cookies.get("zhivai_token")
    try:
        authorize(socket.app.state.settings, token, write=False)
    except ZhivError:
        await socket.close(code=1008)
        return

    await socket.accept()
    factory = cast(async_sessionmaker[AsyncSession], socket.app.state.session_factory)
    try:
        async with asyncio.timeout(10):
            # 等待开始信号给客户端留出主动取消的机会。
            command = await socket.receive_json()
            if isinstance(command, dict) and command.get("type") == "cancel":
                await socket.send_json({"type": "cancelled"})
                await socket.close()
                return
            if not isinstance(command, dict) or command.get("type") != "start":
                await socket.close(code=1008)
                return
            async with factory() as session:
                service = DeviceService(session, cast(DeviceCache, socket.app.state.device_cache))
                result = asyncio.create_task(service.get(device_id))
                incoming = asyncio.create_task(socket.receive_json())
                try:
                    done, _ = await asyncio.wait((result, incoming), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    result.cancel()
                    incoming.cancel()
                    await asyncio.gather(result, incoming, return_exceptions=True)
                if incoming in done:
                    command = incoming.result()
                    if isinstance(command, dict) and command.get("type") == "cancel":
                        await socket.send_json({"type": "cancelled"})
                    else:
                        await socket.close(code=1008)
                        return
                else:
                    await socket.send_json(
                        {"type": "snapshot", "device": result.result().model_dump(mode="json")}
                    )
        await socket.close()
    except WebSocketDisconnect:
        return
    except ZhivError as exc:
        await socket.send_json({"type": "error", "code": exc.code, "message": exc.message})
        await socket.close()
    except (TimeoutError, ValueError):
        await socket.close(code=1008)
