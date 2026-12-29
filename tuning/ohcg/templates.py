"""模板库：加载组件/工程模板、执行接口白名单校验并渲染占位符。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .constants import COMPONENT_TYPES
from .errors import TemplateError
from .utils import sha256_text

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_UI_CALL_RE = re.compile(r"\b([A-Z][A-Za-z0-9]*)\s*\(")


@dataclass(frozen=True)
class ComponentTemplate:
    component_type: str
    label: str
    version: str
    file: str
    sizes: tuple[str, ...]
    apis: tuple[str, ...]
    source: str
    sha256: str

    def to_manifest(self) -> dict[str, Any]:
        return {
            "component_type": self.component_type,
            "template_id": f"{self.component_type}@{self.version}",
            "version": self.version,
            "label": self.label,
            "source_file": self.file,
            "sha256": self.sha256,
        }


def render_template(source: str, context: dict[str, Any]) -> str:
    """渲染 ``{{ name }}`` 占位符。缺失变量立即报错，避免生成残缺工程。"""

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in context:
            raise TemplateError(
                f"模板变量缺失：{key}",
                code="TEMPLATE_VARIABLE_MISSING",
                details={"variable": key},
            )
        value = context[key]
        return "" if value is None else str(value)

    return _PLACEHOLDER_RE.sub(replace, source)


class TemplateRepository:
    """读取 ``ohcg/template_library``；支持注入目录以便测试模板缺失场景。"""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root else Path(__file__).resolve().parent / "template_library"
        self._root_resolved = self.root.resolve()
        # 缓存原始源码/哈希，避免 12 组件反复读盘与重复 SHA-256；用 (mtime_ns,size) 签名失效，
        # 开发时直接修改模板文件也会被下一次生成感知。
        self._base_source_cache: dict[str, tuple[tuple[int, int], str]] = {}
        self._component_cache: dict[
            tuple[str, str | None],
            tuple[tuple[int, int], tuple[ComponentTemplate | None, str | None]],
        ] = {}
        self._whitelist_cache: tuple[Any, dict[str, Any]] | None = None
        catalog_path = self.root / "catalog.json"
        if not catalog_path.exists():
            raise TemplateError(f"模板库目录清单不存在：{catalog_path}", code="TEMPLATE_CATALOG_MISSING")
        try:
            self.catalog: dict[str, Any] = json.loads(catalog_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise TemplateError(f"模板库目录清单不是合法 JSON：{exc}", code="TEMPLATE_CATALOG_INVALID") from exc

    @property
    def version(self) -> str:
        return str(self.catalog.get("version", "0.0.0"))

    @property
    def sdk_version(self) -> str:
        return str(self.catalog.get("sdk_version", ""))

    @property
    def api_whitelist(self) -> set[str]:
        return set(self.catalog.get("api_whitelist", []))

    def _safe_path(self, relative: str) -> Path:
        root = self._root_resolved
        path = (root / relative).resolve()
        if root != path and root not in path.parents:
            raise TemplateError(f"模板路径越界：{relative}", code="TEMPLATE_PATH_TRAVERSAL")
        return path

    @staticmethod
    def _file_signature(path: Path) -> tuple[int, int] | None:
        try:
            stat = path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def read_base_template(self, relative: str) -> str:
        path = self._safe_path(relative)
        signature = self._file_signature(path)
        if signature is None:
            raise TemplateError(f"工程模板文件缺失：{relative}", code="BASE_TEMPLATE_MISSING")
        cached = self._base_source_cache.get(relative)
        if cached is not None and cached[0] == signature:
            return cached[1]
        source = path.read_text(encoding="utf-8")
        self._base_source_cache[relative] = (signature, source)
        return source

    def project_files(self) -> list[dict[str, str]]:
        return list(self.catalog.get("project_files", []))

    def get_component_template(self, component_type: str, card_size: str | None = None) -> tuple[ComponentTemplate | None, str | None]:
        cache_key = (component_type, card_size)
        entry = self.catalog.get("component_templates", {}).get(component_type)
        if not entry:
            return None, f"模板目录中未登记组件类型 {component_type}"
        sizes = tuple(entry.get("sizes", []))
        if card_size and sizes and card_size not in sizes:
            return None, f"模板 {component_type}@{entry.get('version')} 不支持 {card_size} 尺寸"
        path = self._safe_path(str(entry.get("file", "")))
        signature = self._file_signature(path)
        if signature is None:
            return None, f"模板源文件缺失：{entry.get('file')}"
        cached = self._component_cache.get(cache_key)
        if cached is not None and cached[0] == signature:
            return cached[1]
        source = path.read_text(encoding="utf-8")
        template = ComponentTemplate(
            component_type=component_type,
            label=str(entry.get("label", component_type)),
            version=str(entry.get("version", "0.0.0")),
            file=str(entry.get("file", "")),
            sizes=sizes,
            apis=tuple(entry.get("apis", [])),
            source=source,
            sha256=sha256_text(source),
        )
        result = (template, None)
        self._component_cache[cache_key] = (signature, result)
        return result

    def verify_api_whitelist(self) -> dict[str, Any]:
        """C-01：生成前校验模板声明的 API 与源码实际调用都在白名单内。"""

        whitelist = self.api_whitelist
        entries = tuple(
            (
                component_type,
                entry.get("version"),
                entry.get("file"),
                tuple(entry.get("apis", [])),
                self._file_signature(self._safe_path(str(entry.get("file", "")))),
            )
            for component_type, entry in self.catalog.get("component_templates", {}).items()
        )
        cache_key = (
            entries,
            tuple(sorted(whitelist)),
        )
        if self._whitelist_cache is not None and self._whitelist_cache[0] == cache_key:
            return self._whitelist_cache[1]
        issues: list[str] = []
        checked = 0
        for component_type, entry in self.catalog.get("component_templates", {}).items():
            declared = set(entry.get("apis", []))
            illegal_declared = sorted(declared - whitelist)
            if illegal_declared:
                issues.append(f"{component_type} 声明了白名单外 API：{', '.join(illegal_declared)}")
            path = self._safe_path(str(entry.get("file", "")))
            if not path.exists():
                # 缺失模板走通用骨架回退，由生成清单标注；这里不当作白名单错误。
                continue
            source = path.read_text(encoding="utf-8")
            # 去掉注释行再扫描形如 Column( 的组件调用。
            code_only = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("//"))
            used = set(_UI_CALL_RE.findall(code_only))
            illegal_used = sorted(used - whitelist)
            if illegal_used:
                issues.append(f"{component_type} 使用了白名单外 UI API：{', '.join(illegal_used)}")
            checked += 1
        if issues:
            raise TemplateError(
                "模板接口白名单校验未通过",
                code="API_WHITELIST_VIOLATION",
                details={"issues": issues},
            )
        result = {"ok": True, "checked_templates": checked, "whitelist_size": len(whitelist)}
        self._whitelist_cache = (cache_key, result)
        return result

    def verify_sdk_compatibility(self, sdk_version: str) -> None:
        compatible = self.catalog.get("compatible_sdk_versions", [])
        if sdk_version not in compatible:
            raise TemplateError(
                f"模板库 {self.version} 不支持目标 SDK {sdk_version}，兼容列表：{compatible}",
                code="SDK_INCOMPATIBLE",
                details={"sdk_version": sdk_version, "compatible": compatible, "library_version": self.version},
            )
        if self.sdk_version != sdk_version:
            raise TemplateError(
                f"模板库锁定的 SDK 为 {self.sdk_version}，与目标 {sdk_version} 不一致",
                code="SDK_VERSION_MISMATCH",
            )

    def summary(self) -> dict[str, Any]:
        """供前端组件面板与元信息接口使用。"""

        items = []
        for ctype, meta in COMPONENT_TYPES.items():
            entry = self.catalog.get("component_templates", {}).get(ctype)
            items.append(
                {
                    "type": ctype,
                    "label": meta.label,
                    "short": meta.short,
                    "category": meta.category,
                    "description": meta.description,
                    "default_width": meta.default_width,
                    "default_height": meta.default_height,
                    "default_props": dict(meta.default_props),
                    "template_version": entry.get("version") if entry else None,
                    "supported_sizes": entry.get("sizes", []) if entry else [],
                }
            )
        return {
            "name": self.catalog.get("name", ""),
            "version": self.version,
            "sdk_version": self.sdk_version,
            "api_whitelist": sorted(self.api_whitelist),
            "components": items,
        }
