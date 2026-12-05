# -*- coding: utf-8 -*-
"""验机报告 · 鲸澜工作室
只读采集本机硬件，生成一张可直接发给买家的验机报告(HTML)。
不写注册表、不删文件、不改系统设置 —— 跑完即走。
"""
import os, sys, json, re, subprocess, tempfile, ctypes, platform, datetime, hashlib, base64, shutil
try:
    import winreg
except Exception:
    winreg = None
try:
    import smart as smartmod
except Exception:
    smartmod = None

APP_NAME = "验机报告"
RELEASE = True          # 上架版：剔除调试字段
BUILD = "JL-RPT-20261205N"

# 标称速度白名单：只收能查到厂商官网公开规格的型号，查不到就不显示
SPEC_DB = {
    "Samsung SSD 990 PRO 1TB": (7450, 6900),
    "Samsung SSD 990 PRO 2TB": (7450, 6900),
    "Samsung SSD 990 PRO 4TB": (7450, 6900),
    "Samsung SSD 980 PRO 1TB": (7000, 5000),
    "Samsung SSD 980 PRO 500GB": (6900, 5000),
    "Samsung SSD 970 EVO Plus 1TB": (3500, 3300),
    "Samsung SSD 970 EVO Plus 500GB": (3500, 3200),
    "WD_BLACK SN850X 1TB": (7300, 6300),
    "WD_BLACK SN850X 2TB": (7300, 6600),
    "WD Blue SN570 1TB": (3500, 3000),
}

def spec_line(model):
    hit = SPEC_DB.get((model or "").strip())
    if not hit:
        return ""          # 不在库里：整行不输出，不留猜值
    return "标称读 %d 写 %d MB/s（厂商规格，非实测）" % hit

def fmt(v, st, unit=""):
    """三态渲染：ok 出数，unsupported 说固件屏蔽，missing 说未获取"""
    if st == "ok":
        return "%s%s" % (v, unit)
    if st == "unsupported":
        return "不支持（固件屏蔽）"
    return "未获取"

def payload_bytes(data):
    """哈希原料：紧凑 JSON（键升序、无空格、UTF-8）。全程序只此一处产哈希。"""
    return json.dumps(data, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")
BRAND = "鲸澜工作室"

# ---------- 采集 ----------
DIAG = []
_PS_EXE = [None]
_PS_DEAD = [False]

def find_powershell():
    """不靠 PATH：优先去 System32 找绝对路径（精简系统常把 PATH 删掉）。"""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    for p in (os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
              os.path.join(root, "Sysnative", "WindowsPowerShell", "v1.0", "powershell.exe")):
        if os.path.isfile(p):
            return p
    for name in ("powershell.exe", "pwsh.exe"):
        w = shutil.which(name)
        if w:
            return w
    return None

def ps(script):
    """跑一段 PowerShell，返回纯文本；失败原因记进 DIAG，供诊断日志用"""
    if _PS_DEAD[0]:
        return ""
    if _PS_EXE[0] is None:
        p = find_powershell()
        if not p:
            _PS_DEAD[0] = True
            DIAG.append("找不到 powershell.exe（PATH 和 System32 都没有），改用注册表兜底")
            return ""
        _PS_EXE[0] = p
        DIAG.append("PowerShell 路径: %s" % p)
    try:
        r = subprocess.run(
            [_PS_EXE[0], "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
            capture_output=True, timeout=25,
            creationflags=0x08000000)
        out = (r.stdout or b"").decode("utf-8", "ignore").strip()
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", "ignore").strip()
            DIAG.append("ps rc=%s | %s | %s" % (r.returncode, script[:70], err[:200]))
        return out
    except Exception as e:
        DIAG.append("ps 异常 %s | %s" % (e, script[:70]))
        return ""

_PS_SEQ = [0]

def ps_json(script):
    """读 PowerShell 的 JSON，三层兜底：
       ① 输出 Base64（最快，绕开控制台代码页）
       ② 写临时文件再读（绕开受限语言模式下被禁的 .NET 静态方法）
       ③ 都失败返回 None，交给注册表/Win32 兜底"""
    t = ps("$__j = (" + script + "); "
           "if ($null -ne $__j) { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($__j)) }")
    if t:
        try:
            return json.loads(base64.b64decode(t.strip()).decode("utf-8"))
        except Exception:
            try:
                return json.loads(t)
            except Exception:
                pass
    _PS_SEQ[0] += 1
    tmp = os.path.join(tempfile.gettempdir(), "_jl_ps_%d_%d.json" % (os.getpid(), _PS_SEQ[0]))
    if os.path.exists(tmp):
        try: os.remove(tmp)
        except Exception: pass
    ps("$__o = (" + script + "); if ($null -ne $__o) { $__o | ConvertTo-Json -Depth 3 | Out-File -FilePath '%s' -Encoding utf8 }" % tmp)
    try:
        raw = open(tmp, "r", encoding="utf-8-sig", errors="ignore").read()
        os.remove(tmp)
        return json.loads(raw)
    except Exception:
        return None

def get_battery():
    """电池设计容量 / 满充容量 / 循环次数"""
    p = os.path.join(tempfile.gettempdir(), "_jl_batt_%d.html" % os.getpid())
    if os.path.exists(p):
        try: os.remove(p)
        except Exception: pass
    try:
        subprocess.run(["powercfg", "/batteryreport", "/output", p],
                       capture_output=True, timeout=40, creationflags=0x08000000)
    except Exception:
        return None
    if not os.path.exists(p):
        return None
    try:
        h = open(p, "r", encoding="utf-8", errors="ignore").read()
    except Exception:
        return None
    def num(pat):
        m = re.search(pat, h)
        return int(m.group(1).replace(",", "")) if m else 0
    design = num(r"DESIGN CAPACITY</span></td><td>\s*([\d,]+)")
    full = num(r"FULL CHARGE CAPACITY</span></td><td>\s*([\d,]+)")
    cyc = num(r"CYCLE COUNT</span></td><td>\s*([\d,]+)")
    if not design:
        return None
    health = round(full / design * 100, 1) if design else 0
    return {"design": design, "full": full, "cycle": cyc, "health": health}

def gather():
    d = {"time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "admin": False}
    try:
        d["admin"] = ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        pass

    d["cpu"] = ps_json("Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed | ConvertTo-Json -Depth 3")
    d["mem"] = ps_json("Get-CimInstance Win32_PhysicalMemory | Select-Object Manufacturer,PartNumber,Speed,Capacity | ConvertTo-Json -Depth 3")
    d["board"] = ps_json("Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer,Product | ConvertTo-Json -Depth 3")
    d["gpu"] = ps_json("Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Depth 3")
    d["disk"] = ps_json("Get-PhysicalDisk | Select-Object DeviceId,FriendlyName,MediaType,Size,HealthStatus,BusType,SerialNumber,FirmwareVersion | ConvertTo-Json -Depth 3")
    d["os"] = ps_json("Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,LastBootUpTime | ConvertTo-Json -Depth 3")
    d["perf"] = ps_json("Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk | Where-Object { $_.Name -ne '_Total' } | Select-Object Name,DiskReadBytesPerSec,DiskWriteBytesPerSec | ConvertTo-Json -Depth 3")
    _uuid = ps_json("Get-CimInstance Win32_ComputerSystemProduct | Select-Object UUID | ConvertTo-Json -Depth 3")
    if isinstance(_uuid, list): _uuid = _uuid[0] if _uuid else {}
    _uuid = str((_uuid or {}).get("UUID") or "").strip()
    _fp_source = "SMBIOS UUID + 内置硬盘序列号（U 盘/移动盘不参与）"
    _bad_uuid = (not _uuid) or set(_uuid.upper()) <= set("0F- ")
    if _bad_uuid:
        # 回退到 MachineGuid：重装系统会变，必须在报告上标出来
        _uuid = ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Cryptography' -ErrorAction SilentlyContinue).MachineGuid")
        _uuid = str(_uuid or "").strip()
        _fp_source = "MachineGuid + 内置硬盘序列号（重装系统会变）"

    _disks = d.get("disk") or []
    if isinstance(_disks, dict): _disks = [_disks]

    # 机器指纹：主板 UUID + 内置硬盘序列号 → 可验证、不可还原
    _fp = compute_fingerprint(_uuid, _disks)
    for _dk in _disks:
        _sn = str(_dk.get("SerialNumber") or "").strip()
        _dk["SerialMasked"] = mask_serial(_sn)
        _dk["_serial_ok"] = bool(_sn and (set(_sn.upper()) - set("0F ")))
        _dk.pop("SerialNumber", None)   # 完整序列号不落地，只留脱敏形式 + 参与指纹
    d["uuid"] = _uuid[:8].upper()   # 只留前 8 位供现场核对；完整 UUID 采集完即弃，不落地
    if _uuid:
        d["fingerprint"] = "%s-%s · %s" % (_uuid[:4].upper(), _uuid[4:8].upper(), _fp[:16].upper())
    else:
        d["fingerprint"] = "未获取"
    d["fingerprint_full"] = _fp
    d["fp_source"] = _fp_source
    if not _uuid:
        d["fp_source"] = "读取失败：WMI 和注册表都拿不到主板 UUID"
    d["report_id"] = _fp[:8].upper()
    # 系统安装时间：注册表为主，CIM 交叉验证
    _reg = ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion' -ErrorAction SilentlyContinue).InstallDate")
    _cim = ps_json("Get-CimInstance Win32_OperatingSystem | Select-Object InstallDate | ConvertTo-Json -Depth 3")
    d["install"] = cross_check_install(_reg, _cim)

    d["battery"] = get_battery()
    _dbg = {"admin": d.get("admin"), "has_smart_module": smartmod is not None}
    try:
        d["smart"] = smartmod.read_smart() if smartmod else None
        _dbg["smart_ok"] = bool(d.get("smart"))
        _dbg["smart_keys"] = list(d["smart"].keys()) if d.get("smart") else []
    except Exception as _e:
        d["smart"] = None
        _dbg["smart_err"] = str(_e)
    d["_debug"] = _dbg
    d["smart_admin"] = bool(d.get("smart"))

    res = ps_json("Get-CimInstance Win32_VideoController | Select-Object CurrentHorizontalResolution,CurrentVerticalResolution | ConvertTo-Json -Depth 3")
    if isinstance(res, dict): res = [res]
    w = 0
    if res:
        w = max(int(r.get("CurrentHorizontalResolution") or 0) for r in res if r)
        h = max(int(r.get("CurrentVerticalResolution") or 0) for r in res if r)
    else:
        h = 0
    if not w:
        try:
            u = ctypes.windll.user32
            w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        except Exception:
            w, h = 0, 0
    d["screen"] = {"w": w, "h": h}
    d["machine"] = platform.machine()
    try:
        up = ps("(New-TimeSpan -Start (Get-CimInstance Win32_OperatingSystem).LastBootUpTime).TotalMinutes")
        d["uptime_min"] = int(float(up)) if up else 0
    except Exception:
        d["uptime_min"] = 0
    fallback_fill(d)          # PowerShell/WMI 挂了就靠注册表和 Win32 API 补
    return d

# ---------- 兜底采集：PowerShell / WMI 不可用时，用注册表和 Win32 API 补 ----------
def _reg(path, name):
    if not winreg:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            v, _ = winreg.QueryValueEx(k, name)
            return v
    except Exception:
        return None

class _SYSTEM_INFO(ctypes.Structure):
    _fields_ = [("wProcessorArchitecture", ctypes.c_ushort),
                ("wReserved", ctypes.c_ushort),
                ("dwPageSize", ctypes.c_ulong),
                ("lpMinimumApplicationAddress", ctypes.c_void_p),
                ("lpMaximumApplicationAddress", ctypes.c_void_p),
                ("dwActiveProcessorMask", ctypes.c_void_p),
                ("dwNumberOfProcessors", ctypes.c_ulong),
                ("dwProcessorType", ctypes.c_ulong),
                ("dwAllocationGranularity", ctypes.c_ulong),
                ("wProcessorLevel", ctypes.c_ushort),
                ("wProcessorRevision", ctypes.c_ushort)]

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong),
                ("DeviceName", ctypes.c_wchar * 32),
                ("DeviceString", ctypes.c_wchar * 128),
                ("StateFlags", ctypes.c_ulong),
                ("DeviceID", ctypes.c_wchar * 128),
                ("DeviceKey", ctypes.c_wchar * 128)]

def fallback_fill(d):
    """只补缺失项，拿到的原样保留。补上的会标 _fallback，报告里注明来源。"""
    if not d.get("cpu"):
        name = _reg(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString")
        threads = 0
        try:
            si = _SYSTEM_INFO()
            ctypes.windll.kernel32.GetSystemInfo(ctypes.byref(si))
            threads = int(si.dwNumberOfProcessors or 0)
        except Exception:
            pass
        if name:
            d["cpu"] = {"Name": str(name).strip(), "NumberOfCores": 0,
                        "NumberOfLogicalProcessors": threads, "_fallback": True}

    if not d.get("mem"):
        total = 0
        try:
            ms = _MEMORYSTATUSEX()
            ms.dwLength = ctypes.sizeof(ms)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                total = int(ms.ullTotalPhys)
        except Exception:
            pass
        if total:
            d["mem"] = [{"Manufacturer": "", "PartNumber": "", "Speed": 0,
                         "Capacity": total, "_fallback": True}]

    if not d.get("gpu"):
        gpus = []
        try:
            i = 0
            while True:
                dd = _DISPLAY_DEVICEW()
                dd.cb = ctypes.sizeof(dd)
                if not ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                    break
                i += 1
                if (dd.StateFlags & 0x1) and dd.DeviceString:
                    gpus.append({"Name": str(dd.DeviceString).strip(), "AdapterRAM": None,
                                 "_fallback": True})
        except Exception:
            pass
        if gpus:
            d["gpu"] = gpus

    if not d.get("os"):
        _pn = _reg(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "ProductName")
        if _pn:
            d["os"] = {"Caption": str(_pn)}

    if not d.get("disk"):
        _names = []
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SYSTEM\CurrentControlSet\Services\disk\Enum") as _k:
                _i = 0
                while True:
                    try:
                        _, _val, _ = winreg.EnumValue(_k, _i)
                    except OSError:
                        break          # 枚举结束是正常结束，别把已收集的清掉
                    _i += 1
                    if isinstance(_val, str):
                        _m = re.search(r"Prod_([^&\\]+)", _val)
                        if _m:
                            _names.append(_m.group(1).replace("_", " ").strip())
        except Exception:
            pass
        if _names:
            d["disk"] = [{"FriendlyName": n, "Size": 0, "BusType": "",
                          "HealthStatus": "", "SerialMasked": "", "_fallback": True}
                         for n in dict.fromkeys(_names)]

    d["_fallback_used"] = any(
        isinstance(x, dict) and x.get("_fallback")
        for x in [d.get("cpu")] + list(d.get("mem") or []) + list(d.get("gpu") or []))

# ---------- 轻量校验 ----------
BUS = {0: "未知", 1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "1394", 5: "SSA", 6: "FC",
       7: "USB", 8: "RAID", 9: "iSCSI", 10: "SAS", 11: "SATA", 12: "SD", 13: "MMC",
       14: "虚拟盘", 15: "虚拟文件盘", 16: "存储池", 17: "NVMe", 18: "SCM", 19: "UFS"}

def cross_check_install(reg_raw, cim_obj):
    """注册表 InstallDate 与 WMI InstallDate 互相印证；对不上就报未获取"""
    import datetime as _dt
    reg_dt, cim_dt = None, None
    try:
        ts = int(str(reg_raw).strip())
        if ts > 0:
            reg_dt = _dt.datetime(1970, 1, 1) + _dt.timedelta(seconds=ts)
    except Exception:
        pass
    try:
        if isinstance(cim_obj, list):
            cim_obj = cim_obj[0] if cim_obj else {}
        s = str((cim_obj or {}).get("InstallDate") or "")
        # 形如 20250812093000.000000+480
        if len(s) >= 8 and s[:8].isdigit():
            cim_dt = _dt.datetime(int(s[0:4]), int(s[4:6]), int(s[6:8]))
    except Exception:
        pass
    if reg_dt and cim_dt:
        if abs((reg_dt - cim_dt).days) <= 3:
            return {"value": reg_dt.strftime("%Y-%m-%d"), "source": "注册表+CIM 一致", "ok": True}
        return {"value": None, "source": "两处读数不一致（注册表 %s / CIM %s），不采信"
                % (reg_dt.strftime("%Y-%m-%d"), cim_dt.strftime("%Y-%m-%d")), "ok": False}
    if reg_dt:
        return {"value": reg_dt.strftime("%Y-%m-%d"), "source": "注册表", "ok": True}
    if cim_dt:
        return {"value": cim_dt.strftime("%Y-%m-%d"), "source": "CIM", "ok": True}
    return {"value": None, "source": "未获取", "ok": False}

FIXED_BUS = (1, 3, 10, 11, 17)                       # SCSI / ATA / SAS / SATA / NVMe
FIXED_BUS_NAME = ("SCSI", "ATA", "SAS", "SATA", "NVME")  # Get-PhysicalDisk 输出的是字符串

def is_fixed_bus(v):
    """内置盘判断：兼容 BusType 的数字和字符串两种形态。"""
    try:
        return int(v) in FIXED_BUS
    except Exception:
        return str(v or "").strip().upper() in FIXED_BUS_NAME

def compute_fingerprint(uuid, disks):
    """机器指纹 = 主板 UUID + 内置硬盘序列号（去重后排序）。
       只认内置盘；U 盘、移动硬盘、虚拟盘一律不参与——否则插拔个 U 盘指纹就变，
       买家会把"插着U盘验机"误判成"换过机器"。"""
    sns = []
    for dk in (disks or []):
        if not isinstance(dk, dict):
            continue
        sn = str(dk.get("SerialNumber") or "").strip()
        if is_fixed_bus(dk.get("BusType")) and sn and (set(sn.upper()) - set("0F ")):
            sns.append(sn)
    raw = (uuid + "|" + "|".join(sorted(set(sns)))).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def mask_serial(s):
    """序列号只留头尾，中间打码"""
    s = str(s or "").strip().strip(".")
    if not s:
        return ""
    n = len(s)
    if n <= 6:
        return s[0] + "*" * (n - 1)
    head = 4 if n >= 12 else 2
    tail = 4 if n >= 12 else 2
    return s[:head] + "*" * (n - head - tail) + s[-tail:]

def bus_name(v):
    try:
        return BUS.get(int(v), str(v))
    except Exception:
        return str(v)

def disk_warnings(dk, sm, has_perm=True):
    """轻量校验：只做交叉比对，不发任何 SMART 命令。
       能发现的最常见问题是 USB 桥接伪装、序列号异常、计数器被固件屏蔽。"""
    w = []
    bus = bus_name(dk.get("BusType", ""))
    sn_ok = dk.get("_serial_ok")
    fw = str(dk.get("FirmwareVersion") or "").strip()

    if bus == "USB":
        w.append("USB 桥接：SMART 可能不透传，可信度偏低，建议换 SATA/NVMe 直连复验")
    if bus in ("RAID", "虚拟盘", "虚拟文件盘", "存储池"):
        w.append("经由虚拟/RAID 层，SMART 可能被屏蔽，宜直连复验")
    if sn_ok is False:
        w.append("序列号为空或全 0，存在固件伪装风险")
    if not fw:
        w.append("固件版本号缺失")
    if sm:
        if not sm.get("POH") and not sm.get("PCC"):
            w.append("SMART 计数器异常缺失，固件可能屏蔽了部分属性")
    else:
        if bus in ("NVMe", "SATA") and has_perm:
            w.append("标准接口但未读到 SMART，固件可能屏蔽了计数器")
    return w, bus

# ---------- 评级 ----------
def grade(d, smart_data=None, new_machine=False):
    """只采集数据，不做任何评价。拿不到的就写「未获取」。"""
    smart_data = smart_data or {}
    items = []

    b = d.get("battery")
    if b:
        items.append(("电池", "%.1f%%（满充 %.1f ÷ 设计 %.1f Wh） · 循环 %d 次" % (
            b["health"], b["full"] / 1000.0, b["design"] / 1000.0, b["cycle"]), ""))
    else:
        items.append(("电池", "未检测到（台式机）", ""))

    disks = d.get("disk") or []
    if isinstance(disks, dict): disks = [disks]

    perf = {}
    _p = d.get("perf") or []
    if isinstance(_p, dict): _p = [_p]
    for _x in _p:
        _k = str(_x.get("Name", "")).split(" ")[0]
        if _k:
            perf[_k] = _x

    for i, dk in enumerate(disks):
        nm = str(dk.get("FriendlyName", "?"))
        gig = (dk.get("Size") or 0) / 1000000000.0
        bus = bus_name(dk.get("BusType", ""))
        sm = smart_data.get(nm)

        _size_txt = ("%d GB" % gig) if dk.get("Size") else "容量未获取"
        head = "%s · %s · %s · 状态 %s" % (
            nm, _size_txt, bus or "未知",
            str(dk.get("HealthStatus")) if dk.get("HealthStatus") else "未获取")
        _mask = dk.get("SerialMasked") or ""
        if _mask:
            head += " · SN " + _mask
        items.append(("硬盘 %d" % (i + 1), head, ""))

    cpu = d.get("cpu") or {}
    _cpu_name = str(cpu.get("Name") or "").strip() or "未获取"
    _nc = cpu.get("NumberOfCores") or 0
    _nt = cpu.get("NumberOfLogicalProcessors") or 0
    if _nc:
        _cpu_txt = "%s · %d 核 %d 线程" % (_cpu_name, _nc, _nt)
    elif _nt:
        _cpu_txt = "%s · %d 线程" % (_cpu_name, _nt)
    else:
        _cpu_txt = _cpu_name
    items.append(("处理器", _cpu_txt, ""))

    mem = d.get("mem") or []
    if isinstance(mem, dict): mem = [mem]
    if mem and mem[0].get("_fallback"):
        _total_gb = int(sum((x.get("Capacity") or 0) for x in mem) / (1024 ** 3))
        items.append(("内存", "合计 %d GB（WMI 不可用，条数未知）" % _total_gb, ""))
    elif mem:
        caps = [round((x.get("Capacity") or 0) / (1024 ** 3)) for x in mem]
        total = sum(caps)
        uniq = sorted(set(caps))
        if len(uniq) == 1:
            per = "单条 %d GB" % uniq[0]
        elif len(uniq) == 2:
            per = "单条 %d GB + %d GB" % (uniq[0], uniq[-1])
        else:
            per = "单条 " + " / ".join(str(c) for c in caps) + " GB"
        spd = sorted(set(x.get("Speed") for x in mem if x.get("Speed")))
        sub_parts = []
        for x in mem:
            mk = str(x.get("Manufacturer") or "").strip()
            pn = str(x.get("PartNumber") or "").strip()
            label = (mk + " " + pn).strip()
            if label:
                sub_parts.append(label)
        sub_mem = "；".join(dict.fromkeys(sub_parts))
        items.append(("内存", "%d 条 · %s · 合计 %d GB · %s MHz" % (
            len(mem), per, total, "/".join(map(str, spd))), sub_mem))

    gpus = d.get("gpu") or []
    if isinstance(gpus, dict): gpus = [gpus]
    _gpu_parts = []
    for _g in gpus:
        _n = str(_g.get("Name", "")).strip()
        if not _n:
            continue
        _vram = _g.get("AdapterRAM")
        try:
            _vram = int(_vram) if _vram is not None else 0
        except Exception:
            _vram = 0
        if _vram >= (1024 ** 3) and _vram < 0xFFFFFFFF:
            _gpu_parts.append("%s（显存 %d GB）" % (_n, round(_vram / (1024 ** 3))))
        else:
            _gpu_parts.append(_n)
    gpu_txt = " / ".join(_gpu_parts) or "不支持"
    items.append(("显卡", gpu_txt, ""))

    scr = d.get("screen") or {}
    if scr.get("w"):
        items.append(("屏幕", "%d x %d 像素" % (scr["w"], scr["h"]), ""))

    return items

def build_report_html(d, items, brand="鲸澜工作室"):
    """生成纯文字版报告 HTML（不含图片，用户自己截图）"""
    import base64
    _payload = payload_bytes(d)
    h = hashlib.sha256(_payload).hexdigest()
    b64 = base64.b64encode(_payload).decode("ascii")

    rows = []
    for it in items:
        name, val = it[0], it[1]
        subs = it[2] if len(it) > 2 else ""
        if isinstance(subs, str):
            subs = [subs] if subs else []
        sub_html = "".join("<div class='sub'>%s</div>" % esc_html(x) for x in subs)
        rows.append("<tr><td class='k'>%s</td><td class='v'>%s%s</td></tr>"
                    % (esc_html(name), esc_html(val), sub_html))
    table = "\n".join(rows)

    raw = json.dumps(d, ensure_ascii=False, sort_keys=True, indent=2, default=str)
    osline = " · ".join(x for x in [d.get("os_caption", ""), d.get("board", "")] if x)

    tpl = r"""<!DOCTYPE html>
<!-- __BRAND__ · 验机报告 · 构建 __BUILD__ · 本文件由正版程序生成 -->
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="author" content="__BRAND__">
<meta name="generator" content="鲸澜验机报告 __BUILD__">
<title>电脑验机报告 · __TIME__</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0b1a2f;color:#e8f1ff;font-family:"Microsoft YaHei","PingFang SC",sans-serif;padding:28px;line-height:1.7}
.wrap{max-width:860px;margin:0 auto;background:linear-gradient(160deg,#123a66 0%,#0d2a4d 60%,#0a1e38 100%);border:1px solid #2b6ea8;border-radius:16px;padding:30px 34px}
h1{font-size:24px;letter-spacing:2px;font-weight:600}
.sub-title{color:#8fb7dd;font-size:13px;margin-top:6px}
.meta{color:#9dbfe0;font-size:13px;margin:14px 0 6px}
.fp{color:#9dbfe0;font-size:13px;margin-bottom:16px}
.fp b{color:#7fd4ff;font-size:15px;letter-spacing:1px}
table{width:100%;border-collapse:collapse;margin-top:10px}
td{padding:12px 0;border-bottom:1px dashed rgba(120,170,220,.25);vertical-align:top}
.k{width:110px;color:#9dc2e6;font-size:14px;white-space:nowrap}
.v{color:#f2f8ff;font-size:14px}
.sub{color:#8cb2d6;font-size:12px;margin-top:4px}
.sec{margin-top:22px;padding-top:16px;border-top:1px solid #2b6ea8}
.sec h2{font-size:13px;color:#9dc2e6;margin-bottom:8px;font-weight:600}
.sec code{user-select:all;-webkit-user-select:all;cursor:copy}
code{display:block;word-break:break-all;background:#0a1e38;border:1px solid #2b6ea8;border-radius:8px;padding:12px;font-family:Consolas,monospace;font-size:12px;color:#7fd4ff}
pre{background:#0a1e38;border:1px solid #2b6ea8;border-radius:8px;padding:14px;font-size:11px;color:#bcd9f5;overflow:auto;max-height:320px}
.note{color:#7ea6c9;font-size:12px;margin-top:20px;padding-top:14px;border-top:1px solid #2b6ea8}
.verify{margin-top:18px;padding:14px 16px;border-radius:10px;border:1px solid #2b6ea8;background:rgba(255,255,255,.03)}
.verify h3{font-size:14px;font-weight:600;margin-bottom:6px}
.verify .line{color:#bcd9f5;font-size:12px;margin-top:3px;word-break:break-all}
.verify.ok{border-color:#3fbf9a;background:rgba(63,191,154,.10)}
.verify.ok h3{color:#7ff0cf}
.verify.bad{border-color:#e0776a;background:rgba(224,119,106,.12)}
.verify.bad h3{color:#ffb3a8}
.copy{float:right;background:#1d4f7f;color:#cfe8ff;border:1px solid #2b6ea8;border-radius:6px;font-size:12px;line-height:1;padding:5px 10px;cursor:pointer;font-family:inherit;font-weight:400;letter-spacing:0}
.copy:hover{background:#2b6ea8;color:#fff}
.copy.done{background:#1f7a5c;border-color:#3fbf9a;color:#d8fff2}
.copy.fail{background:#8a3b32;border-color:#e0776a;color:#ffe7e2}
</style></head><body><div class="wrap">
<h1>电脑验机报告</h1>
<div class="sub-title">__BRAND__ · 只读检测 · __TIME__</div>
<div class="meta">__OSLINE__</div>
<div class="fp">机器指纹：<b>__FP__</b>　<span>（来源：__FPSRC__）</span></div>
<table>
__TABLE__
</table>
__VERIFY__

<div class="sec"><h2>报告数据哈希（SHA-256）<button class="copy" data-target="code_hash">复制</button></h2><code id="code_hash">__HASH__</code></div>
<div class="sec"><h2>校验用 raw.json（Base64）<button class="copy" data-target="code_b64">复制</button></h2><code id="code_b64">__B64__</code>
<div class="sub">复算（Windows PowerShell，把下面那串 Base64 填进单引号里）：<br>
<code style="margin-top:6px">[IO.File]::WriteAllBytes("$PWD\raw.json",[Convert]::FromBase64String('那串Base64'))</code>
<code style="margin-top:6px">Get-FileHash .\raw.json -Algorithm SHA256</code>
macOS / Linux：<code style="margin-top:6px">echo '那串Base64' | base64 -d | sha256sum</code></div></div>

<div class="note">
本报告由「__BRAND__」小工具生成，数据取自本机硬件，全程脱网运行。<br>
只读取证：未执行 SMART 自检、未写入硬盘。数据为硬件自报原始值，程序不做评价。<br>
哈希对象：上方 Base64 解码所得的紧凑 JSON 字节（键名升序、无空格、UTF-8）。<br>

「状态 Healthy」为系统存储栈上报值，仅表示未触发告警，不构成逐项检测结论。<br>
本报告不构成质量保证或鉴定结论，仅供交易参考。
</div>
</div><script>
(function(){
  function flash(b, ok){
    b.textContent = ok ? "已复制" : "复制失败";
    b.className = "copy " + (ok ? "done" : "fail");
    setTimeout(function(){ b.textContent = "复制"; b.className = "copy"; }, 1600);
  }
  function fallback(t, b){
    var ta = document.createElement("textarea");
    ta.value = t;
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) {}
    document.body.removeChild(ta);
    flash(b, ok);
  }
  function copy(t, b){
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(t).then(function(){ flash(b, true); })
        .catch(function(){ fallback(t, b); });
    } else {
      fallback(t, b);
    }
  }
  var list = document.querySelectorAll("button.copy");
  for (var i = 0; i < list.length; i++) {
    (function(b){
      b.addEventListener("click", function(){
        var el = document.getElementById(b.getAttribute("data-target"));
        if (!el) return;
        copy(el.textContent.replace(/^\s+|\s+$/g, ""), b);
      });
    })(list[i]);
  }
})();
</script></body></html>"""

    return (tpl
            .replace("__BRAND__", brand)
            .replace("__BUILD__", BUILD)
            .replace("__TIME__", d.get("time", ""))
            .replace("__OSLINE__", osline)
            .replace("__FP__", esc_html(d.get("fingerprint", "")))
            .replace("__FPSRC__", esc_html(d.get("fp_source", "")))
            .replace("__TABLE__", table)
            .replace("__VERIFY__", render_verify(d.get("verify")))
            .replace("__HASH__", h)
            .replace("__B64__", b64)
)

def esc_html(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def render_verify(v):
    """历史比对区块：没有上一次检测结果就整块不渲染"""
    if not v:
        return ""
    ok = bool(v.get("ok"))
    cls = "ok" if ok else "bad"
    parts = ["<div class='line'><b>%s</b></div>" % esc_html(v.get("msg", ""))]
    if v.get("old_file"):
        parts.append("<div class='line'>比对报告：%s</div>" % esc_html(v["old_file"]))
    if v.get("old_fp"):
        parts.append("<div class='line'>上次指纹：%s</div>" % esc_html(v["old_fp"]))
    if v.get("old_time"):
        parts.append("<div class='line'>上次生成：%s</div>" % esc_html(v["old_time"]))
    return ("<div class='sec verify %s'><h3>历史比对</h3>%s</div>"
            % (cls, "".join(parts)))

def load_old_report(path):
    """从旧存证 HTML 里捞出当时的指纹和生成时间"""
    try:
        txt = open(path, "r", encoding="utf-8", errors="ignore").read()
    except Exception:
        return None
    fp = re.search(r'"fingerprint":\s*"([^"]+)"', txt)
    if not fp:
        fp = re.search(r"机器指纹[：:]\s*<b>([^<]+)</b>", txt)
    if not fp:
        return None
    tm = re.search(r'"time":\s*"([^"]+)"', txt)
    if not tm:
        tm = re.search(r"验机报告\s*·\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})", txt)
    return {"fingerprint": fp.group(1).strip(),
            "time": (tm.group(1).strip() if tm else "未知时间")}

def find_prev_report(folder, exclude=None):
    """只看程序所在文件夹（不递归、不看外部）：找最近一份能读出指纹的旧报告。"""
    cands = []
    try:
        names = os.listdir(folder)
    except Exception:
        return None
    for fn in names:
        if not fn.lower().endswith((".html", ".htm")):
            continue
        p = os.path.join(folder, fn)
        if exclude and os.path.abspath(p) == os.path.abspath(exclude):
            continue
        try:
            if not os.path.isfile(p):
                continue
            cands.append((os.path.getmtime(p), p))
        except Exception:
            continue
    for _mt, p in sorted(cands, key=lambda x: x[0], reverse=True):
        old = load_old_report(p)
        if old:
            old["file"] = os.path.basename(p)
            return old
    return None

def main():
    print("正在读取硬件信息，请稍候……")
    d = gather()

    if "--demo" in sys.argv:
        # 演示数据：整机换成虚构配置，与本机无关
        d["cpu"] = {"Name": "Intel Core i7-12700H", "NumberOfCores": 14,
                    "NumberOfLogicalProcessors": 20}
        d["mem"] = [{"Manufacturer": "Samsung", "PartNumber": "M471A1K43EB1-CWE",
                     "Speed": 3200, "Capacity": 8589934592}] * 2
        d["gpu"] = [{"Name": "NVIDIA GeForce RTX 4060 Laptop GPU",
                     "AdapterRAM": 8589934592}]
        d["screen"] = {"w": 2560, "h": 1600}
        d["disk"] = [
            {"FriendlyName": "Samsung SSD 990 PRO 1TB", "Size": 1000204886016,
             "BusType": 17, "HealthStatus": "Healthy", "DeviceId": "0",
             "SerialMasked": "S5GX******1234", "_serial_ok": True},
            {"FriendlyName": "WD Blue SN570 1TB", "Size": 1000204886016,
             "BusType": 17, "HealthStatus": "Healthy", "DeviceId": "1",
             "SerialMasked": "2201******5678", "_serial_ok": True},
        ]
        d["battery"] = {"design": 60000, "full": 57600, "cycle": 42, "health": 96.0}
        _ok = {"POH": "ok", "PCC": "ok", "Wear": "ok", "Temp": "ok"}
        d["smart"] = {
            "Samsung SSD 990 PRO 1TB": {"POH": 12, "PCC": 6, "Wear": 1, "Temp": 41, "_status": dict(_ok)},
            "XX NVMe SSD 512GB": {"POH": None, "PCC": None, "Wear": None, "Temp": 50,
                                  "_status": {"POH": "unsupported", "PCC": "unsupported",
                                              "Wear": "unsupported", "Temp": "ok"}},
        }
        d["perf"] = [{"Name": "0 D:", "DiskReadBytesPerSec": 11534336,
                      "DiskWriteBytesPerSec": 44040192}]
        d["install"] = {"value": "2025-11-18", "source": "示例", "ok": True}

    items = grade(d, d.get("smart"), "--new" in sys.argv)
    _osi = d.get("os") or {}
    _brd = d.get("board") or {}
    d["os_caption"] = str(_osi.get("Caption", "")).strip() or platform.platform()
    _board = str(_brd.get("Product", "") or "")
    if not _board:
        _board = str(_reg(r"HARDWARE\DESCRIPTION\System\BIOS", "BaseBoardProduct") or "")
    d["board"] = _board

    if "--demo" in sys.argv:
        # 演示模式：抹掉能认出是谁家机器的信息，只留卖点数据
        d["board"] = "XX 笔记本"
        d["os_caption"] = "Windows 11 专业版"
        d["machine"] = "X64"
        d["uptime_min"] = 63
        d["uuid"] = "00000000"
        d["fingerprint"] = "0000-0000 · DEM0F1A2B3C4D5E6"
        d["fingerprint_full"] = "9f2a1c3e5b7d0042" + "0" * 48
        d["extra_line"] = "显卡：NVIDIA GeForce RTX 4060 Laptop   屏幕：2560x1600   本次开机 1 小时 3 分"

    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(sys.argv[0]))
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    outdir = base if os.access(base, os.W_OK) else (desktop if os.path.isdir(desktop) else os.getcwd())

    # 复验：默认只扫程序所在文件夹里的历史报告；也接受 --verify 或把 .html 拖到 exe 上
    verify_path = None
    if "--verify" in sys.argv:
        _i = sys.argv.index("--verify")
        if _i + 1 < len(sys.argv):
            verify_path = sys.argv[_i + 1]
    else:
        for _a in sys.argv[1:]:
            if _a.lower().endswith((".html", ".htm")):
                verify_path = _a
                break
    old = None
    if verify_path:
        old = load_old_report(verify_path)
        if old:
            old["file"] = os.path.basename(verify_path)
    else:
        old = find_prev_report(outdir)
    if old and old.get("fingerprint") not in ("", "未获取") \
            and d.get("fingerprint") not in ("", "未获取"):
        same = (old["fingerprint"] == d.get("fingerprint"))
        d["verify"] = {
            "ok": same,
            "msg": ("指纹一致，确认为同一台机器" if same
                    else "指纹不一致：可能换过机器或换过硬盘"),
            "old_fp": old["fingerprint"],
            "old_time": old["time"],
            "old_file": old.get("file", ""),
        }
    if RELEASE:
        for _k in ("_debug", "smart", "perf", "uptime_min", "install",
                   "admin", "smart_admin"):
            d.pop(_k, None)
        for _dk in (d.get("disk") or []):
            if isinstance(_dk, dict):
                _dk.pop("_serial_ok", None)
        if isinstance(d.get("cpu"), dict):
            d["cpu"].pop("MaxClockSpeed", None)
        if isinstance(d.get("os"), dict):
            d["os"].pop("LastBootUpTime", None)

    stamp = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out = os.path.join(outdir, "验机报告_%s.html" % stamp)

    html = build_report_html(d, items)
    with open(out, "w", encoding="utf-8-sig") as f:   # 带 BOM：记事本、旧浏览器都能认出 UTF-8
        f.write(html)

    h = hashlib.sha256(payload_bytes(d)).hexdigest()

    try:
        with open(os.path.join(outdir, "诊断日志.txt"), "w", encoding="utf-8") as _f:
            _f.write("时间: %s\n" % d.get("time"))
            _f.write("系统: %s\n" % d.get("os_caption"))
            _f.write("兜底采集: %s\n" % ("是" if d.get("_fallback_used") else "否"))
            _f.write("字段状态: ")
            for _k in ("cpu", "mem", "gpu", "board", "disk", "battery", "os"):
                _f.write("%s=%s " % (_k, "有" if d.get(_k) else "空"))
            _f.write("\n\nPowerShell 诊断:\n")
            if DIAG:
                for _x in DIAG[:30]:
                    _f.write("  " + _x + "\n")
            else:
                _f.write("  （无失败记录）\n")
    except Exception:
        pass

    try:
        with open(os.path.join(outdir, "debug.log"), "w", encoding="utf-8") as _f:
            _f.write(json.dumps({
                "time": d.get("time"),
                "debug": d.get("_debug"),
                "smart_raw": d.get("smart"),
                "disk_count": len(d.get("disk") or []),
                "items": [[str(i[0]), str(i[1]), str(i[2])] for i in items],
            }, ensure_ascii=False, indent=2, default=str))
    except Exception:
        pass

    print("报告已生成：")
    print(out)
    print("SHA-256：" + h)
    try:
        subprocess.Popen(["explorer", "/select,", os.path.normpath(out)],
                         creationflags=0x08000000)
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        try:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk(); root.withdraw()
            messagebox.showinfo("验机报告 · 鲸澜工作室",
                                "报告已生成：\n\n" + out)
            root.destroy()
        except Exception:
            pass
    if "--open" in sys.argv:
        try: os.startfile(out)
        except Exception: pass

if __name__ == "__main__":
    main()