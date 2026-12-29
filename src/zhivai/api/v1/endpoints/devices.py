"""设备 API。"""

from datetime import datetime
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from openai import APIError, AsyncOpenAI
from pydantic import BaseModel, ConfigDict, StringConstraints

from zhivai.api.deps import get_device_service, require_read, require_write
from zhivai.core.exceptions import ServiceUnavailable
from zhivai.core.model_settings import ModelConfigurations
from zhivai.llm.gateway import model_provider
from zhivai.schemas.device import DeviceCode, DeviceCreate, DeviceListOut, DeviceRead, DeviceUpdate
from zhivai.services.device_gateway import RemoteDevice
from zhivai.services.device_service import DeviceService
from zhivai.services.diagnosis import DiagnosisResult, diagnose_device
from zhivai.services.telemetry import read_telemetry

router = APIRouter(prefix="/devices", tags=["devices"])
ServiceDep = Annotated[DeviceService, Depends(get_device_service)]
DeviceId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get("", dependencies=[Depends(require_read)])
async def list_devices(
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    workshop: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
) -> DeviceListOut:
    return await service.list(limit=limit, cursor=cursor, q=q, workshop=workshop)


@router.post("", status_code=201, dependencies=[Depends(require_write)])
async def create_device(payload: DeviceCreate, response: Response, service: ServiceDep) -> DeviceRead:
    device = await service.create(payload)
    response.headers["Location"] = f"/api/v1/devices/{device.id}"
    response.headers["ETag"] = _etag(device)
    return device


class DeviceEnrollment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: DeviceCode


@router.get("/discovery", dependencies=[Depends(require_read)])
async def discover_devices(service: ServiceDep) -> list[RemoteDevice]:
    if service.gateway is None:
        raise ServiceUnavailable("尚未配置设备网关")
    return await service.gateway.discover()


@router.post("/enroll", status_code=201, dependencies=[Depends(require_write)])
async def enroll_device(payload: DeviceEnrollment, service: ServiceDep) -> DeviceRead:
    if service.gateway is None:
        raise ServiceUnavailable("尚未配置设备网关")
    return await service.gateway.enroll(payload.code)


@router.get(
    "/{device_id}",
    response_model=DeviceRead,
    dependencies=[Depends(require_read)],
    responses={304: {"description": "设备未变更"}},
)
async def get_device(
    device_id: DeviceId,
    response: Response,
    service: ServiceDep,
    if_none_match: Annotated[str | None, Header()] = None,
) -> DeviceRead | Response:
    device = await service.get(device_id)
    tag = _etag(device)
    if if_none_match and any(
        entry.strip().removeprefix("W/") in {tag, "*"} for entry in if_none_match.split(",")
    ):
        return Response(status_code=304, headers={"ETag": tag})
    response.headers["ETag"] = tag
    return device


@router.patch("/{device_id}", dependencies=[Depends(require_write)])
async def update_device(device_id: DeviceId, payload: DeviceUpdate, service: ServiceDep) -> DeviceRead:
    return await service.update(device_id, payload)


@router.delete("/{device_id}", status_code=204, dependencies=[Depends(require_write)])
async def delete_device(device_id: DeviceId, service: ServiceDep) -> Response:
    await service.delete(device_id)
    return Response(status_code=204)


def _etag(device: DeviceRead) -> str:
    return f'"{sha256(device.model_dump_json().encode()).hexdigest()}"'


@router.get("/{device_id}/telemetry", dependencies=[Depends(require_read)])
async def device_telemetry(
    device_id: DeviceId,
    service: ServiceDep,
    hours: Annotated[int, Query(ge=1, le=24)] = 24,
    end: datetime | None = None,
    elapsed_hour: Annotated[int | None, Query(ge=0, le=10000000)] = None,
) -> dict[str, object]:
    device = await service.get(device_id)
    return await read_telemetry(service.session, device, hours, end, elapsed_hour, gateway=service.gateway)


class DiagnosisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


@router.post("/{device_id}/diagnosis", dependencies=[Depends(require_read)])
async def device_diagnosis(
    device_id: DeviceId,
    payload: DiagnosisInput,
    request: Request,
    service: ServiceDep,
) -> DiagnosisResult:
    device = await service.get(device_id)
    telemetry = await read_telemetry(service.session, device, hours=2, gateway=service.gateway)
    if device.source == "external" and isinstance(telemetry["points"], list):
        telemetry["points"] = telemetry["points"][-2:]
    await service.session.rollback()
    settings = await ModelConfigurations(request).get()
    if not settings.llm_api_key or not settings.llm_model or not settings.llm_base_url:
        raise ServiceUnavailable("请先配置对话模型")
    try:
        if settings.llm_provider == "anthropic":
            async with model_provider(
                settings.llm_provider, settings.llm_model, settings.llm_api_key.get_secret_value()
            ) as provider:
                return await diagnose_device(
                    None, settings.llm_model, device, telemetry, payload.observation, provider=provider
                )
        async with AsyncOpenAI(
            api_key=settings.llm_api_key.get_secret_value(),
            base_url=settings.llm_base_url,
            timeout=20,
            max_retries=0,
        ) as client:
            return await diagnose_device(client, settings.llm_model, device, telemetry, payload.observation)
    except APIError as exc:
        raise ServiceUnavailable("诊断模型调用失败") from exc
