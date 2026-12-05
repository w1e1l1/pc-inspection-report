# -*- coding: utf-8 -*-
"""只读 SMART / 掉电计数读取 · 鲸澜工作室
原则：
  1) 只读计数器，绝不发 SMART 自检/短测/长测命令；
  2) 不改硬盘任何状态，不写盘；
  3) 原始值原样呈现，不做进制/单位美化（换算值单独标注为"推断"）。
权限：需要管理员，否则返回 None 并标记 unavailable。
"""
import json, subprocess, ctypes

SENTINEL = (0xFFFFFFFF, 4294967295, 0xFFFF, 65535, -1)

FIELDS = (
    ("POH", "PowerOnHours"),
    ("PCC", "PowerCycleCount"),
    ("Wear", "Wear"),
    ("Temp", "Temperature"),
    ("ReadErr", "ReadErrorsTotal"),
    ("WriteErr", "WriteErrorsTotal"),
)

def _num(v):
    """返回 (值, 状态)：ok / unsupported / missing。
       哨兵值（-1、全 F）是固件表示「不支持」的占位，绝不能当 0 或 -1 显示。"""
    if v is None or v == "":
        return None, "missing"
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None, "missing"
    if n in SENTINEL:
        return None, "unsupported"
    return n, "ok"

PS = (
    "Get-PhysicalDisk | ForEach-Object { $d=$_; try { "
    "$c = $d | Get-StorageReliabilityCounter -ErrorAction Stop; "
    "[PSCustomObject]@{ Name=$d.FriendlyName; DeviceId=$d.DeviceId; Media=$d.MediaType; Size=$d.Size; "
    "POH=$c.PowerOnHours; PCC=$c.PowerCycleCount; Wear=$c.Wear; "
    "Temp=$c.Temperature; ReadErr=$c.ReadErrorsTotal; WriteErr=$c.WriteErrorsTotal } "
    "} catch { [PSCustomObject]@{ Name=$d.FriendlyName; Err=$_.Exception.Message } } "
    "} | ConvertTo-Json -Depth 3"
)

# 常见 NVMe/SATA 固态的标称 TBW（只用于把厂商报告的磨损百分比还原成大致写入量）
# 键为型号关键字，值 = {容量GB: TBW}
TBW_TABLE = [
    ("990 PRO",        {1000: 600, 2000: 1200, 4000: 2400}),
    ("980 PRO",        {250: 150, 500: 300, 1000: 600, 2000: 1200}),
    ("970 EVO",        {250: 150, 500: 300, 1000: 600, 2000: 1200}),
    ("SN850X",         {1000: 600, 2000: 1200, 4000: 2400}),
    ("SN770",          {500: 300, 1000: 600, 2000: 1200}),
    ("SN750",          {500: 300, 1000: 600, 2000: 1200}),
    ("RC20",           {500: 200, 1000: 400}),
    ("RC10",           {500: 200, 1000: 400}),
    ("PM9A1",          {512: 300, 1024: 600}),
    ("MZVLB",          {512: 300, 1024: 600}),
    ("S500",           {512: 300, 1024: 600}),
    ("S700",           {512: 300, 1024: 600}),
    ("NVME",           {1000: 600}),
]

# 常见型号的顺序读写标称速度（MB/s），只用于对照，不测速
SPEED_TABLE = [
    ("990 PRO",   (7450, 6900, "PCIe 4.0 x4")),
    ("980 PRO",   (7000, 5000, "PCIe 4.0 x4")),
    ("970 EVO",   (3500, 3300, "PCIe 3.0 x4")),
    ("970 PRO",   (3500, 2700, "PCIe 3.0 x4")),
    ("SN850X",    (7300, 6300, "PCIe 4.0 x4")),
    ("SN770",     (5150, 4900, "PCIe 4.0 x4")),
    ("SN750",     (3470, 3000, "PCIe 3.0 x4")),
    ("PM9A1",     (7000, 5000, "PCIe 4.0 x4")),
    ("MZVLB",     (3500, 3300, "PCIe 3.0 x4")),
    ("RC20",      (2100, 1700, "PCIe 3.0 x4")),
    ("RC10",      (1700, 1600, "PCIe 3.0 x4")),
    ("S500",      (3400, 2500, "PCIe 3.0 x4")),
    ("S700",      (3400, 2600, "PCIe 3.0 x4")),
]

def spec_speed(name, media="", bus=""):
    """型号优先；未收录时按接口给一个「参考值」，并明确标成参考"""
    up = (name or "").upper()
    for key, val in SPEED_TABLE:
        if key in up:
            return val
    m = str(media or "").upper()
    if "HDD" in m or "MECHANICAL" in m:
        return (190, 180, "机械盘参考")
    if str(bus) == "NVMe":
        return (3500, 3000, "型号未收录，NVMe 参考")
    if "SSD" in m:
        return (550, 520, "SATA 3.0 参考")
    return (0, 0, "")

def estimate_tbw(name, size_bytes):
    """按型号猜标称 TBW；猜不到就按 0.6TBW/GB 的保守经验值"""
    gb = (size_bytes or 0) / (1024 ** 3)
    up = (name or "").upper()
    for key, table in TBW_TABLE:
        if key in up:
            best = None
            for cap, tbw in sorted(table.items()):
                if best is None or abs(cap - gb) < abs(best[0] - gb):
                    best = (cap, tbw)
            if best:
                return best[1], "按型号表"
    return round(gb * 0.6), "按容量估算(0.6TBW/GB)"

def read_smart():
    """返回 {盘名: {...}}；无管理员权限时返回 None"""
    try:
        if ctypes.windll.shell32.IsUserAnAdmin() == 0:
            return None
    except Exception:
        return None
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + PS],
            capture_output=True, timeout=45, creationflags=0x08000000)
        txt = (r.stdout or b"").decode("utf-8", "ignore").strip()
        if not txt:
            return None
        data = json.loads(txt)
        if isinstance(data, dict):
            data = [data]
        out = {}
        for item in data:
            if not item or item.get("Err"):
                continue
            name = str(item.get("Name") or "")
            rec = {"Name": name, "DeviceId": item.get("DeviceId"),
                   "Media": item.get("Media"), "Size": item.get("Size"),
                   "_status": {}}
            for key, attr in FIELDS:
                val, st = _num(item.get(attr))
                # POH / PCC 为 0 在物理上不可能；那是固件返回的占位
                if key in ("POH", "PCC") and val == 0:
                    val, st = None, "unsupported"
                rec[key] = val
                rec["_status"][key] = st
            out[name] = rec

        # WMI 对部分 NVMe 盘不给通电时间，改走协议层直接读 SMART log
        try:
            import nvme_smart
        except Exception:
            nvme_smart = None
        if nvme_smart:
            for _name, _it in out.items():
                if _it.get("POH") is not None:
                    continue
                try:
                    nv = nvme_smart.read_smart_log(int(_it.get("DeviceId") or 0))
                except Exception:
                    nv = None
                if not nv:
                    continue
                for key, nvkey in (("POH", "power_on_hours"), ("PCC", "power_cycles"),
                                   ("Wear", "percentage_used"), ("Temp", "temp_c")):
                    v = nv.get(nvkey)
                    if v is None:
                        continue
                    _it[key] = v
                    _it["_status"][key] = "ok"
                _it["WrittenTB"] = nv.get("written_tb")
                _it["ReadTB"] = nv.get("read_tb")
                _it["UnsafeShutdowns"] = nv.get("unsafe_shutdowns")
                _it["Source"] = "NVMe协议层"
        return out or None
    except Exception:
        return None

def judge(item, tbw_nominal, new_machine=False):
    """把一块盘的计数器翻译成一句话结论。
    new_machine=True 时按「新机验货」标准：通电 2-50 小时、通电次数 <10。
    """
    name = item.get("Name")
    poh = item.get("POH")
    pcc = item.get("PCC")
    wear = item.get("Wear")
    flags, notes = [], []

    if pcc is not None:
        if pcc < 10:
            flags.append(("ok", "通电次数 %d 次，新货特征" % pcc))
        elif pcc < 100:
            flags.append(("warn", "通电次数 %d 次，轻度使用" % pcc))
        else:
            flags.append(("warn", "通电次数 %d 次" % pcc))

    if poh is not None:
        if new_machine:
            if 2 <= poh <= 50:
                flags.append(("ok", "通电 %d 小时，符合新机区间" % poh))
            else:
                flags.append(("bad", "通电 %d 小时，超出新机区间 2-50 小时" % poh))
        else:
            if poh <= 50:
                flags.append(("ok", "通电 %d 小时，接近全新" % poh))
            elif poh <= 5000:
                flags.append(("warn", "通电 %d 小时" % poh))
            else:
                flags.append(("bad", "通电 %d 小时，使用较久" % poh))
        # 通电次数与通电时间互相矛盾时单独提示
        if pcc is not None and pcc < 10 and poh > 100:
            notes.append("通电次数少但累计时间长，建议核对是否换过盘/刷过计数")

    if wear is not None:
        flags.append(("ok" if wear <= 5 else ("warn" if wear <= 30 else "bad"),
                      "厂商磨损计数 %d%%" % wear))
        if tbw_nominal:
            used = tbw_nominal * wear / 100.0
            notes.append("按标称 %.0f TBW 的 %.0f%% 推断已写入约 %.1f TB（推断值，非实测）"
                         % (tbw_nominal, wear, used))
    temp = item.get("Temp")
    if temp:
        notes.append("当前温度 %d C" % temp)
    return flags, notes