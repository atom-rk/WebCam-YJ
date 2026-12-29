from __future__ import annotations

import logging
import re
import subprocess

logger = logging.getLogger(__name__)

_CONTROL_RE = re.compile(r"^\s+(\w+)\s+0x[0-9a-fA-F]+\s+\((int|bool|menu)\)\s*:\s*(.*)$")
_OPTION_RE = re.compile(r"^\s+(\d+):\s*(.+)$")


def _attr_int(text: str, name: str) -> int | None:
    match = re.search(r"\b" + re.escape(name) + r"=(-?\d+)", text)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def parse_v4l2_controls(output: str) -> list[dict[str, object]]:
    controls: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    group = ""
    for raw_line in output.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        if not raw_line[:1].isspace():
            stripped = line.strip()
            if stripped.lower().startswith("ioctl"):
                continue
            group = stripped
            current = None
            continue
        match = _CONTROL_RE.match(raw_line)
        if match:
            name, kind, rest = match.groups()
            value = _attr_int(rest, "value")
            default = _attr_int(rest, "default")
            min_value = _attr_int(rest, "min")
            max_value = _attr_int(rest, "max")
            step_value = _attr_int(rest, "step")
            flags: list[str] = []
            if "flags=" in rest:
                flags_text = rest.split("flags=", 1)[1]
                flags = [item.strip() for item in flags_text.split(",") if item.strip()]
            if kind == "bool":
                if min_value is None:
                    min_value = 0
                if max_value is None:
                    max_value = 1
                if step_value is None:
                    step_value = 1
            control: dict[str, object] = {
                "name": name,
                "group": group or "Controls",
                "type": kind,
                "value": value if value is not None else (default if default is not None else 0),
                "default": default if default is not None else 0,
                "min": min_value,
                "max": max_value,
                "step": step_value if step_value and step_value > 0 else 1,
                "flags": flags,
                "inactive": "inactive" in flags,
                "read_only": "read-only" in flags,
                "menu": [],
            }
            controls.append(control)
            current = control
            continue
        option = _OPTION_RE.match(raw_line)
        if option and current is not None and current.get("type") == "menu":
            menu = current.setdefault("menu", [])
            if isinstance(menu, list):
                menu.append({"value": int(option.group(1)), "label": option.group(2).strip()})
    return controls


def list_video_controls(device: str) -> dict[str, object]:
    command = ["v4l2-ctl", "-d", device, "--list-ctrls-menus"]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except FileNotFoundError:
        return {
            "available": False,
            "error": "v4l2-ctl 未安装（请安装 v4l-utils）",
            "device": device,
            "controls": [],
        }
    except Exception as exc:
        return {
            "available": False,
            "error": str(exc),
            "device": device,
            "controls": [],
        }
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout).strip() or f"v4l2-ctl 退出码 {completed.returncode}"
        return {
            "available": False,
            "error": message[:400],
            "device": device,
            "controls": [],
        }
    return {
        "available": True,
        "error": None,
        "device": device,
        "controls": parse_v4l2_controls(completed.stdout),
    }


def set_video_controls(device: str, values: dict[str, int]) -> dict[str, object]:
    if not values:
        raise ValueError("未提供要修改的控制项")
    current = list_video_controls(device)
    if not current.get("available"):
        raise ValueError(str(current.get("error") or "v4l2-ctl 不可用"))
    controls = current.get("controls") or []
    by_name = {str(item["name"]): item for item in controls if isinstance(item, dict)}
    pairs: list[tuple[str, int]] = []
    for name, raw_value in values.items():
        control = by_name.get(name)
        if control is None:
            raise ValueError("不支持的控制项：" + name)
        if control.get("read_only"):
            raise ValueError("控制项为只读：" + name)
        if isinstance(raw_value, bool):
            value = 1 if raw_value else 0
        elif isinstance(raw_value, (int, float)) and float(raw_value).is_integer():
            value = int(raw_value)
        else:
            raise ValueError("控制项值必须为整数：" + name)
        kind = control.get("type")
        if kind == "bool":
            if value not in (0, 1):
                raise ValueError("布尔控制项只能为 0 或 1：" + name)
        elif kind == "menu":
            menu = control.get("menu") or []
            allowed = {int(option["value"]) for option in menu if isinstance(option, dict)}
            if allowed and value not in allowed:
                raise ValueError("菜单值超出范围：" + name)
        else:
            min_value = control.get("min")
            max_value = control.get("max")
            step_value = control.get("step") or 1
            if isinstance(min_value, int) and value < min_value:
                raise ValueError("数值低于最小值：" + name)
            if isinstance(max_value, int) and value > max_value:
                raise ValueError("数值高于最大值：" + name)
            if isinstance(min_value, int) and isinstance(step_value, int) and step_value > 1:
                if (value - min_value) % step_value != 0:
                    raise ValueError("数值不符合步进：" + name)
        pairs.append((name, value))

    pairs.sort(key=lambda item: 0 if item[0] in {"auto_exposure", "white_balance_automatic"} else 1)
    ctrl_arg = ",".join(str(name) + "=" + str(value) for name, value in pairs)
    try:
        completed = subprocess.run(
            ["v4l2-ctl", "-d", device, "--set-ctrl=" + ctrl_arg],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ValueError("v4l2-ctl 未安装（请安装 v4l-utils）") from exc
    except Exception as exc:
        raise ValueError(str(exc)) from exc
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout).strip() or f"v4l2-ctl 退出码 {completed.returncode}"
        raise ValueError(message[:400])
    return list_video_controls(device)
