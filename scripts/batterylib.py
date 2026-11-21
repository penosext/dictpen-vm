"""电池 sysfs 的纯逻辑：值推导、preset、读回比对、show 格式、uevent payload。

这里不碰文件/网络，只把「用户给了什么」变成「该往哪些属性写什么」，
以及把读回来的文本变成可打印的状态。真正的读写在 `scripts/dpctl.py` 的
`battery` 子命令里（走 `guest_run`，SSH 断了会落到串口）。

背景：开了 `[adapt].battery` 的机型，固件从 `/sys/class/power_supply/{battery,ac,usb,charger}`
读电量（`hal-battery` -> `libydhal_devices.so`），VM 里这份是 S00battery
用 tmpfs 造出来的。已实测：app 启动时读一次；运行中默认发事件会被 app 适配层
记录（`onBatteryChangedInfo` / `batteryInfoChange`），但部分机型的可见页面
没有电量 UI（机型/版本见 README《电源》）。
"""

import re

# 经验线性映射，非固件定义；仅用于让电量与电压自洽。
# 注意：冷启动默认值 80% / 4200000 不在这条映射上（S00battery 写死的）。
BASE_VOLTAGE_UV = 3_400_000
VOLTAGE_PER_PERCENT_UV = 8_000

VOLTAGE_MIN_UV = 3_000_000
VOLTAGE_MAX_UV = 4_500_000

DEFAULT_TEMP = 340          # 0.1 ℃，S00battery 缺 temp 时的补值

STATUS_VALUES = ("Charging", "Discharging", "Full", "Not charging")

# `dpctl battery preset <名>`：每个 preset 自带显式电压，不走推算。
PRESETS = {
    "low":      {"capacity": 15,  "status": "Discharging", "ac": False,
                 "voltage_now": 3_520_000},
    "full":     {"capacity": 100, "status": "Full",        "ac": True,
                 "voltage_now": 4_200_000},
    "charging": {"capacity": 50,  "status": "Charging",    "ac": True,
                 "voltage_now": 3_800_000},
    "critical": {"capacity": 5,   "status": "Discharging", "ac": False,
                 "voltage_now": 3_440_000},
}

BATTERY_DIR = "/sys/class/power_supply/battery"
EVENT_TOPIC = "uevent.power_supply.status"

# show 的字段顺序与标签（值取自各个 sysfs 文件）。
SHOW_FIELDS = (
    ("capacity",       "battery/capacity"),
    ("voltage_now",    "battery/voltage_now"),
    ("status",         "battery/status"),
    ("health",         "battery/health"),
    ("ac",             "ac/online"),
    ("usb",            "usb/online"),
    ("charger",        "charger/online"),
    ("charger_status", "charger/status"),
    ("temperature",    "battery/temp"),
)


def derive_voltage(capacity: int) -> int:
    """经验线性映射（uV）：3.4V + 0.008V/%；非固件定义。"""
    return BASE_VOLTAGE_UV + int(capacity) * VOLTAGE_PER_PERCENT_UV


def resolve_set(capacity=None, voltage=None, status=None, ac=None,
                current=None):
    """把 `set` 的入参补成一份完整写入计划。

    `current` 是读回来的当前状态（dict，键同 SHOW_FIELDS）。只有用户真的给了
    某个字段才覆盖它；没给就沿用当前值 —— 这样 `set --ac on` 不会把容量改掉。

    电压规则：只有「给了 capacity、没给 voltage」才按容量推算；其余情况保持
    当前电压（读回缺失时才退回推算）。

    返回 (values, note)：
      values 里除了用户字段，还带 ac/usb/charger 三个 online 与 charger_status；
      note 是「电压是推算出来的」这一句（只有推算时才有，否则为 ""）。
    """
    cur = dict(current or {})
    out = {}
    note = ""

    capacity_given = capacity is not None
    if capacity is None:
        capacity = _as_int(cur.get("capacity"), 80)
    capacity = _as_int(capacity, 80)
    if not 0 <= capacity <= 100:
        raise ValueError(f"capacity 必须在 0..100，收到 {capacity}")
    out["capacity"] = capacity

    if voltage is None:
        if capacity_given:
            voltage = derive_voltage(capacity)
            note = f"voltage_now={voltage}（由 capacity {capacity} 推算）"
        else:
            voltage = _as_int(cur.get("voltage_now"), 0)
            if voltage <= 0:
                voltage = derive_voltage(capacity)
                note = f"voltage_now={voltage}（由 capacity {capacity} 推算）"
    else:
        voltage = _as_int(voltage, 0)
        if not VOLTAGE_MIN_UV <= voltage <= VOLTAGE_MAX_UV:
            raise ValueError(
                f"voltage 必须在 {VOLTAGE_MIN_UV}..{VOLTAGE_MAX_UV} uV，"
                f"收到 {voltage}")
    out["voltage_now"] = voltage

    ac_given = ac is not None
    if not ac_given:
        ac = str(cur.get("ac") or "0") not in ("0", "", "None")

    # 设计规则：显式给了 --ac 而没给 status 时，按电源通路推断充放电状态
    # （--ac 同时写 ac/usb/charger 三条 online）；没给 --ac 时保持当前 status。
    # 显式 --status 永远优先。
    if status is None:
        if ac_given:
            status = "Charging" if ac else "Discharging"
        else:
            status = str(cur.get("status") or "Discharging")
    if status not in STATUS_VALUES:
        raise ValueError("status 只能是：" + " / ".join(STATUS_VALUES)
                         + f"，收到 {status}")
    out["status"] = status

    out["ac"] = bool(ac)
    out["usb"] = out["ac"]
    out["charger"] = out["ac"]
    # 充电器状态跟随电池状态：真机上拔掉充电器时 charger/status 也是 Discharging。
    out["charger_status"] = status
    return out, note


def zero_capacity_warning(values: dict) -> str:
    """capacity=0 且 AC/USB 都没接时给出的非阻断警告；其余情况返回空串。"""
    if _as_int(values.get("capacity"), -1) == 0 \
            and not values.get("ac") and not values.get("usb"):
        return ("警告：capacity=0 且充电器未接入，"
                "部分固件在 0% 时会关机，详见 README 电源节。")
    return ""


def preset_values(name: str) -> dict:
    """`preset <名>` -> 完整字段（显式电压，不做推算）。"""
    try:
        p = PRESETS[name]
    except KeyError:
        raise ValueError("preset 只能是：" + " / ".join(PRESETS) + f"，收到 {name}")
    return {
        "capacity": p["capacity"],
        "voltage_now": p["voltage_now"],
        "status": p["status"],
        "ac": p["ac"],
        "usb": p["ac"],
        "charger": p["ac"],
        "charger_status": p["status"],
    }


def read_script(base="/sys/class/power_supply") -> str:
    """一段 shell：缺电池目录先报 NO_BATTERY，否则逐行打印 key=value。

    只 echo 不 exit：串口回落时命令本身会被回显，`exit` 会把交互 shell 一起关掉。
    调用方要按"整行等于 NO_BATTERY"判断（回显里出现同名子串不算）。
    """
    parts = [f'[ -d {base}/battery ] || echo NO_BATTERY']
    for key, rel in SHOW_FIELDS:
        parts.append(f'printf "%s=" "{key}"; cat {base}/{rel} 2>/dev/null; echo')
    return "; ".join(parts)


def write_script(values: dict, base="/sys/class/power_supply") -> str:
    """生成写入脚本。顺序是 voltage → ac/usb → charger → status → capacity：
    先让电源通路自洽，再改电量，读的一方不会看到"边充边掉电"的中间态。

    temp 只**补建**（不存在才写 DEFAULT_TEMP），不覆盖已有值。
    """
    path = {
        "voltage_now": f"{base}/battery/voltage_now",
        "ac": f"{base}/ac/online",
        "usb": f"{base}/usb/online",
        "charger": f"{base}/charger/online",
        "charger_status": f"{base}/charger/status",
        "status": f"{base}/battery/status",
        "capacity": f"{base}/battery/capacity",
    }
    lines = [
        f'[ -d {base}/battery ] || echo NO_BATTERY',
        f'[ -f {base}/battery/temp ] || '
        f'printf "%s\\n" {DEFAULT_TEMP} > {base}/battery/temp',
    ]
    order = ("voltage_now", "ac", "usb", "charger", "charger_status",
             "status", "capacity")
    for key in order:
        value = values[key]
        if isinstance(value, bool):
            value = "1" if value else "0"
        lines.append(f'printf "%s\\n" "{value}" > {path[key]}')
    return "; ".join(lines)


def no_battery(text: str) -> bool:
    """输出里是否**整行**就是 NO_BATTERY（串口回显里出现子串不算）。"""
    return any(line.strip() == "NO_BATTERY" for line in (text or "").splitlines())


def parse_readback(text: str) -> dict:
    """把 `read_script` 的输出解析成 dict（值保留字符串，缺失为 ""）。"""
    out = {}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key in {k for k, _ in SHOW_FIELDS}:
            out[key] = value.strip()
    return out


def mismatches(written: dict, readback: dict) -> list:
    """写入值 vs 读回值：返回人类可读的不一致项（空列表 = 全对）。"""
    problems = []
    for key in ("capacity", "voltage_now", "status"):
        want = str(written[key])
        got = str(readback.get(key, ""))
        if want != got:
            problems.append(f"{key}: 写入 {want}，读回 {got or '(空)'}")
    for key in ("ac", "usb", "charger"):
        want = "1" if written[key] else "0"
        got = readback.get(key, "")
        if got != want:
            problems.append(f"{key}/online: 写入 {want}，读回 {got or '(空)'}")
    want = written["charger_status"]
    got = readback.get("charger_status", "")
    if got != want:
        problems.append(f"charger/status: 写入 {want}，读回 {got or '(空)'}")
    return problems


def format_show(reading: dict) -> str:
    """show 的输出：字段对齐，一眼能对完；缺失值显示 (缺)。"""
    labels = (
        ("capacity", "capacity"),
        ("voltage_now", "voltage_now"),
        ("status", "status"),
        ("health", "health"),
        ("ac", "ac/online"),
        ("usb", "usb/online"),
        ("charger", "charger/online"),
        ("charger_status", "charger/status"),
        ("temperature", "temperature"),
    )
    width = max(len(label) for _, label in labels)
    lines = []
    for key, label in labels:
        value = reading.get(key, "")
        lines.append(f"{(label + ':').ljust(width + 1)} {value if value != '' else '(缺)'}")
    return "\n".join(lines)


def event_payload(values: dict, temperature) -> str:
    r"""与真机 ueventmon 一致的事件体：status / capacity / temperature。

    temperature 必须来自 temp 文件的当前值（调用方读好传进来），不要写死。
    只接受 -?\d{1,4}；其余（空、非数字、注入串）一律退回 DEFAULT_TEMP。
    """
    temp = str(temperature if temperature is not None else "").strip()
    if not re.fullmatch(r"-?\d{1,4}", temp):
        temp = str(DEFAULT_TEMP)
    capacity = int(values["capacity"])
    status = values["status"]
    return ('{"status":"%s","capacity":%d,"temperature":%s}'
            % (status, capacity, temp))


def _as_int(value, default):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default
