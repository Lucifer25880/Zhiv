"""Physical-inspired device profiles and a bounded simulation history."""

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from math import sin
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class Profile:
    name: str
    area: str
    target_name: str
    unit: str
    minimum: float
    maximum: float
    nominal: float
    sensors: dict[str, tuple[float, float]]


PROFILES = {
    "pump": Profile(
        "离心泵",
        "动力站",
        "流量",
        "m³/h",
        20,
        160,
        90,
        {
            "flow_m3_h": (90, 0),
            "discharge_pressure_bar": (5.2, 0),
            "suction_pressure_bar": (1.5, 0),
            "bearing_temperature_c": (52, 24),
            "vibration_mm_s": (2.4, 0),
            "motor_current_a": (22, 0),
        },
    ),
    "compressor": Profile(
        "螺杆空压机",
        "动力站",
        "排气压力",
        "bar",
        4,
        10,
        7,
        {
            "discharge_pressure_bar": (7, 0),
            "oil_temperature_c": (75, 24),
            "air_flow_m3_min": (8, 0),
            "motor_current_a": (38, 0),
            "vibration_mm_s": (2.1, 0),
        },
    ),
    "motor": Profile(
        "驱动电机",
        "装配线",
        "转速",
        "rpm",
        300,
        1800,
        1450,
        {
            "speed_rpm": (1450, 0),
            "winding_temperature_c": (62, 24),
            "motor_current_a": (18, 0),
            "torque_nm": (95, 0),
            "vibration_mm_s": (1.8, 0),
        },
    ),
    "fan": Profile(
        "离心风机",
        "通风站",
        "转速",
        "rpm",
        300,
        2200,
        1450,
        {
            "speed_rpm": (1450, 0),
            "air_flow_m3_h": (5400, 0),
            "static_pressure_pa": (850, 0),
            "bearing_temperature_c": (45, 24),
            "vibration_mm_s": (1.6, 0),
            "motor_current_a": (9, 0),
        },
    ),
    "conveyor": Profile(
        "输送机",
        "物流线",
        "带速",
        "m/s",
        0.1,
        2.5,
        1.2,
        {
            "belt_speed_m_s": (1.2, 0),
            "throughput_items_min": (36, 0),
            "belt_tension_n": (450, 70),
            "motor_current_a": (8, 0),
            "gearbox_temperature_c": (48, 24),
        },
    ),
    "heat_exchanger": Profile(
        "板式换热器",
        "热工站",
        "出口温度",
        "°C",
        35,
        75,
        55,
        {
            "inlet_temperature_c": (78, 24),
            "outlet_temperature_c": (55, 24),
            "flow_m3_h": (38, 0),
            "pressure_drop_bar": (0.5, 0),
            "heat_transfer_kw": (115, 0),
        },
    ),
    "cnc": Profile(
        "数控加工中心",
        "机加线",
        "主轴转速",
        "rpm",
        500,
        12000,
        6000,
        {
            "spindle_speed_rpm": (6000, 0),
            "spindle_temperature_c": (49, 24),
            "spindle_load_pct": (55, 0),
            "feed_mm_min": (1100, 0),
            "vibration_mm_s": (1.7, 0),
        },
    ),
    "robot": Profile(
        "工业机器人",
        "装配线",
        "速度倍率",
        "%",
        10,
        100,
        70,
        {
            "speed_pct": (70, 0),
            "cycle_time_s": (18, 0),
            "joint_temperature_c": (44, 24),
            "motor_current_a": (11, 0),
            "position_error_mm": (0.12, 0),
        },
    ),
}
FAULTS = ("overheat", "overload", "vibration", "leak", "sensor_failure")
TARGET_METRICS = {
    "pump": "flow_m3_h",
    "compressor": "discharge_pressure_bar",
    "motor": "speed_rpm",
    "fan": "speed_rpm",
    "conveyor": "belt_speed_m_s",
    "heat_exchanger": "outlet_temperature_c",
    "cnc": "spindle_speed_rpm",
    "robot": "speed_pct",
}


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: float = Field(allow_inf_nan=False)
    load_pct: float = Field(ge=0, le=100, allow_inf_nan=False)


@dataclass
class Machine:
    code: str
    kind: str
    index: int
    running: bool
    parameters: Parameters
    fault: str | None = None
    acknowledged: bool = False
    output: dict[str, float] = field(default_factory=dict)
    history: deque[dict[str, object]] = field(default_factory=lambda: deque(maxlen=1800))
    events: deque[dict[str, object]] = field(default_factory=lambda: deque(maxlen=100))
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    cycles: int = 0
    runtime_seconds: int = 0

    @property
    def profile(self) -> Profile:
        return PROFILES[self.kind]

    @property
    def supported_faults(self) -> tuple[str, ...]:
        sensors = self.profile.sensors.keys()
        return tuple(
            fault
            for fault in FAULTS
            if fault == "sensor_failure"
            or (fault == "overheat" and any("temperature" in key for key in sensors))
            or (
                fault == "overload"
                and any(part in key for key in sensors for part in ("current", "load", "torque"))
            )
            or (
                fault == "vibration"
                and any(part in key for key in sensors for part in ("vibration", "error", "tension"))
            )
            or (fault == "leak" and any(part in key for key in sensors for part in ("pressure", "flow")))
        )

    def event(self, action: str, text: str) -> None:
        self.events.appendleft({"time": datetime.now(UTC).isoformat(), "action": action, "message": text})

    def snapshot(self) -> dict[str, object]:
        return {
            "code": self.code,
            "name": f"{self.profile.name} {self.index:02d}",
            "workshop": self.profile.area,
            "type": self.kind,
            "status": "online" if self.running else "offline",
            "condition": "fault" if self.fault else "normal",
            "fault": self.fault,
            "updated_at": self.updated_at,
            "runtime_seconds": self.runtime_seconds,
            "cycles": self.cycles,
            "parameters": self.parameters.model_dump(),
            "target_label": self.profile.target_name,
            "target_unit": self.profile.unit,
            "target_min": self.profile.minimum,
            "target_max": self.profile.maximum,
            "metrics": self.output.copy(),
            "environment": "simulation",
            "supported_faults": self.supported_faults,
        }

    def tick(self) -> None:
        self.cycles += 1
        if self.running:
            self.runtime_seconds += 1
        self.updated_at = datetime.now(UTC).isoformat()
        phase = sin(monotonic() / 9 + self.index)
        ratio = self.parameters.target / self.profile.nominal
        load = self.parameters.load_pct / 75
        metrics: dict[str, float] = {}
        for key, (normal, idle) in self.profile.sensors.items():
            desired = idle
            if self.running:
                if key == TARGET_METRICS[self.kind]:
                    desired = self.parameters.target * (1 + 0.012 * phase)
                else:
                    desired = idle + (normal - idle) * (0.65 + 0.35 * load) * (0.75 + 0.25 * ratio)
                    desired *= 1 + 0.02 * phase
                if self.fault == "overheat" and "temperature" in key:
                    desired += 35
                if self.fault == "overload" and ("current" in key or "load" in key or "torque" in key):
                    desired *= 1.7
                if self.fault == "vibration" and ("vibration" in key or "error" in key or "tension" in key):
                    desired *= 4
                if self.fault == "leak" and ("pressure" in key or "flow" in key):
                    desired *= 0.55
            if self.fault == "sensor_failure" and key == TARGET_METRICS[self.kind]:
                continue
            previous = self.output.get(key, idle)
            metrics[key] = round(previous + (desired - previous) * 0.3, 3)
        self.output = metrics
        self.history.append(
            {
                "observed_at": self.updated_at,
                "samples": 1,
                "metrics": {k: {"mean": v, "min": v, "max": v} for k, v in metrics.items()},
            }
        )


class Fleet:
    def __init__(self) -> None:
        self.devices: dict[str, Machine] = {}
        for kind_index, (kind, profile) in enumerate(PROFILES.items()):
            for index in range(1, 5):
                code = f"ZH-G-{kind_index * 4 + index:06d}"
                machine = Machine(
                    code, kind, index, index != 4, Parameters(target=profile.nominal, load_pct=75)
                )
                machine.tick()
                self.devices[code] = machine

    def add(self, kind: str) -> Machine:
        profile = PROFILES[kind]
        index = 1 + sum(machine.kind == kind for machine in self.devices.values())
        code = f"ZH-G-{len(self.devices) + 1:06d}"
        machine = Machine(code, kind, index, False, Parameters(target=profile.nominal, load_pct=75))
        machine.tick()
        self.devices[code] = machine
        return machine
