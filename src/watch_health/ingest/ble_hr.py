from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from watch_health.models import HealthBatch, MetricSample, MetricType
from watch_health.storage.repository import HealthRepository

HEART_RATE_SERVICE_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
HEART_RATE_MEASUREMENT_CHAR_UUID = "00002a37-0000-1000-8000-00805f9b34fb"

_NAME_HINTS = ("xiaomi", "watch", "mi ", "band", "redmi", "hr")


@dataclass(frozen=True, slots=True)
class HeartRateReading:
    """标准 Bluetooth SIG 0x2A37 心率测量解析结果。"""

    bpm: int
    contact_status: str
    energy_expended_kj: int | None = None
    rr_intervals_ms: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class BleDeviceInfo:
    """BLE 扫描发现的设备信息。"""

    name: str
    address: str
    rssi: int | None
    has_hr_service: bool
    service_uuids: tuple[str, ...] = ()


def parse_heart_rate_measurement(data: bytes | bytearray) -> HeartRateReading:
    """按 Bluetooth SIG Heart Rate Measurement (0x2A37) 规范解析原始字节。"""
    if len(data) < 2:
        raise ValueError(f"0x2A37 数据长度不足: {len(data)} 字节")

    flags = data[0]
    is_16_bit = bool(flags & 0x01)
    contact_bits = (flags >> 1) & 0x03
    has_energy = bool(flags & 0x08)
    has_rr = bool(flags & 0x10)

    contact_map = {
        0: "unsupported",
        1: "unsupported",
        2: "not_detected",
        3: "detected",
    }
    contact_status = contact_map[contact_bits]

    idx = 1
    if is_16_bit:
        if len(data) < idx + 2:
            raise ValueError("0x2A37 16-bit 心率字段不完整")
        bpm = int.from_bytes(data[idx : idx + 2], byteorder="little")
        idx += 2
    else:
        bpm = int(data[idx])
        idx += 1

    energy_kj: int | None = None
    if has_energy and len(data) >= idx + 2:
        energy_kj = int.from_bytes(data[idx : idx + 2], byteorder="little")
        idx += 2

    rr_ms: list[float] = []
    if has_rr:
        while len(data) >= idx + 2:
            raw_rr = int.from_bytes(data[idx : idx + 2], byteorder="little")
            rr_ms.append(round(raw_rr * 1000.0 / 1024.0, 1))
            idx += 2

    return HeartRateReading(
        bpm=bpm,
        contact_status=contact_status,
        energy_expended_kj=energy_kj,
        rr_intervals_ms=tuple(rr_ms),
    )


def _import_bleak():
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError as exc:
        raise RuntimeError(
            "使用蓝牙心率广播功能需要安装 bleak 依赖：\n"
            '  uv sync --extra ble  或  pip install -e ".[ble]"'
        ) from exc
    return BleakClient, BleakScanner


async def scan_heart_rate_devices(
    timeout: float = 6.0,
    show_all: bool = False,
) -> list[BleDeviceInfo]:
    """扫描附近 BLE 设备，优先筛出广播标准心率服务 (0x180D) 的手表/心率带。"""
    _, BleakScanner = _import_bleak()
    discovered = await BleakScanner.discover(timeout=timeout, return_adv=True)

    results: list[BleDeviceInfo] = []
    for device, adv in discovered.values():
        uuids = tuple(str(u).lower() for u in (adv.service_uuids or ()))
        has_hr = HEART_RATE_SERVICE_UUID in uuids or "180d" in uuids
        name = (device.name or adv.local_name or "").strip() or "(未命名设备)"
        name_lower = name.lower()
        name_matches = any(hint in name_lower for hint in _NAME_HINTS)

        if show_all or has_hr or name_matches:
            results.append(
                BleDeviceInfo(
                    name=name,
                    address=device.address,
                    rssi=adv.rssi,
                    has_hr_service=has_hr,
                    service_uuids=uuids,
                )
            )

    results.sort(
        key=lambda d: (
            0 if d.has_hr_service else 1,
            -(d.rssi if d.rssi is not None else -999),
            d.name,
        )
    )
    return results


async def stream_heart_rate(
    repository: HealthRepository | None = None,
    address: str | None = None,
    name_filter: str | None = None,
    scan_timeout: float = 8.0,
    duration_seconds: float | None = None,
    tz: timezone = timezone.utc,
    on_reading: Callable[[datetime, HeartRateReading], None] | None = None,
    person_id: int | None = None,
) -> int:
    """连接支持 0x180D/0x2A37 的蓝牙设备，实时接收心率并可选写入本地 SQLite。"""
    BleakClient, _ = _import_bleak()

    target_address = address
    target_name = address or "ble_device"
    if not target_address:
        devices = await scan_heart_rate_devices(timeout=scan_timeout, show_all=bool(name_filter))
        if name_filter:
            needle = name_filter.lower()
            matched = [d for d in devices if needle in d.name.lower()]
        else:
            matched = [d for d in devices if d.has_hr_service] or devices
        if not matched:
            raise RuntimeError(
                "未发现支持心率广播 (0x180D) 的蓝牙设备。"
                "请确认手表已开启“心率广播”，电脑蓝牙已开启，或先运行 `watch-health ble-scan --all` 查看设备地址。"
            )
        target_address = matched[0].address
        target_name = matched[0].name

    started_at = datetime.now(tz=timezone.utc)
    count = 0
    last_ts: datetime | None = None

    async with BleakClient(target_address, timeout=15.0) as client:
        if not client.is_connected:
            raise RuntimeError(f"无法连接到蓝牙设备: {target_name} ({target_address})")

        hr_char = client.services.get_characteristic(HEART_RATE_MEASUREMENT_CHAR_UUID)
        if hr_char is None:
            raise RuntimeError(
                f"设备 {target_name} ({target_address}) 未暴露标准心率特征 (0x2A37)。"
                "请确认手表端已开启“心率广播”开关（而非普通蓝牙连接）。"
            )

        def _handle_notify(_sender: object, payload: bytearray) -> None:
            nonlocal count, last_ts
            reading = parse_heart_rate_measurement(payload)
            now_utc = datetime.now(tz=timezone.utc)
            last_ts = now_utc
            count += 1

            if repository is not None:
                raw_meta = {
                    "contact": reading.contact_status,
                    "rr_ms": list(reading.rr_intervals_ms),
                    "energy_kj": reading.energy_expended_kj,
                }
                sample = MetricSample(
                    metric_type=MetricType.HEART_RATE,
                    timestamp=now_utc,
                    value=float(reading.bpm),
                    source="ble_hr_broadcast",
                    device_id=target_address,
                    raw_json=json.dumps(raw_meta, ensure_ascii=False),
                )
                repository.upsert_batch(HealthBatch(metrics=[sample], person_id=person_id))

            if on_reading is not None:
                on_reading(now_utc.astimezone(tz), reading)

        await client.start_notify(HEART_RATE_MEASUREMENT_CHAR_UUID, _handle_notify)
        try:
            if duration_seconds is not None and duration_seconds > 0:
                await asyncio.sleep(duration_seconds)
            else:
                while client.is_connected:
                    await asyncio.sleep(1.0)
        finally:
            if client.is_connected:
                await client.stop_notify(HEART_RATE_MEASUREMENT_CHAR_UUID)

    if repository is not None:
        repository.record_sync_run(
            source="ble_hr_broadcast",
            started_at=started_at,
            finished_at=datetime.now(tz=timezone.utc),
            status="success",
            records_ingested=count,
            cursor_at=last_ts,
            message=f"蓝牙心率广播接收完成（{target_name}），共记录 {count} 条心率采样",
            person_id=person_id,
        )
    return count
