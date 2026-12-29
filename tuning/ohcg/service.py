"""应用服务层：编排装配、生命周期、生成、调优、报告与持久化。"""

from __future__ import annotations

import json
import platform
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

from . import __version__
from .advisor import Advice
from .assembly import (
    add_component,
    align_component,
    bind_param,
    change_layer,
    duplicate_component,
    fork_draft_for_edit,
    remove_component,
    update_component,
)
from .constants import (
    ALARM_CONDITIONS,
    ALARM_LEVELS,
    CARD_SIZES,
    DEFAULT_DURATION_SECONDS,
    DEFAULT_INJECTION_FPS,
    DEFAULT_SEED,
    MAX_CARDS_PER_PROJECT,
    MAX_COMPONENTS_PER_PROJECT,
    MAX_INJECTION_FPS,
    MAX_PROJECT_PARAMETERS,
    MIN_INJECTION_FPS,
    RECOMMENDED_FPS,
    SCENARIOS,
    SDK_VERSION,
    STATES,
    TIERS,
)
from .errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    RollbackError,
    ValidationFailedError,
)
from .generator import GenerationController, GenerationResult
from .lifecycle import archive, continue_tuning, mark_generated, revise_failed, submit_validation
from .metrics import evaluate_card
from .models import CardSpec, Project, TelemetryParam
from .reports import (
    build_baseline_report,
    complete_report,
    new_report_id,
    report_to_json,
    report_to_markdown,
)
from .seed import build_demo_project
from .simulator import SimulationConfig
from .templates import TemplateRepository
from .tuning import TuningController
from .utils import now_iso, safe_component, sha256_bytes
from .validation import ValidationResult, validate_card


class OHCGService:
    """单进程、线程安全的参考实现服务。状态持久化到 ``data/state.json``。"""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        template_repository: TemplateRepository | None = None,
        auto_bootstrap: bool = True,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir = self.data_dir / "generated"
        self.exports_dir = self.data_dir / "exports"
        self.state_file = self.data_dir / "state.json"
        self.templates = template_repository or TemplateRepository()
        self.generation = GenerationController(self.templates, self.outputs_dir)
        self.tuning = TuningController()
        self._lock = threading.RLock()
        # 生成清单按 (mtime_ns, size) 缓存；/api/state 每次刷新不再重读 22 个文件并重算 SHA-256。
        self._manifest_cache: dict[str, tuple[tuple[int, int, int, int], dict[str, Any], bytes]] = {}
        # /api/state 的 generation_by_card 摘要：只读一次清单后缓存，生成/重置时才失效。
        self._summary_cache: dict[tuple[str, str, str], dict[str, Any] | None] = {}

        self.project: Project
        self.reports: dict[str, dict[str, Any]] = {}
        self.active_reports: dict[str, str] = {}
        self.active_card_id: str = ""
        self._load_or_seed(auto_bootstrap=auto_bootstrap)

    # ------------------------------------------------------------------ 持久化
    def _load_or_seed(self, *, auto_bootstrap: bool) -> None:
        if self.state_file.exists():
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.project = Project.from_dict(data["project"])
            self.reports = dict(data.get("reports") or {})
            self.active_reports = dict(data.get("active_reports") or {})
            self.active_card_id = str(data.get("active_card_id", ""))
            if not self.project.card(self.active_card_id) and self.project.cards:
                self.active_card_id = self.project.cards[0].id
            if auto_bootstrap and not self.reports:
                target = self.project.card("current-trend") or self.project.cards[0]
                self.active_card_id = target.id
                self._bootstrap_ready_locked()
            return
        self.project = build_demo_project()
        self.reports = {}
        self.active_reports = {}
        self.active_card_id = "current-trend"
        self._save()
        if auto_bootstrap:
            self._bootstrap_ready_locked()

    def _save(self) -> None:
        payload = {
            "schema_version": "1.0.0",
            "saved_at": now_iso(),
            "project": self.project.to_dict(),
            "reports": self.reports,
            "active_reports": self.active_reports,
            "active_card_id": self.active_card_id,
        }
        tmp = self.state_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def _default_analysis_config(self) -> SimulationConfig:
        return SimulationConfig(
            fps=DEFAULT_INJECTION_FPS,
            duration_seconds=DEFAULT_DURATION_SECONDS,
            scenario="jitter",
            seed=DEFAULT_SEED,
            param_count=None,
            realtime=False,
        )

    def _bootstrap_ready_locked(self) -> None:
        card = self.project.card(self.active_card_id)
        if card is None:
            card = self.project.cards[0]
            self.active_card_id = card.id
        self._generate_card_locked(card)
        self._analyze_card_locked(card, self._default_analysis_config())

    # ------------------------------------------------------------------ 查询/元信息
    def _validation_for(self, card: CardSpec) -> ValidationResult:
        return validate_card(
            card,
            self.project.protocol,
            project_component_count=self.project.component_count(),
        )

    def _generation_directory(self, card: CardSpec) -> Path:
        return (
            self.outputs_dir
            / safe_component(self.project.id)
            / safe_component(card.id)
            / card.version
        )

    def _read_manifest(self, manifest_path: Path) -> tuple[dict[str, Any], bytes] | None:
        """读取并缓存生成清单；仅当文件 mtime/size 变化时重新解析。"""

        key = str(manifest_path)
        try:
            stat = manifest_path.stat()
            signature = (stat.st_mtime_ns, stat.st_size, getattr(stat, "st_ino", 0), getattr(stat, "st_ctime_ns", 0))
            cached = self._manifest_cache.get(key)
            if cached is not None and cached[0] == signature:
                return cached[1], cached[2]
            raw = manifest_path.read_bytes()
            manifest = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        self._manifest_cache[key] = (signature, manifest, raw)
        return manifest, raw

    def _load_generation(self, card: CardSpec) -> GenerationResult | None:
        """读取当前卡片当前版本的生成物摘要（以清单为准，不重读全部源码文件）。"""

        directory = self._generation_directory(card)
        manifest_path = directory / "ohcg_generation_manifest.json"
        loaded = self._read_manifest(manifest_path)
        if loaded is None:
            return None
        manifest, manifest_bytes = loaded
        # 生成清单已记录除自身外全部文件的 bytes/sha256；无需逐文件 read_bytes + sha256。
        files = [
            {"path": str(item["path"]), "bytes": int(item["bytes"]), "sha256": str(item["sha256"])}
            for item in manifest.get("generated_files", [])
        ]
        files.append(
            {
                "path": manifest_path.name,
                "bytes": len(manifest_bytes),
                "sha256": sha256_bytes(manifest_bytes),
            }
        )
        files.sort(key=lambda item: item["path"])
        return GenerationResult(
            project_id=self.project.id,
            card_id=card.id,
            card_version=card.version,
            directory=directory,
            relative_directory=directory.relative_to(self.outputs_dir).as_posix(),
            content_digest=str(manifest.get("content_digest", "")),
            manifest=manifest,
            files=files,
        )

    def _generation_summary(self, card: CardSpec) -> dict[str, Any] | None:
        """精简的状态摘要：只返回前端/验收需要的字段，避免每次快照重复传整份 manifest。"""

        cache_key = (self.project.id, card.id, card.version)
        if cache_key in self._summary_cache:
            return self._summary_cache[cache_key]
        directory = self._generation_directory(card)
        loaded = self._read_manifest(directory / "ohcg_generation_manifest.json")
        if loaded is None:
            self._summary_cache[cache_key] = None
            return None
        manifest, _ = loaded
        summary = {
            "version": card.version,
            "card_version": card.version,
            "directory": directory.relative_to(self.outputs_dir).as_posix(),
            "content_digest": str(manifest.get("content_digest", "")),
            "template_hits": int(manifest.get("template_hits", 0)),
            "component_count": int(manifest.get("component_count", 0)),
            "template_hit_rate": float(manifest.get("template_hit_rate", 1.0)),
            "generated_file_count": len(manifest.get("generated_files", [])) + 1,
            "fallback_components": manifest.get("fallback_components", []),
            "compile_status": manifest.get("compile_status", "not_verified_in_this_environment"),
        }
        self._summary_cache[cache_key] = summary
        return summary

    def _report_summary(self, report: dict[str, Any]) -> dict[str, Any]:
        return {
            "report_id": report["report_id"],
            "title": report["title"],
            "status": report["status"],
            "created_at": report["created_at"],
            "completed_at": report.get("completed_at"),
            "card_id": report["card"]["id"],
            "card_name": report["card"]["name"],
            "version_before": report["card"]["version_before"],
            "version_after": report["card"].get("version_after"),
            "headline": report["verdict"]["headline"],
            "a03_passed": report["verdict"].get("a03_passed"),
        }

    def snapshot(self) -> dict[str, Any]:
        """前端所需的完整状态快照（包含即时校验结果与活动报告）。"""

        with self._lock:
            active_report_id = self.active_reports.get(self.active_card_id)
            active_report = self.reports.get(active_report_id) if active_report_id else None
            validation_by_card = {card.id: self._validation_for(card).to_dict() for card in self.project.cards}
            generation_by_card = {card.id: self._generation_summary(card) for card in self.project.cards}
            return {
                "project": self.project.to_dict(),
                "active_card_id": self.active_card_id,
                "active_report_id": active_report_id,
                "active_reports": dict(self.active_reports),
                "active_report": active_report,
                "reports": [self._report_summary(r) for r in reversed(list(self.reports.values()))],
                "validation_by_card": validation_by_card,
                "generation_by_card": generation_by_card,
                "stats": {
                    "card_count": len(self.project.cards),
                    "component_count": self.project.component_count(),
                    "parameter_count": len(self.project.protocol),
                    "max_cards": MAX_CARDS_PER_PROJECT,
                    "max_components": MAX_COMPONENTS_PER_PROJECT,
                    "max_parameters": MAX_PROJECT_PARAMETERS,
                },
                "server": {
                    "version": __version__,
                    "python": platform.python_version(),
                    "python_implementation": platform.python_implementation(),
                    "platform": sys.platform,
                    "sdk_version": SDK_VERSION,
                    "time": now_iso(),
                },
            }

    def meta(self) -> dict[str, Any]:
        cards = [
            {
                "id": size.id,
                "label": size.label,
                "width": size.width,
                "height": size.height,
                "max_components": size.max_components,
                "form_dimension": size.form_dimension,
                "description": size.description,
            }
            for size in CARD_SIZES.values()
        ]
        return {
            "app_name": "OHCG 调优与验证工作台",
            "version": __version__,
            "sdk_version": SDK_VERSION,
            "python": platform.python_version(),
            "cards": cards,
            "components": self.templates.summary()["components"],
            "template_library": {
                "name": self.templates.catalog.get("name", ""),
                "version": self.templates.version,
                "api_whitelist": sorted(self.templates.api_whitelist),
            },
            "tiers": TIERS,
            "alarm_levels": ALARM_LEVELS,
            "alarm_conditions": ALARM_CONDITIONS,
            "scenarios": SCENARIOS,
            "states": STATES,
            "recommended_fps": RECOMMENDED_FPS,
            "limits": {
                "min_card_fps": 1,
                "max_card_fps": 10,
                "min_injection_fps": MIN_INJECTION_FPS,
                "max_injection_fps": MAX_INJECTION_FPS,
                "max_parameters": MAX_PROJECT_PARAMETERS,
                "max_cards": MAX_CARDS_PER_PROJECT,
                "max_components": MAX_COMPONENTS_PER_PROJECT,
            },
            "defaults": {
                "fps": DEFAULT_INJECTION_FPS,
                "duration_seconds": DEFAULT_DURATION_SECONDS,
                "scenario": "jitter",
                "seed": DEFAULT_SEED,
            },
        }

    # ------------------------------------------------------------------ 卡片激活/重置
    def set_active_card(self, card_id: str) -> dict[str, Any]:
        with self._lock:
            if self.project.card(card_id) is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            self.active_card_id = card_id
            self._save()
            return self.snapshot()

    def reset_demo(self, mode: str = "ready") -> dict[str, Any]:
        if mode not in ("ready", "draft"):
            raise InvalidInputError("mode 只能是 ready 或 draft")
        with self._lock:
            # 仅清理本服务创建的数据目录子项。
            for path in (self.outputs_dir, self.exports_dir):
                if path.exists():
                    shutil.rmtree(path)
            self._manifest_cache.clear()
            self._summary_cache.clear()
            self.project = build_demo_project()
            self.reports = {}
            self.active_reports = {}
            self.active_card_id = "current-trend"
            self._save()
            if mode == "ready":
                self._bootstrap_ready_locked()
            return self.snapshot()

    # ------------------------------------------------------------------ 编辑（自动另存草稿）
    def _edit_card_locked(self, card_id: str) -> CardSpec:
        card = self.project.card(card_id)
        if card is None:
            raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
        working = fork_draft_for_edit(card)
        self._replace_card(working)
        # 任何编辑都会使当前卡片的既有分析报告失效；历史报告仍保留。
        if card_id in self.active_reports:
            self.active_reports.pop(card_id, None)
        self.project.updated_at = now_iso()
        return working

    def _replace_card(self, card: CardSpec) -> None:
        for idx, existing in enumerate(self.project.cards):
            if existing.id == card.id:
                self.project.cards[idx] = card
                return
        raise NotFoundError(f"卡片不存在：{card.id}", code="CARD_NOT_FOUND")

    def _finish_edit(self, card_id: str) -> dict[str, Any]:
        self.active_card_id = card_id
        self._save()
        return self.snapshot()

    def add_component(self, card_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            working = self._edit_card_locked(card_id)
            comp = add_component(
                working,
                str(payload.get("type", "")),
                x=payload.get("x"),
                y=payload.get("y"),
                w=payload.get("w"),
                h=payload.get("h"),
                name=payload.get("name"),
                title=payload.get("title"),
            )
            state = self._finish_edit(card_id)
            return {"state": state, "component_id": comp.id}

    def update_component(self, card_id: str, component_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            working = self._edit_card_locked(card_id)
            comp = update_component(working, component_id, patch)
            state = self._finish_edit(card_id)
            return {"state": state, "component_id": comp.id}

    def bind_component(self, card_id: str, component_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            param_id = payload.get("param_id")
            param: TelemetryParam | None = None
            if param_id not in (None, ""):
                param = self.project.param(str(param_id))
                if param is None:
                    raise NotFoundError(f"遥测参数不存在：{param_id}", code="PARAM_NOT_FOUND")
            working = self._edit_card_locked(card_id)
            comp = bind_param(working, component_id, param)
            if param is None:
                comp.alarm = None
            state = self._finish_edit(card_id)
            return {"state": state, "component_id": comp.id}

    def remove_component(self, card_id: str, component_id: str) -> dict[str, Any]:
        with self._lock:
            working = self._edit_card_locked(card_id)
            remove_component(working, component_id)
            return self._finish_edit(card_id)

    def duplicate_component(self, card_id: str, component_id: str) -> dict[str, Any]:
        with self._lock:
            working = self._edit_card_locked(card_id)
            clone = duplicate_component(working, component_id)
            state = self._finish_edit(card_id)
            return {"state": state, "component_id": clone.id}

    def align_component(self, card_id: str, component_id: str, mode: str) -> dict[str, Any]:
        with self._lock:
            working = self._edit_card_locked(card_id)
            align_component(working, component_id, mode)
            return {"state": self._finish_edit(card_id), "component_id": component_id}

    def change_layer(self, card_id: str, component_id: str, direction: str) -> dict[str, Any]:
        with self._lock:
            working = self._edit_card_locked(card_id)
            change_layer(working, component_id, direction)
            return {"state": self._finish_edit(card_id), "component_id": component_id}

    # ------------------------------------------------------------------ 校验与生成
    def validate_card(self, card_id: str) -> dict[str, Any]:
        with self._lock:
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            result = self._validation_for(card)
            if card.state == "draft":
                submit_validation(card, valid=result.ok, error_count=len(result.errors))
            elif card.state == "validation_failed" and result.ok:
                revise_failed(card)
                submit_validation(card, valid=True, error_count=0)
            self.project.updated_at = now_iso()
            self._save()
            return {"state": self.snapshot(), "validation": result.to_dict()}

    def _generate_card_locked(self, card: CardSpec) -> GenerationResult:
        if card.state == "archived":
            raise ConflictError("已归档的卡片不可重新生成", code="CARD_ARCHIVED")
        if card.state in ("draft", "validation_failed"):
            result = self._validation_for(card)
            if not result.ok:
                if card.state == "draft":
                    submit_validation(card, valid=False, error_count=len(result.errors))
                    self.project.updated_at = now_iso()
                    self._save()
                raise ValidationFailedError(
                    "描述校验未通过：" + "；".join(i.message for i in result.errors[:4]),
                    [i.to_dict() for i in result.issues],
                )
            if card.state == "validation_failed":
                revise_failed(card)
            submit_validation(card, valid=True, error_count=0)
        if card.state not in ("validated", "generated", "tuned"):
            raise ConflictError(f"卡片当前状态 {card.state} 不可生成", code="INVALID_STATE_FOR_GENERATION")
        try:
            generation = self.generation.generate(self.project, card)
        except ValidationFailedError as exc:
            raise exc
        # 新清单已落盘；让下一次快照重新读取该卡片的摘要。
        self._summary_cache.clear()
        if card.state == "validated":
            mark_generated(
                card,
                detail=(
                    f"生成 {generation.relative_directory}；模板命中 {generation.template_hits}/{generation.component_count}；"
                    f"内容校验值 {generation.content_digest[:16]}…"
                ),
            )
        self.project.updated_at = now_iso()
        return generation

    def generate_card(self, card_id: str) -> dict[str, Any]:
        with self._lock:
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            generation = self._generate_card_locked(card)
            self.active_card_id = card.id
            self._save()
            return {
                "state": self.snapshot(),
                "generation": generation.to_dict(include_files=False),
                "validation": self._validation_for(card).to_dict(),
            }

    # ------------------------------------------------------------------ 调优
    def _analyze_card_locked(self, card: CardSpec, config: SimulationConfig) -> dict[str, Any]:
        if card.state == "archived":
            raise ConflictError("已归档的卡片不可再调优", code="CARD_ARCHIVED")
        if card.state in ("draft", "validation_failed", "validated"):
            self._generate_card_locked(card)
        elif card.state == "tuned":
            continue_tuning(card)
            # 当前版本已经存在生成物；重新生成保证与描述/模板一致。
            self._generate_card_locked(card)
        elif card.state == "generated":
            self._generate_card_locked(card)
        else:
            raise ConflictError(f"卡片状态 {card.state} 不可调优", code="INVALID_STATE_FOR_TUNING")
        generation = self._load_generation(card)
        outcome = self.tuning.analyze(card, self.project.protocol, config)
        report_id = new_report_id()
        report = build_baseline_report(
            report_id=report_id,
            project=self.project,
            card=card,
            config=config,
            evaluation=outcome.evaluation,
            advice=outcome.advice,
            generation=generation,
        )
        self.reports[report_id] = report
        self.active_reports[card.id] = report_id
        self.project.updated_at = now_iso()
        self._save()
        return report

    def analyze_card(self, card_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            config = SimulationConfig.from_dict(body)
        except (ValueError, TypeError) as exc:
            raise InvalidInputError(f"仿真参数非法：{exc}", code="SIMULATION_CONFIG_INVALID") from exc
        with self._lock:
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            report = self._analyze_card_locked(card, config)
            self.active_card_id = card.id
            self._save()
            return {"report": report, "state": self.snapshot()}

    def apply_tuning(self, card_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        report_id = str(payload.get("report_id", ""))
        advice_ids = payload.get("advice_ids") or []
        if not isinstance(advice_ids, list) or not advice_ids:
            raise InvalidInputError("请至少选择一条调优建议", code="NO_ADVICE_SELECTED")
        if not all(isinstance(x, str) for x in advice_ids):
            raise InvalidInputError("advice_ids 必须是字符串数组")
        with self._lock:
            report = self.reports.get(report_id)
            if report is None:
                raise NotFoundError(f"报告不存在：{report_id}", code="REPORT_NOT_FOUND")
            if report["status"] != "awaiting_writeback":
                raise ConflictError("该报告已完成回写，请重新运行基准仿真后再调优", code="REPORT_ALREADY_COMPLETED")
            if report["card"]["id"] != card_id:
                raise ConflictError("报告与卡片不匹配", code="REPORT_CARD_MISMATCH")
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            if card.version != report["card"]["version_before"]:
                raise ConflictError(
                    f"报告基于版本 {report['card']['version_before']}，当前卡片已是 {card.version}；请重新分析",
                    code="REPORT_STALE",
                )
            advice_map = {item["id"]: item for item in report.get("advice", [])}
            selected: list[Advice] = []
            seen: set[str] = set()
            for aid in advice_ids:
                if aid in seen:
                    continue
                seen.add(aid)
                raw = advice_map.get(aid)
                if raw is None:
                    raise InvalidInputError(f"建议编号不存在：{aid}", code="ADVICE_NOT_FOUND")
                selected.append(Advice.from_dict(raw))
            if not selected:
                raise InvalidInputError("请至少选择一条调优建议", code="NO_ADVICE_SELECTED")

            config = SimulationConfig.from_dict(report.get("simulation") or {})
            project_before = self.project.clone()
            try:
                outcome = self.tuning.write_back(
                    card,
                    self.project.protocol,
                    selected,
                    project_component_count=self.project.component_count(),
                )
            except RollbackError:
                # 控制器已在原卡片上记录回滚事件，状态与版本未变。
                self._save()
                raise
            self._replace_card(outcome.after)
            try:
                after_generation = self.generation.generate(self.project, outcome.after)
                after_eval = evaluate_card(
                    outcome.after,
                    self.project.protocol,
                    config,
                    realtime=config.realtime,
                )
                completed = complete_report(
                    report,
                    card_after=outcome.after,
                    after_evaluation=after_eval,
                    applied_advices=selected,
                    after_generation=after_generation,
                )
            except Exception:
                # 生成、复测或报告构造任一步骤异常：恢复整个项目快照，避免半提交状态。
                self.project = project_before
                self._summary_cache.clear()
                self._save()
                raise
            self.reports[report_id] = completed
            self.active_reports[card_id] = report_id
            self.active_card_id = card_id
            self.project.updated_at = now_iso()
            self._save()
            return {"report": completed, "state": self.snapshot()}

    def archive_card(self, card_id: str) -> dict[str, Any]:
        with self._lock:
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            archive(card)
            self.project.updated_at = now_iso()
            self._save()
            return self.snapshot()

    # ------------------------------------------------------------------ 报告与产物导出
    def get_report(self, report_id: str) -> dict[str, Any]:
        with self._lock:
            report = self.reports.get(report_id)
            if report is None:
                raise NotFoundError(f"报告不存在：{report_id}", code="REPORT_NOT_FOUND")
            return report

    def export_report(self, report_id: str, fmt: str = "md") -> tuple[str, str, str]:
        report = self.get_report(report_id)
        stem = f"{report_id}-{report['card']['id']}"
        if fmt == "md":
            return report_to_markdown(report), "text/markdown; charset=utf-8", f"{stem}.md"
        if fmt == "json":
            return report_to_json(report), "application/json; charset=utf-8", f"{stem}.json"
        raise InvalidInputError("报告导出格式仅支持 md 与 json", code="EXPORT_FORMAT_INVALID")

    def generated_tree(self, card_id: str) -> dict[str, Any]:
        with self._lock:
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            generation = self._load_generation(card)
            if generation is None:
                raise NotFoundError("当前描述版本尚未生成工程，请先执行校验并生成", code="GENERATED_NOT_FOUND")
            files = [
                {
                    "path": f["path"],
                    "bytes": f["bytes"],
                    "sha256": f["sha256"],
                    "kind": (
                        "arkts"
                        if f["path"].endswith(".ets")
                        else (
                            "typescript"
                            if f["path"].endswith(".ts")
                            else (
                                "config"
                                if f["path"].endswith((".json", ".json5"))
                                else ("doc" if f["path"].endswith((".md", ".txt")) else "binary")
                            )
                        )
                    ),
                    "language": _language_for(f["path"]),
                }
                for f in generation.files
            ]
            return {
                "card_id": card.id,
                "card_version": card.version,
                "directory": generation.relative_directory,
                "content_digest": generation.content_digest,
                "manifest": generation.manifest,
                "files": files,
            }

    def generated_file(self, card_id: str, rel_path: str) -> dict[str, Any]:
        with self._lock:
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            directory = (
                self.outputs_dir
                / safe_component(self.project.id)
                / safe_component(card.id)
                / card.version
            )
            if not directory.exists():
                raise NotFoundError("当前描述版本尚未生成工程", code="GENERATED_NOT_FOUND")
            if not rel_path or rel_path.startswith(("/", "\\")) or ":" in rel_path:
                raise InvalidInputError("文件路径非法", code="PATH_TRAVERSAL")
            rel = rel_path.replace("\\", "/")
            if not rel or ".." in Path(rel).parts:
                raise InvalidInputError("文件路径非法", code="PATH_TRAVERSAL")
            root = directory.resolve()
            path = (root / rel).resolve()
            if root not in path.parents and path != root:
                raise InvalidInputError("文件路径越界", code="PATH_TRAVERSAL")
            if not path.is_file():
                raise NotFoundError(f"文件不存在：{rel}", code="GENERATED_FILE_NOT_FOUND")
            raw = path.read_bytes()
            if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                return {"path": rel, "binary": True, "bytes": len(raw), "content": None, "language": "binary"}
            return {
                "path": rel,
                "binary": False,
                "bytes": len(raw),
                "content": raw.decode("utf-8", errors="replace"),
                "language": _language_for(rel),
            }

    def export_generated_zip(self, card_id: str) -> tuple[Path, str]:
        with self._lock:
            card = self.project.card(card_id)
            if card is None:
                raise NotFoundError(f"卡片不存在：{card_id}", code="CARD_NOT_FOUND")
            generation = self._load_generation(card)
            if generation is None:
                raise NotFoundError("当前描述版本尚未生成工程，无法导出", code="GENERATED_NOT_FOUND")
            self.exports_dir.mkdir(parents=True, exist_ok=True)
            filename = f"ohcg-{safe_component(card.id)}-{card.version}.zip"
            out = self.exports_dir / filename
            self.generation.package(generation, out)
            return out, filename


def _language_for(path: str) -> str:
    lower = path.lower()
    if lower.endswith(".ets"):
        return "arkts"
    if lower.endswith(".json") or lower.endswith(".json5"):
        return "json"
    if lower.endswith(".md"):
        return "markdown"
    if lower.endswith(".ts"):
        return "typescript"
    if lower.endswith(".txt"):
        return "text"
    return "text"
