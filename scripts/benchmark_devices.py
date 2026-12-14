"""在独立测试库装载合成设备，比较主键游标与深偏移的查询耗时。"""

import argparse
import asyncio
from statistics import quantiles
from time import perf_counter

from sqlalchemy import insert, select

from zhivai.core.settings import get_settings
from zhivai.db.models import Device
from zhivai.db.session import make_engine


async def benchmark(rows: int) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url.get_secret_value())
    midpoint = rows // 2
    table = Device.__table__
    try:
        async with engine.connect() as connection, connection.begin():
            if await connection.scalar(select(table.c.id).limit(1)) is not None:
                raise ValueError("请使用设备表为空的独立压测库")
            for start in range(0, rows, 2000):
                await connection.execute(
                    insert(table),
                    [
                        {"code": f"ZH-B-{i:06d}", "name": f"Benchmark {i}", "workshop": "benchmark"}
                        for i in range(start, min(start + 2000, rows))
                    ],
                )
            query = select(table).where(table.c.deleted_at.is_(None)).order_by(table.c.id)
            pivot = await connection.scalar(
                select(table.c.id).order_by(table.c.id).offset(midpoint - 1).limit(1)
            )
            assert pivot is not None
            for label, strategy in (
                ("cursor", query.where(table.c.id > pivot)),
                ("offset", query.offset(midpoint)),
            ):
                statement = strategy.limit(20)
                compiled = statement.compile(dialect=engine.dialect, compile_kwargs={"literal_binds": True})
                if engine.dialect.name == "mysql":
                    plan = (await connection.exec_driver_sql(f"EXPLAIN {compiled}")).mappings().all()
                    print(f"{label} EXPLAIN: {plan}")
                samples = []
                for _ in range(40):
                    started = perf_counter()
                    result = (await connection.execute(statement)).all()
                    samples.append((perf_counter() - started) * 1000)
                    assert len(result) == 20 and result[0].id == pivot + 1
                print(f"{label} P95: {quantiles(samples, n=20)[18]:.2f} ms ({rows:,} rows)")
            await connection.rollback()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    args = parser.parse_args()
    if not 40 <= args.rows <= 1_000_000:
        parser.error("--rows 必须在 40 到 1000000 之间")
    asyncio.run(benchmark(args.rows))
