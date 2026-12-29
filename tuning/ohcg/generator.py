"""生成控制器：描述校验 → 模板渲染 → 资源打包 → 生成清单与内容校验值。

对应 SRS 图 3-3 中「生成控制器」及其依赖的 Validator / Renderer / TemplateRepo。
生成目标是 OpenHarmony API 12 工程骨架；本原型不替代 DevEco Studio 的最终编译签名。
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .constants import (
    ALARM_CONDITIONS,
    ALARM_LEVELS,
    CARD_SIZES,
    COMPONENT_TYPES,
    MAX_CARDS_PER_PROJECT,
    SCHEMA_VERSION,
    SDK_VERSION,
    TIERS,
)
from .errors import OHCGError, ValidationFailedError
from .models import CardSpec, ComponentInstance, Project, TelemetryParam
from .templates import ComponentTemplate, TemplateRepository, render_template
from .utils import safe_component, sha256_bytes, sha256_json
from .validation import validate_card

# 1×1 透明 PNG 之外的占位图标由模板库媒体目录提供；此处仅作为极端缺失时的回退。
_FALLBACK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

_FALLBACK_COMPONENT_SOURCE = """      // {{id}} · 通用骨架回退（原因：{{fallback_reason}}）
      Column() {
        Text('{{title}}')
          .fontSize(12)
          .fontColor('#9BB4D3')
        Text('{{param_name}}')
          .fontSize(9)
          .fontColor('#5E7A9C')
          .margin({ top: 4 })
      }
      .padding(12)
      .backgroundColor('#0C1D31')
      .borderRadius(12)
      .border({ width: 1, color: '{{border_color}}' })
      .position({ x: '{{x}}%', y: '{{y}}%' })
      .width('{{w}}%')
      .height('{{h}}%')
"""


@dataclass
class GenerationResult:
    project_id: str
    card_id: str
    card_version: str
    directory: Path
    relative_directory: str
    content_digest: str
    manifest: dict[str, Any]
    files: list[dict[str, Any]] = field(default_factory=list)

    @property
    def template_hits(self) -> int:
        return int(self.manifest.get("template_hits", 0))

    @property
    def component_count(self) -> int:
        return int(self.manifest.get("component_count", 0))

    @property
    def template_hit_rate(self) -> float:
        count = self.component_count
        return round(self.template_hits / count, 4) if count else 1.0

    def to_dict(self, *, include_files: bool = True) -> dict[str, Any]:
        payload = {
            "project_id": self.project_id,
            "card_id": self.card_id,
            "card_version": self.card_version,
            "directory": self.relative_directory,
            "content_digest": self.content_digest,
            "template_hits": self.template_hits,
            "component_count": self.component_count,
            "template_hit_rate": self.template_hit_rate,
            "fallback_components": self.manifest.get("fallback_components", []),
            "manifest": self.manifest,
        }
        if include_files:
            payload["files"] = list(self.files)
        return payload


def _arkts_escape(value: Any) -> str:
    text = str(value).replace("\\", "\\\\").replace("'", "\\'").replace("\r", " ").replace("\n", " ")
    return text.strip() or "—"


def _json_escape(value: Any) -> str:
    """转义进入 JSON 字符串字面量的文本（模板中带双引号）。"""

    return json.dumps(str(value), ensure_ascii=False)[1:-1]


class GenerationController:
    """生成控制器（分析类图 control 类）。"""

    def __init__(
        self,
        template_repository: TemplateRepository | None = None,
        output_root: Path | str | None = None,
    ) -> None:
        self.templates = template_repository or TemplateRepository()
        self.output_root = Path(output_root) if output_root else Path(__file__).resolve().parent.parent / "data" / "generated"

    # ------------------------------------------------------------------ 渲染
    def _component_context(
        self,
        comp: ComponentInstance,
        project: Project,
        card: CardSpec,
    ) -> dict[str, Any]:
        meta = COMPONENT_TYPES.get(comp.type)
        param: TelemetryParam | None = None
        if comp.binding:
            param = project.param(comp.binding.param_id)
        title = str(comp.props.get("title") or (meta.label if meta else comp.type))
        unit = comp.binding.unit if comp.binding else ""
        param_id = comp.binding.param_id if comp.binding else "未绑定"
        param_name = param.name if param else "未绑定参数"
        param_label = f"{param_name}（{unit}）" if unit else param_name
        alarm = comp.alarm
        alarm_color = ALARM_LEVELS[alarm.level]["color"] if alarm and alarm.level in ALARM_LEVELS else "#2C5A7E"
        border_color = alarm_color if alarm else "#1E4463"
        history_points = int(comp.props.get("history_points", 360)) if comp.type == "timeline_chart" else 0
        downsample = bool(comp.props.get("downsample", False))
        # 仅用于模板示意条形的静态占位值，不是遥测真实数据。
        gauge_value = 46 + ((comp.z_index * 17 + len(comp.id) * 7) % 44)
        return {
            "id": _arkts_escape(comp.id),
            "type": _arkts_escape(comp.type),
            "name": _arkts_escape(comp.name),
            "title": _arkts_escape(title),
            "x": f"{comp.x:.2f}",
            "y": f"{comp.y:.2f}",
            "w": f"{comp.w:.2f}",
            "h": f"{comp.h:.2f}",
            "z_index": comp.z_index,
            "fps": comp.refresh.fps,
            "tier": _arkts_escape(comp.refresh.tier),
            "tier_label": _arkts_escape(TIERS.get(comp.refresh.tier, comp.refresh.tier)),
            "animated": "true" if comp.props.get("animated") else "false",
            "gradient": "true" if comp.props.get("gradient") else "false",
            "history_points": history_points,
            "downsample": "true" if downsample else "false",
            "downsample_label": "开" if downsample else "关",
            "border_color": border_color,
            "alarm_color": alarm_color,
            "alarm_level_label": _arkts_escape(
                ALARM_LEVELS.get(alarm.level, {}).get("label", "未配置") if alarm else "未配置"
            ),
            "alarm_condition_label": _arkts_escape(
                ALARM_CONDITIONS.get(alarm.condition, alarm.condition) if alarm else "—"
            ),
            "alarm_lower_text": f"{alarm.lower:g}" if alarm and alarm.lower is not None else "—",
            "alarm_upper_text": f"{alarm.upper:g}" if alarm and alarm.upper is not None else "—",
            "debounce": alarm.debounce_samples if alarm else 0,
            "param_id": _arkts_escape(param_id),
            "param_name": _arkts_escape(param_name),
            "param_label": _arkts_escape(param_label),
            "param": param,
            "unit": _arkts_escape(unit),
            "range_min": f"{comp.binding.range_min:g}" if comp.binding else "0",
            "range_max": f"{comp.binding.range_max:g}" if comp.binding else "0",
            "decimals": comp.binding.decimals if comp.binding else 0,
            "gauge_value": gauge_value,
            "template_version": "0.0.0",
            "card_id": _arkts_escape(card.id),
            "project_id": _arkts_escape(project.id),
        }

    def _render_components(
        self, project: Project, card: CardSpec
    ) -> tuple[str, list[ComponentTemplate], list[dict[str, Any]], list[str]]:
        """返回渲染后的组件块、命中模板清单、回退清单与订阅参数。"""

        ordered = sorted(card.components, key=lambda c: (c.z_index, c.id))
        blocks: list[str] = []
        templates: list[ComponentTemplate] = []
        fallbacks: list[dict[str, Any]] = []
        subscribed: list[str] = []
        for comp in ordered:
            context = self._component_context(comp, project, card)
            template, reason = self.templates.get_component_template(comp.type, card.size)
            if template is not None:
                source = render_template(template.source, context)
                templates.append(template)
                context["_template_version"] = template.version
            else:
                fallback_reason = reason or "未知模板缺失原因"
                fallback_ctx = {**context, "fallback_reason": _arkts_escape(fallback_reason)}
                source = render_template(_FALLBACK_COMPONENT_SOURCE, fallback_ctx)
                fallbacks.append(
                    {
                        "component_id": comp.id,
                        "component_type": comp.type,
                        "reason": fallback_reason,
                        "action": "使用通用骨架回退并在生成清单中标注",
                    }
                )
            blocks.append(source.rstrip("\n"))
            if comp.binding and comp.binding.param_id and comp.binding.param_id not in subscribed:
                subscribed.append(comp.binding.param_id)
        return "\n\n".join(blocks) + ("\n" if blocks else ""), templates, fallbacks, subscribed

    # ------------------------------------------------------------------ 校验
    def _check_preconditions(self, project: Project, card: CardSpec) -> None:
        # 只校验当前卡片的语义与工程级规模约束，避免其他草稿卡片阻塞本卡片生成。
        validation = validate_card(
            card,
            project.protocol,
            project_component_count=project.component_count(),
        )
        if not validation.ok:
            raise ValidationFailedError(
                "描述校验未通过，无法生成工程：" + "；".join(i.message for i in validation.errors[:5]),
                [i.to_dict() for i in validation.issues],
            )
        if len(project.cards) > MAX_CARDS_PER_PROJECT:
            message = f"单工程最多支持 {MAX_CARDS_PER_PROJECT} 张卡片"
            raise ValidationFailedError(
                message, [{"code": "PROJECT_CARD_LIMIT", "severity": "error", "message": message}]
            )
        if card.state not in ("validated", "generated", "tuned"):
            raise OHCGError(
                f"卡片当前状态为「{card.state}」，只有通过校验的描述才能生成工程",
                code="INVALID_STATE",
                status=409,
            )
        self.templates.verify_sdk_compatibility(SDK_VERSION)
        self.templates.verify_api_whitelist()

    # ------------------------------------------------------------------ 生成
    def generate(
        self,
        project: Project,
        card: CardSpec,
        *,
        output_root: Path | str | None = None,
    ) -> GenerationResult:
        """生成并打包标准工程目录；同一描述版本与模板版本产出字节一致的结果。"""

        self._check_preconditions(project, card)
        root = Path(output_root) if output_root else self.output_root
        target = root / safe_component(project.id) / safe_component(card.id) / card.version
        staging_root = root / ".staging"
        staging_root.mkdir(parents=True, exist_ok=True)
        staging = staging_root / f"{safe_component(project.id)}-{safe_component(card.id)}-{card.version}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)

        size_meta = CARD_SIZES[card.size]
        ordered = sorted(card.components, key=lambda c: (c.z_index, c.id))
        blocks, templates, fallbacks, subscribed = self._render_components(project, card)
        hits_by_id = {t.component_type: t for t in templates}
        # 为每个命中模板的组件补全真实模板版本；模板渲染发生在版本写入前，
        # 因此只把版本写入清单，不回溯修改已渲染源码。
        widget = "".join(part.capitalize() for part in re.split(r"[^a-zA-Z0-9]+", card.id) if part) + "Widget"
        widget_ability = f"{widget}Ability"
        component_count = len(card.components)
        base_ctx: dict[str, Any] = {
            "project_id": _arkts_escape(project.id),
            "project_name": _json_escape(project.name),
            "card_id": _arkts_escape(card.id),
            "card_name": _json_escape(card.name),
            "card_title_escaped": _arkts_escape(card.name),
            "card_version": card.version,
            "sdk_version": SDK_VERSION,
            "template_library_version": self.templates.version,
            "bundle_suffix": "".join(ch.lower() for ch in project.id + card.id if ch.isalnum())[:36] or "demo",
            "widget_ability": widget_ability,
            "design_width": size_meta.width,
            "form_dimension": size_meta.form_dimension,
            "update_duration": 0,
            "app_name": _json_escape(f"{project.name} · {card.name}"[:36]),
            "component_count": component_count,
            "template_hit_count": len(templates),
            "component_views": blocks.rstrip("\n"),
            "subscribed_params": "\n".join(f"  '{p}'" for p in subscribed) or "  // 本卡片未绑定参数",
        }

        files: dict[str, bytes] = {}
        try:
            for entry in self.templates.project_files():
                source = self.templates.read_base_template(entry["template"])
                if entry["path"].endswith("WidgetCard.ets") or entry["path"].endswith("Index.ets"):
                    # Widget/Index 含 ArkTS 字面量，使用经过 ArkTS 转义的名称。
                    ctx = {**base_ctx, "project_name": _arkts_escape(project.name), "card_name": _arkts_escape(card.name)}
                else:
                    ctx = base_ctx
                rendered = render_template(source, ctx)
                # 占位符由 render_template 一次性替换（未知变量会抛 TEMPLATE_VARIABLE_MISSING）；
                # 用户标题合法包含 "{{...}}" 文本时不应被误判为未解析模板，故不做全局花括号扫描。
                files[entry["path"]] = rendered.encode("utf-8")

            media_root = self.templates.root / "media"
            for media_name, target_path in (
                ("app_icon.png", "AppScope/resources/base/media/app_icon.png"),
                ("icon.png", "entry/src/main/resources/base/media/icon.png"),
            ):
                source = media_root / media_name
                files[target_path] = source.read_bytes() if source.exists() else _FALLBACK_PNG

            notes = self._build_notes(project, card, ordered, templates, fallbacks, subscribed)
            files["OHCG_GENERATION_NOTES.md"] = notes.encode("utf-8")
            log_text = self._build_log(project, card, ordered, templates, fallbacks, subscribed)
            files["OHCG_GENERATION_LOG.txt"] = log_text.encode("utf-8")

            # 先写入暂存目录，全部成功后再替换目标目录。
            for rel, data in sorted(files.items()):
                path = staging / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

            manifest_path = staging / "ohcg_generation_manifest.json"
            file_entries = [
                {"path": rel, "bytes": len(data), "sha256": sha256_bytes(data)}
                for rel, data in sorted(files.items())
            ]
            content_digest = sha256_json({"files": file_entries})
            component_entries = []
            for comp in ordered:
                template = hits_by_id.get(comp.type)
                component_entries.append(
                    {
                        "id": comp.id,
                        "type": comp.type,
                        "name": comp.name,
                        "template": (
                            {"id": f"{template.component_type}@{template.version}", "version": template.version, "sha256": template.sha256}
                            if template
                            else {"id": "generic_fallback@1.0.0", "version": "1.0.0", "sha256": None}
                        ),
                        "hit": template is not None,
                        "subscribed_param": comp.binding.param_id if comp.binding else None,
                        "refresh_fps": comp.refresh.fps,
                        "fallback_reason": next((f["reason"] for f in fallbacks if f["component_id"] == comp.id), None),
                    }
                )
            manifest: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "generator": "ohcg-python/1.0.0",
                "sdk_version": SDK_VERSION,
                "template_library": {"name": self.templates.catalog.get("name", ""), "version": self.templates.version},
                "project": {"id": project.id, "name": project.name},
                "card": {
                    "id": card.id,
                    "name": card.name,
                    "size": card.size,
                    "version": card.version,
                    "form_dimension": size_meta.form_dimension,
                    "content_digest": card.content_digest(),
                },
                "component_count": component_count,
                "template_hits": len(templates),
                "template_hit_rate": round(len(templates) / component_count, 4) if component_count else 1.0,
                "components": component_entries,
                "fallback_components": fallbacks,
                "subscribed_params": subscribed,
                "generated_files": file_entries,
                "content_digest": content_digest,
                "compile_status": "not_verified_in_this_environment",
                "notes": [
                    "本产物为 OpenHarmony API 12 工程骨架；最终编译、签名与安装由 DevEco Studio 完成。",
                    "生成过程为幂等操作：相同描述版本与模板版本产生相同的 content_digest。",
                ],
            }
            manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + "\n").encode("utf-8")
            manifest_path.write_bytes(manifest_bytes)
            files["ohcg_generation_manifest.json"] = manifest_bytes
        except Exception as exc:
            # 异常流 5a：保留中间产物以便定位；不产生半成品目标目录。
            if isinstance(exc, OHCGError):
                raise
            raise OHCGError(
                f"工程打包失败，中间产物已保留在 {staging}：{exc}",
                code="GENERATION_FAILED",
                status=500,
                details={"staging": str(staging)},
            ) from exc

        backup = target.with_name(target.name + ".previous")
        target.parent.mkdir(parents=True, exist_ok=True)
        if backup.exists():
            shutil.rmtree(backup)
        if target.exists():
            target.replace(backup)
        try:
            staging.replace(target)
        except Exception:
            if backup.exists() and not target.exists():
                backup.replace(target)
            raise
        if backup.exists():
            shutil.rmtree(backup)

        file_list = [
            {"path": rel, "bytes": len(data), "sha256": sha256_bytes(data)}
            for rel, data in sorted(files.items())
        ]
        return GenerationResult(
            project_id=project.id,
            card_id=card.id,
            card_version=card.version,
            directory=target,
            relative_directory=target.relative_to(root).as_posix(),
            content_digest=content_digest,
            manifest=manifest,
            files=file_list,
        )

    # ------------------------------------------------------------------ 说明文件
    def _build_notes(
        self,
        project: Project,
        card: CardSpec,
        ordered: list[ComponentInstance],
        templates: list[ComponentTemplate],
        fallbacks: list[dict[str, Any]],
        subscribed: list[str],
    ) -> str:
        lines = [
            f"# {card.name} · OHCG 生成说明",
            "",
            f"- 工程：{project.name}（{project.id}）",
            f"- 卡片：{card.name}（{card.id}），版本 `{card.version}`，尺寸 `{card.size}`",
            f"- 目标 SDK：`{SDK_VERSION}`；模板库：`{self.templates.version}`",
            f"- 组件：{len(ordered)} 个；模板命中：{len(templates)}/{len(ordered)}",
            f"- 描述内容摘要：`{card.content_digest()}`",
            f"- 订阅参数：{', '.join(subscribed) if subscribed else '（无）'}",
            "",
            "## 组件与模板清单",
            "",
            "| 组件 | 类型 | 模板 | 绑定参数 | 刷新 |",
            "| --- | --- | --- | --- | --- |",
        ]
        template_by_type = {t.component_type: t for t in templates}
        for comp in ordered:
            tpl = template_by_type.get(comp.type)
            tpl_label = f"`{comp.type}@{tpl.version}`" if tpl else "`generic_fallback@1.0.0`"
            binding = comp.binding.param_id if comp.binding else "—"
            lines.append(f"| {comp.name} | `{comp.type}` | {tpl_label} | {binding} | {comp.refresh.fps} fps / {TIERS.get(comp.refresh.tier, comp.refresh.tier)} |")
        if fallbacks:
            lines.extend(["", "## 回退提示", ""])
            for item in fallbacks:
                lines.append(f"- `{item['component_id']}`（{item['component_type']}）：{item['reason']}，已使用通用骨架。")
        lines.extend(
            [
                "",
                "## 后续步骤",
                "",
                "1. 使用 DevEco Studio 打开本目录，确认本地已安装 API 12 SDK 与调试签名。",
                "2. 将 `TelemetryStore.ets` 中的订阅骨架接入端侧后台服务（真实链路或仿真服务）。",
                "3. 在 DevEco Studio 中编译、签名并安装到目标平板；本环境没有 DevEco/API 12 SDK，未执行编译验证。",
                "",
                "> 生成物是课程原型的工程骨架。遥测值由端侧运行时注入，卡片不承担后台长驻接收职责。",
                "",
            ]
        )
        return "\n".join(lines)

    def _build_log(
        self,
        project: Project,
        card: CardSpec,
        ordered: list[ComponentInstance],
        templates: list[ComponentTemplate],
        fallbacks: list[dict[str, Any]],
        subscribed: list[str],
    ) -> str:
        lines = [
            "[OHCG generation log]",
            f"project_id={project.id}",
            f"card_id={card.id}",
            f"card_version={card.version}",
            f"sdk_version={SDK_VERSION}",
            f"template_library_version={self.templates.version}",
            f"components={len(ordered)}",
            f"template_hits={len(templates)}",
            f"fallbacks={len(fallbacks)}",
            "validation=passed",
            "api_whitelist=passed",
            "content_digest_written_to_manifest=true",
        ]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ 导出/打包
    def export(self, result: GenerationResult, target_dir: Path | str) -> Path:
        """导出到指定目录（若已存在，仅替换同名子目录）。"""

        dest = Path(target_dir)
        if not result.directory.exists():
            raise OHCGError("生成目录不存在，无法导出", code="GENERATED_NOT_FOUND", status=404)
        if dest.exists() and not dest.is_dir():
            raise OHCGError("目标导出路径不是目录", code="EXPORT_TARGET_INVALID", status=400)
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise OHCGError("目标导出路径不可创建，请更换导出路径", code="EXPORT_TARGET_NOT_WRITABLE", status=403) from exc
        try:
            probe = dest / ".ohcg_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise OHCGError("目标目录不可写，请更换导出路径", code="EXPORT_TARGET_NOT_WRITABLE", status=403) from exc
        package_dir = dest / f"{safe_component(result.project_id)}-{safe_component(result.card_id)}-{result.card_version}"
        if package_dir.exists():
            shutil.rmtree(package_dir)
        shutil.copytree(result.directory, package_dir)
        return package_dir

    def package(self, result: GenerationResult, zip_path: Path | str) -> Path:
        """将生成目录打包为 zip，返回 zip 路径。"""

        if not result.directory.exists():
            raise OHCGError("生成目录不存在，无法打包", code="GENERATED_NOT_FOUND", status=404)
        out = Path(zip_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file in sorted(p for p in result.directory.rglob("*") if p.is_file()):
                rel = file.relative_to(result.directory).as_posix()
                info = zipfile.ZipInfo(rel, date_time=(2026, 12, 20, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                zf.writestr(info, file.read_bytes())
        return out
