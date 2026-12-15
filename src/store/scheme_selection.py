"""按地图保存用户手选的当前方案与叠加方案。

数据独立于方案文件，放在 data_root/scheme_selection.json。文件损坏、缺失
或写入失败都只影响选择记忆，不能影响方案本身。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ..agent.mapimg import atomic_write, synchronized


log = logging.getLogger(__name__)
FILENAME = "scheme_selection.json"
VERSION = 1


def selection_file(data_root: Path) -> Path:
    return Path(data_root) / FILENAME


def _normalize_record(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    record: dict[str, Any] = {"tasks": {}, "references": []}
    if "common" in raw:
        common = raw["common"]
        if common is None or isinstance(common, str):
            record["common"] = common
    tasks = raw.get("tasks")
    if isinstance(tasks, dict):
        for task_id, scheme_id in tasks.items():
            if (isinstance(task_id, str) and task_id
                    and (scheme_id is None or isinstance(scheme_id, str))):
                record["tasks"][task_id] = scheme_id
    references = raw.get("references")
    if isinstance(references, list):
        record["references"] = list(dict.fromkeys(
            scheme_id for scheme_id in references
            if isinstance(scheme_id, str) and scheme_id
        ))
    return record


@synchronized
def load(data_root: Path) -> dict[str, dict]:
    """读取全部地图的选择记录；不存在或损坏时当作无记录。"""
    path = selection_file(data_root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        log.warning("读取方案选择失败，按无记录处理: %s", exc)
        return {}
    scenes = raw.get("scenes") if isinstance(raw, dict) else None
    if not isinstance(scenes, dict):
        return {}
    records: dict[str, dict] = {}
    for scene, value in scenes.items():
        if not isinstance(scene, str) or not scene:
            continue
        record = _normalize_record(value)
        if record is not None:
            records[scene] = record
    return records


@synchronized
def save(data_root: Path, scenes: dict[str, dict]) -> bool:
    """原子写回选择记录；写失败仅记录警告，不抛出。"""
    payload_scenes: dict[str, Any] = {}
    try:
        for scene, record in (scenes or {}).items():
            if not isinstance(scene, str) or not scene or not isinstance(record, dict):
                continue
            normalized = _normalize_record(record)
            if normalized is None:
                continue
            payload_scenes[scene] = {
                **({"common": normalized["common"]} if "common" in normalized else {}),
                **({"tasks": normalized["tasks"]} if normalized["tasks"] else {}),
                "references": normalized["references"],
            }
        payload = {"version": VERSION, "scenes": payload_scenes}
        atomic_write(selection_file(data_root),
                     json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        return True
    except (OSError, TypeError, ValueError, UnicodeError) as exc:
        log.warning("保存方案选择失败，保留当前内存选择: %s", exc)
        return False
