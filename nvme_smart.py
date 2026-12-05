# -*- coding: utf-8 -*-
"""NVMe 协议层 SMART 读取 · 鲸澜工作室
绕过 WMI，直接向 NVMe 控制器取 SMART/Health 日志。
只读查询（IOCTL_STORAGE_QUERY_PROPERTY），不发命令、不改盘、不触发自检。
需要管理员权限。
"""
import ctypes
import struct
from ctypes import wintypes

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400

PROP_STORAGE_DEVICE_PROTOCOL_SPECIFIC = 49
QUERY_STANDARD = 0
PROTOCOL_NVME = 3
NVME_DATA_TYPE_LOG_PAGE = 2
NVME_LOG_SMART_HEALTH = 0x02
LOG_SIZE = 512

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def _open_drive(index):
    path = "\\\\.\\PhysicalDrive%d" % index
    h = kernel32.CreateFileW(path, GENERIC_READ,
                             FILE_SHARE_READ | FILE_SHARE_WRITE,
                             None, OPEN_EXISTING, 0, None)
    if h == -1 or h is None:
        return None
    return h


def _close(h):
    try:
        kernel32.CloseHandle(h)
    except Exception:
        pass


def read_smart_log(index):
    """读第 index 块物理盘的 NVMe SMART log；不是 NVMe 或没有权限则返回 None"""
    h = _open_drive(index)
    if not h:
        return None
    try:
        # 输入缓冲：STORAGE_PROPERTY_QUERY(12) + STORAGE_PROTOCOL_SPECIFIC_DATA(40) + 512
        q_off = 12
        d_off = 40
        buf = ctypes.create_string_buffer(q_off + d_off + LOG_SIZE)

        # STORAGE_PROPERTY_QUERY
        struct.pack_into("<II", buf, 0,
                         PROP_STORAGE_DEVICE_PROTOCOL_SPECIFIC, QUERY_STANDARD)
        # STORAGE_PROTOCOL_SPECIFIC_DATA
        struct.pack_into("<IIIIIIIIII", buf, q_off,
                         PROTOCOL_NVME,          # ProtocolType
                         NVME_DATA_TYPE_LOG_PAGE,
                         NVME_LOG_SMART_HEALTH,  # ProtocolDataRequestValue
                         0,                      # SubValue
                         d_off,                  # ProtocolDataOffset
                         LOG_SIZE,               # ProtocolDataLength
                         0, 0, 0, 0)

        returned = wintypes.DWORD(0)
        ok = kernel32.DeviceIoControl(
            wintypes.HANDLE(h), IOCTL_STORAGE_QUERY_PROPERTY,
            buf, len(buf), buf, len(buf),
            ctypes.byref(returned), None)
        if not ok:
            return None

        data = buf.raw[q_off + d_off: q_off + d_off + LOG_SIZE]
        if len(data) < 160:
            return None
        return parse_smart(data)
    finally:
        _close(h)


def parse_smart(d):
    """按 NVMe 1.x 规范解析 SMART/Health Information Log"""
    def u128(off):
        return int.from_bytes(d[off:off + 16], "little")

    critical = d[0]
    temp_k = int.from_bytes(d[1:3], "little")
    avail = d[3]
    threshold = d[4]
    used = d[5]
    units_read = u128(32)
    units_written = u128(48)
    host_reads = u128(64)
    host_writes = u128(80)
    busy_time = u128(96)
    power_cycles = u128(112)
    power_hours = u128(128)
    unsafe_shutdowns = u128(144)
    media_errors = u128(160) if len(d) >= 176 else 0

    # NVMe 规范：1 data unit = 512,000 bytes
    written_tb = units_written * 512000 / 1e12
    read_tb = units_read * 512000 / 1e12

    return {
        "critical_warning": critical,
        "temp_c": temp_k - 273 if temp_k else None,
        "available_spare": avail,
        "spare_threshold": threshold,
        "percentage_used": used,        # 厂商报告的寿命消耗
        "power_on_hours": power_hours,  # 128 位原值（实际远小于 2^64）
        "power_cycles": power_cycles,
        "unsafe_shutdowns": unsafe_shutdowns,
        "media_errors": media_errors,
        "data_units_written": units_written,
        "data_units_read": units_read,
        "written_tb": round(written_tb, 2),
        "read_tb": round(read_tb, 2),
        "host_writes": host_writes,
        "host_reads": host_reads,
        "busy_minutes": busy_time,
    }
