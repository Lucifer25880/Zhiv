"""Import genuine monitoring history and seed independently controllable simulations.

Run with PYTHONPATH=src. Raw data is retained under data/ (ignored by Git).
"""

import argparse
import asyncio
import csv
from collections.abc import Iterable, Iterator
from datetime import datetime
from math import isfinite
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zhivai.core.settings import get_settings
from zhivai.db.models import Device, DeviceTelemetry
from zhivai.db.session import make_engine
from zhivai.services.telemetry import METROPT_URL, UCONN_URL

METRO_COLUMNS = {
    "TP2": "compressor_pressure_bar",
    "TP3": "panel_pressure_bar",
    "H1": "separator_pressure_bar",
    "DV_pressure": "dryer_pressure_bar",
    "Reservoirs": "reservoir_pressure_bar",
    "Oil_temperature": "oil_temperature_c",
    "Motor_current": "motor_current_a",
}


def aggregate(rows: Iterable[tuple[datetime, dict[str, float]]]) -> list[dict[str, Any]]:
    buckets: dict[datetime, tuple[int, dict[str, list[float]]]] = {}
    for observed_at, values in rows:
        hour = observed_at.replace(minute=0, second=0, microsecond=0, tzinfo=None)
        count, metrics = buckets.get(hour, (0, {}))
        for key, value in values.items():
            if not isfinite(value):
                continue
            stats = metrics.setdefault(key, [0, 0, value, value])
            stats[0] += 1
            stats[1] += value
            stats[2] = min(stats[2], value)
            stats[3] = max(stats[3], value)
        buckets[hour] = (count + 1, metrics)
    return [
        {
            "observed_at": hour,
            "samples": count,
            "metrics": {
                name: {"mean": round(stats[1] / stats[0], 6), "min": stats[2], "max": stats[3]}
                for name, stats in metrics.items()
            },
        }
        for hour, (count, metrics) in sorted(buckets.items())
    ]


def metro_rows(path: Path) -> Iterator[tuple[datetime, dict[str, float]]]:
    if path.suffix.lower() == ".zip":
        import io

        with ZipFile(path) as archive:
            member = next(name for name in archive.namelist() if name.lower().endswith(".csv"))
            with archive.open(member) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as file:
                yield from metro_records(csv.DictReader(file))
    else:
        with path.open(encoding="utf-8-sig", newline="") as file:
            yield from metro_records(csv.DictReader(file))


def metro_records(records: Iterable[dict[str, str]]) -> Iterator[tuple[datetime, dict[str, float]]]:
    for record in records:
        yield (
            datetime.fromisoformat(record["timestamp"]),
            {label: float(record[column]) for column, label in METRO_COLUMNS.items()},
        )


def uconn_history(archive: ZipFile, member: str, hours: int) -> tuple[str, str, list[dict[str, Any]]]:
    import io
    from datetime import timedelta

    import h5py
    import numpy as np

    with h5py.File(io.BytesIO(archive.read(member)), "r") as data:
        asset_id = str(data.attrs["HashedAssetID"])
        machine_type = str(data.attrs["machine_type"])
        channels = [
            (node_name, channel_name, channel)
            for node_name, node in data.items()
            for channel_name, channel in node.items()
            if "timestamps" in channel and "values" in channel
        ]
        last_hour = max(
            int(np.max(channel["timestamps"][:])) // 3600
            for _, _, channel in channels
            if len(channel["timestamps"])
        )
        first_hour = max(0, last_hour - hours + 1)
        buckets: dict[int, dict[str, Any]] = {}
        for node_name, channel_name, channel in channels:
            timestamps = channel["timestamps"][:]
            values = channel["values"][:]
            mask = (timestamps >= first_hour * 3600) & np.isfinite(values)
            indexes = timestamps[mask] // 3600
            values = values[mask].astype(float)
            # Each source channel has independent timestamps. No synthetic alignment is performed.
            unit = str(channel.attrs.get("ChannelUnits", "unknown"))
            metric = f"{node_name}/{channel_name} ({unit})"
            for hour in np.unique(indexes):
                samples = values[indexes == hour]
                row = buckets.setdefault(
                    int(hour),
                    {
                        "observed_at": datetime(1970, 1, 1) + timedelta(hours=int(hour)),
                        "samples": 0,
                        "metrics": {},
                    },
                )
                row["samples"] += len(samples)
                row["metrics"][metric] = {
                    "mean": float(samples.mean()),
                    "min": float(samples.min()),
                    "max": float(samples.max()),
                    "count": len(samples),
                }
        return asset_id, machine_type, [buckets[hour] for hour in sorted(buckets)]


async def get_or_create(
    session: AsyncSession,
    code: str,
    name: str,
    source: str,
    workshop: str,
    source_ref: str | None = None,
    status: str = "unknown",
) -> Device:
    device = await session.scalar(select(Device).where(Device.code == code))
    if device is None:
        device = Device(
            code=code, name=name, source=source, source_ref=source_ref, workshop=workshop, status=status
        )
        session.add(device)
        await session.flush()
    elif device.source != source:
        raise ValueError(f"Device code {code} already belongs to another source")
    elif device.deleted_at is not None:
        raise ValueError(f"Device code {code} was deleted; use a new code")
    return device


async def save_history(
    factory: async_sessionmaker[AsyncSession],
    code: str,
    name: str,
    source: str,
    source_ref: str,
    rows: list[dict[str, Any]],
) -> None:
    if not rows:
        raise ValueError("No complete records found")
    async with factory.begin() as session:
        device = await get_or_create(session, code, name, source, "历史数据", source_ref)
        await session.execute(delete(DeviceTelemetry).where(DeviceTelemetry.device_id == device.id))
        session.add_all([DeviceTelemetry(device_id=device.id, **row) for row in rows])
    print(
        f"{code}: {len(rows)} hourly records, {sum(row['samples'] for row in rows)} samples, "
        f"{rows[0]['observed_at']} to {rows[-1]['observed_at']}"
    )


async def seed_simulations(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory.begin() as session:
        for index, (name, workshop, status) in enumerate(
            [
                ("模拟循环水泵", "模拟动力车间", "online"),
                ("模拟空压机", "模拟动力车间", "online"),
                ("模拟驱动电机", "模拟装配车间", "offline"),
                ("模拟冷却风机", "模拟机加车间", "online"),
            ],
            start=1,
        ):
            await get_or_create(session, f"ZH-S-{index:06d}", name, "simulated", workshop, status=status)
    print("Four simulated devices are available (ZH-S-000001 through ZH-S-000004)")


async def main(args: argparse.Namespace) -> None:
    engine = make_engine(get_settings().database_url.get_secret_value())
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        if args.simulate:
            await seed_simulations(factory)
        if args.metropt:
            await save_history(
                factory,
                "ZH-M-000001",
                "MetroPT-3 地铁空压机",
                "metropt",
                METROPT_URL,
                aggregate(metro_rows(args.metropt)),
            )
        if args.uconn:
            import hashlib

            with ZipFile(args.uconn) as archive:
                members = sorted(
                    name for name in archive.namelist() if name.startswith("Data/") and name.endswith(".h5")
                )
                if not members:
                    raise ValueError("No UConn asset HDF5 files found")
                for member in members:
                    asset_id, machine_type, rows = uconn_history(archive, member, args.uconn_hours)
                    number = int(hashlib.sha256(asset_id.encode()).hexdigest()[:12], 16) % 1000000
                    await save_history(
                        factory,
                        f"ZH-U-{number:06d}",
                        f"UConn {machine_type} {asset_id}"[:64],
                        "uconn",
                        UCONN_URL,
                        rows,
                    )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--metropt", type=Path, help="Official ZIP or CSV (a sample CSV can be imported too)")
    parser.add_argument("--uconn", type=Path, help="Official UConn Dataset.zip")
    parser.add_argument(
        "--uconn-hours", type=int, default=168, help="Import the last N elapsed hours per asset"
    )
    args = parser.parse_args()
    if args.uconn_hours < 1:
        parser.error("--uconn-hours must be positive")
    if not (args.simulate or args.metropt or args.uconn):
        parser.error("Select --simulate, --metropt or --uconn")
    asyncio.run(main(args))
