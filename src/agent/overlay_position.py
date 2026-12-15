"""战斗提示悬浮窗的位置偏好校验与屏幕定位计算。

这里只做纯逻辑（不依赖 Qt）：把用户保存的屏幕标识和 0..1 比例转换成
availableGeometry 逻辑坐标，同时兼容旧 config.yaml 的 x/y 定位规则。
"""
from __future__ import annotations

import hashlib
from typing import Any

PRIMARY_SCREEN = "primary"
_MAX_SCREEN_KEY = 256


def normalize_overlay_position(raw: Any) -> dict[str, Any] | None:
    """校验并返回 ``{"screen": str, "x": 0..1, "y": 0..1}``；坏值整体回落 None。"""
    if not isinstance(raw, dict):
        return None
    screen = raw.get("screen")
    if not isinstance(screen, str):
        return None
    screen = screen.strip()
    if not screen or len(screen) > _MAX_SCREEN_KEY:
        return None
    coords: list[float] = []
    for key in ("x", "y"):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not 0 <= value <= 1:
            return None
        coords.append(float(value))
    return {"screen": screen, "x": coords[0], "y": coords[1]}


def _rect_tuple(value: Any) -> tuple[int, int, int, int] | None:
    if value is None:
        return None
    if isinstance(value, (tuple, list)):
        if len(value) != 4:
            return None
        parts = value
    else:
        parts = (value.left(), value.top(), value.width(), value.height())
    try:
        left, top, width, height = (int(part) for part in parts)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return left, top, width, height


def available_rect(screen: Any) -> tuple[int, int, int, int] | None:
    if screen is None:
        return None
    return _rect_tuple(screen.availableGeometry())


def screen_geometry_rect(screen: Any) -> tuple[int, int, int, int] | None:
    if screen is None:
        return None
    return _rect_tuple(screen.geometry())


def screen_name(screen: Any) -> str:
    if screen is None:
        return ""
    return str(screen.name() or "").strip()


def screen_serial(screen: Any) -> str:
    if screen is None:
        return ""
    return str(screen.serialNumber() or "").strip()


def screen_model(screen: Any) -> str:
    if screen is None:
        return ""
    manufacturer = str(screen.manufacturer() or "").strip()
    model = str(screen.model() or "").strip()
    return " ".join(part for part in (manufacturer, model) if part)


def screen_resolution(screen: Any) -> tuple[int, int] | None:
    rect = screen_geometry_rect(screen) or available_rect(screen)
    return (rect[2], rect[3]) if rect is not None else None


def screen_identity(screen: Any) -> str:
    """持久化用的屏幕标识：序列号摘要，否则稳定名称（不依赖原点）。"""
    serial = screen_serial(screen)
    if serial:
        digest = hashlib.sha256(serial.encode("utf-8")).hexdigest()
        return f"serial:{digest}"
    name = screen_name(screen) or "display"
    prefix = "display:"
    if len(name) > _MAX_SCREEN_KEY - len(prefix):
        name = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return f"{prefix}{name}"


def _duplicate_key(base: str, suffix: str) -> str:
    if len(base) + len(suffix) <= _MAX_SCREEN_KEY:
        return base + suffix
    prefix = base.partition(":")[0] or "screen"
    base_digest = hashlib.sha256(base.encode("utf-8")).hexdigest()
    suffix_digest = hashlib.sha256(suffix.encode("utf-8")).hexdigest()
    return f"{prefix}:{base_digest}@{suffix_digest}"


def screen_keys(screens: list[Any]) -> list[str]:
    """屏幕上所有可用标识；重名屏用可复现后缀（原点）区分。"""
    bases = [screen_identity(screen) for screen in screens]
    totals: dict[str, int] = {}
    for base in bases:
        totals[base] = totals.get(base, 0) + 1
    seen: dict[str, int] = {}
    keys: list[str] = []
    for screen, base in zip(screens, bases):
        if totals[base] == 1:
            keys.append(base)
            continue
        rect = screen_geometry_rect(screen) or available_rect(screen)
        origin = f"{rect[0]},{rect[1]}" if rect is not None else "0,0"
        identity = f"{base}@{origin}"
        count = seen.get(identity, 0) + 1
        seen[identity] = count
        suffix = f"@{origin}" if count == 1 else f"@{origin}#{count}"
        keys.append(_duplicate_key(base, suffix))
    return keys


def find_screen_by_key(key: str, screens: list[Any]) -> Any | None:
    for candidate, candidate_key in zip(screens, screen_keys(screens)):
        if candidate_key == key and available_rect(candidate) is not None:
            return candidate
    return None


def choose_primary_screen(screens: list[Any], primary: Any | None) -> Any | None:
    if primary is not None and available_rect(primary) is not None:
        return primary
    for screen in screens:
        if available_rect(screen) is not None:
            return screen
    return primary


def place_fraction(available: tuple[int, int, int, int],
                   card_size: tuple[int, int], x: float, y: float) -> tuple[int, int]:
    """按可移动空间比例定位：0 左/上，1 右/下。"""
    left, top, width, height = available
    card_w, card_h = max(0, int(card_size[0])), max(0, int(card_size[1]))
    free_w = max(0, width - card_w)
    free_h = max(0, height - card_h)
    fx = min(1.0, max(0.0, float(x)))
    fy = min(1.0, max(0.0, float(y)))
    return left + int(round(free_w * fx)), top + int(round(free_h * fy))


def fraction_from_point(available: tuple[int, int, int, int],
                        card_size: tuple[int, int], px: int, py: int) -> tuple[float, float]:
    left, top, width, height = available
    card_w, card_h = max(0, int(card_size[0])), max(0, int(card_size[1]))
    free_w = max(0, width - card_w)
    free_h = max(0, height - card_h)
    fx = 0.0 if free_w <= 0 else (int(px) - left) / free_w
    fy = 0.0 if free_h <= 0 else (int(py) - top) / free_h
    return min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))


def _contains(rect: tuple[int, int, int, int], px: int, py: int) -> bool:
    left, top, width, height = rect
    return left <= px < left + width and top <= py < top + height


def _clamp_point(rect: tuple[int, int, int, int], card_size: tuple[int, int],
                 px: int, py: int) -> tuple[int, int]:
    left, top, width, height = rect
    card_w, card_h = max(0, int(card_size[0])), max(0, int(card_size[1]))
    x = min(max(int(px), left), left + max(0, width - card_w))
    y = min(max(int(py), top), top + max(0, height - card_h))
    return x, y


def legacy_placement(available: tuple[int, int, int, int],
                     card_size: tuple[int, int], x: int, y: int) -> tuple[int, int]:
    """原先的逻辑：x/y < 0 时贴主屏右缘偏上；这里补上越界保护。"""
    left, top, width, height = available
    card_w, card_h = max(0, int(card_size[0])), max(0, int(card_size[1]))
    px = int(x) if x >= 0 else left + width - card_w - 12
    preferred_y = top + height // 4
    bottom_y = max(top, top + height - card_h - 12)
    py = int(y) if y >= 0 else min(preferred_y, bottom_y)
    return _clamp_point((left, top, width, height), card_size, px, py)


def resolve_legacy_position(x: int, y: int, card_size: tuple[int, int],
                            screens: list[Any], primary: Any | None
                            ) -> tuple[Any | None, tuple[int, int, int, int] | None, int | None, int | None]:
    """返回旧 config x/y 对应的 (screen, available_rect, px, py)。"""
    screens = list(screens or ())
    target = choose_primary_screen(screens, primary)
    rect = available_rect(target)
    if rect is None:
        return target, None, None, None
    # config 默认 -1/-1 仍是旧的自动定位；其余坐标如果落在任一块屏幕的
    # availableGeometry 内（包括负坐标副屏），按合法显式坐标兼容处理。
    if x != -1 and y != -1:
        for screen in screens:
            candidate = available_rect(screen)
            if candidate is not None and _contains(candidate, x, y):
                px, py = _clamp_point(candidate, card_size, x, y)
                return screen, candidate, px, py
        if x >= 0 and y >= 0:
            px, py = _clamp_point(rect, card_size, x, y)
            return target, rect, px, py
        px, py = legacy_placement(rect, card_size, -1, -1)
        return target, rect, px, py
    px, py = legacy_placement(rect, card_size, x if x >= 0 else -1, y if y >= 0 else -1)
    return target, rect, px, py


def _preference_target(screen_key: str, screens: list[Any], primary: Any | None
                       ) -> tuple[Any | None, tuple[int, int, int, int] | None, bool]:
    if screen_key != PRIMARY_SCREEN:
        found = find_screen_by_key(screen_key, screens)
        if found is not None:
            return found, available_rect(found), True
    target = choose_primary_screen(screens, primary)
    return target, available_rect(target), screen_key == PRIMARY_SCREEN


def resolve_overlay_position(preference: Any, legacy_x: int, legacy_y: int,
                             card_size: tuple[int, int], screens: list[Any],
                             primary: Any | None) -> tuple[int, int] | None:
    """根据已保存偏好（或旧 config.x/y）解析悬浮窗左上角逻辑坐标。"""
    normalized = normalize_overlay_position(preference)
    screens = list(screens or ())
    if normalized is not None:
        target, rect, _matched = _preference_target(normalized["screen"], screens, primary)
        if rect is None:
            return None
        return place_fraction(rect, card_size, normalized["x"], normalized["y"])
    _target, rect, px, py = resolve_legacy_position(legacy_x, legacy_y, card_size, screens, primary)
    if rect is None or px is None or py is None:
        return None
    return px, py


def current_position_details(preference: Any, legacy_x: int, legacy_y: int,
                             card_size: tuple[int, int], screens: list[Any],
                             primary: Any | None) -> dict[str, Any] | None:
    """给编辑对话框：返回当前生效屏幕、下拉框 key、比例与像素位置。"""
    screens = list(screens or ())
    normalized = normalize_overlay_position(preference)
    if normalized is not None:
        target, rect, matched = _preference_target(normalized["screen"], screens, primary)
        if target is None or rect is None:
            return None
        key = normalized["screen"] if normalized["screen"] == PRIMARY_SCREEN or matched else PRIMARY_SCREEN
        px, py = place_fraction(rect, card_size, normalized["x"], normalized["y"])
        return {"screen": target, "key": key, "x": normalized["x"], "y": normalized["y"],
                "px": px, "py": py, "matched": matched,
                "stored_key": normalized["screen"]}
    target, rect, px, py = resolve_legacy_position(legacy_x, legacy_y, card_size, screens, primary)
    if target is None or rect is None or px is None or py is None:
        return None
    key = PRIMARY_SCREEN
    if target is not primary:
        for candidate, candidate_key in zip(screens, screen_keys(screens)):
            if candidate is target:
                key = candidate_key
                break
    fx, fy = fraction_from_point(rect, card_size, px, py)
    return {"screen": target, "key": key, "x": fx, "y": fy,
            "px": px, "py": py, "matched": True, "stored_key": None}
