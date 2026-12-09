"""v1 路由汇总。

每个业务域一个模块（health / devices / tickets / knowledge ...），
在这里汇总成一个 router，再由 main.py 挂到 /api/v1。
"""

from fastapi import APIRouter

from zhivai.api.v1.endpoints import health

api_router = APIRouter()
api_router.include_router(health.router)
