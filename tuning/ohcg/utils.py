"""通用工具：版本号、时间戳、安全文件名与哈希。"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def now_iso() -> str:
    """返回带本地时区的秒级 ISO 时间，便于报告回溯。"""

    return datetime.now().astimezone().isoformat(timespec="seconds")


def is_valid_id(value: str) -> bool:
    return bool(isinstance(value, str) and _ID_RE.match(value))


def parse_semver(version: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match(version.strip()) if isinstance(version, str) else None
    if not m:
        raise ValueError(f"版本号不是语义版本：{version!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def bump_version(version: str, part: str = "minor") -> str:
    """按 major/minor/patch 递增版本号。"""

    major, minor, patch = parse_semver(version)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"未知版本递增类型：{part!r}")


def compare_versions(left: str, right: str) -> int:
    """比较两个语义版本号；返回 -1 / 0 / 1。"""

    a, b = parse_semver(left), parse_semver(right)
    return (a > b) - (a < b)


def stable_json(payload: Any) -> str:
    """稳定序列化：键排序、紧凑分隔符、保留中文。"""

    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_json(payload: Any) -> str:
    return sha256_text(stable_json(payload))


def hash_file_tree(root: Path, *, exclude: Iterable[str] = ()) -> str:
    """对目录内文件按相对路径排序求稳定哈希，用于生成幂等性校验。"""

    excluded = set(exclude)
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        if rel in excluded:
            continue
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def safe_component(value: str) -> str:
    """将任意文本转为只含小写字母、数字与连字符的文件名片段。"""

    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return cleaned or "item"


def as_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} 必须是数值，不能是布尔值")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是数值") from exc


def as_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} 必须是整数，不能是布尔值")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        return int(value.strip())
    raise ValueError(f"{name} 必须是整数")


def as_optional_float(value: Any, name: str) -> float | None:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    return as_float(value, name)


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))
