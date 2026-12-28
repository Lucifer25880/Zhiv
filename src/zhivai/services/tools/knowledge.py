"""只读知识检索工具，连接当前本地向量检索服务。"""

import asyncio
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from zhivai.core.exceptions import ServiceUnavailable
from zhivai.services.retrieval.service import RetrievalService
from zhivai.services.retrieval.store import Chunk
from zhivai.services.tools.registry import ToolSpec, bind_tool

# 演示知识片段仅说明系统中的记录及证据字段；阶段 3 接入真实知识库。
_DEMO_CHUNKS = (
    Chunk(
        chunk_id="demo-01",
        doc_id="demo-guide",
        tenant_id="local",
        version="v1",
        text="设备台账记录编号、名称、所属车间、状态与更新时间。台账状态与实时监控指标是不同数据来源。",
    ),
    Chunk(
        chunk_id="demo-02",
        doc_id="demo-guide",
        tenant_id="local",
        version="v1",
        text="故障诊断需要告警描述、设备档案及有来源的现场证据。缺少监测数据时应明确记录信息不足。",
    ),
    Chunk(
        chunk_id="demo-03",
        doc_id="demo-guide",
        tenant_id="local",
        version="v1",
        text="维修记录检索应保留文档编号、版本和原文引用，以便运维人员核对依据。",
    ),
)

_GATEWAY_CHUNKS = (
    Chunk(
        chunk_id="gateway-01",
        doc_id="equipment-integration-guide",
        tenant_id="local",
        version="v1",
        text=(
            "平台管理已通过设备网关注册的设备。网关状态字段 online 表示运行中，"
            "offline 表示已停止，unknown 表示状态未知。网关连接状态单独记录。"
            "设备处于停止状态时仍可在控制接口可用的情况下接收启动指令。"
        ),
    ),
    Chunk(
        chunk_id="gateway-02",
        doc_id="equipment-integration-guide",
        tenant_id="local",
        version="v1",
        text="设备控制接口支持启动、停止和工况参数调整。下发控制前明确设备编号与操作，调整参数时先查询允许范围，执行结果以设备接口确认为准。",
    ),
    Chunk(
        chunk_id="gateway-03",
        doc_id="equipment-integration-guide",
        tenant_id="local",
        version="v1",
        text="故障诊断需要结合设备告警、工况参数、带采样时间的传感器数据和现场观察。通用运维说明不能替代具体设备的监测证据或厂商手册。",
    ),
)


class KnowledgeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


def knowledge_tool(retrieval: RetrievalService | None, *, gateway_mode: bool = False) -> ToolSpec:
    ready = False
    lock = asyncio.Lock()

    async def search(args: KnowledgeArgs) -> dict[str, object]:
        nonlocal ready
        if retrieval is None:
            raise ServiceUnavailable()
        async with lock:
            if not ready:
                await retrieval.upsert(_GATEWAY_CHUNKS if gateway_mode else _DEMO_CHUNKS)
                ready = True
        hits = await retrieval.search(args.query, k=2, filters={"tenant_id": "local"})
        return {
            "source": "平台设备接入操作说明" if gateway_mode else "本地演示知识库",
            "hits": [
                {"chunk_id": hit.chunk_id, "doc_id": hit.doc_id, "text": hit.text, "score": hit.score}
                for hit in hits
            ],
        }

    return bind_tool(
        "search_knowledge",
        "检索设备接入操作说明和通用运维资料；当前设备数量、状态和控制能力请使用设备工具。"
        if gateway_mode
        else "按自然语言检索本地演示运维资料并返回原文；不查询实时设备状态。",
        KnowledgeArgs,
        search,
    )
