"""调优控制器（分析类图 control 类）：仿真分析、建议生成、回写与复测。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .advisor import Advice, apply_patches, generate_advice
from .errors import ConflictError, RollbackError
from .lifecycle import continue_tuning, mark_writeback
from .metrics import EvaluationResult, evaluate_card
from .models import CardSpec, StateEvent, TelemetryParam
from .simulator import SimulationConfig
from .utils import bump_version, now_iso
from .validation import ValidationResult, validate_card


@dataclass
class AnalysisOutcome:
    config: SimulationConfig
    evaluation: EvaluationResult
    advice: list[Advice] = field(default_factory=list)


@dataclass
class WritebackOutcome:
    before: CardSpec
    after: CardSpec
    applied_advices: list[Advice]
    validation: ValidationResult
    continued_from_tuned: bool = False


class TuningController:
    """编排「仿真运行 → 分析指标 → 建议 → 回写」的纯领域控制器。

    服务层负责持久化、重新生成工程与报告；本类只操作描述对象，便于单元测试。
    """

    def analyze(
        self,
        card: CardSpec,
        params: list[TelemetryParam],
        config: SimulationConfig,
        *,
        realtime: bool | None = None,
    ) -> AnalysisOutcome:
        evaluation = evaluate_card(card, params, config, realtime=realtime)
        advice = generate_advice(card, evaluation, config)
        return AnalysisOutcome(config=config, evaluation=evaluation, advice=advice)

    def write_back(
        self,
        card: CardSpec,
        params: list[TelemetryParam],
        selected_advices: list[Advice],
        *,
        project_component_count: int | None = None,
    ) -> WritebackOutcome:
        """把所选建议回写为新的描述版本，校验通过后状态迁移到「已调优」。

        回写后校验失败时回滚到上一版本（状态、版本与描述内容均不变），并抛出
        RollbackError；原对象仅追加一条回滚审计事件。
        """

        if not selected_advices:
            raise ConflictError("至少选择一条调优建议后再回写", code="NO_ADVICE_SELECTED")
        if card.state not in ("generated", "tuned"):
            raise ConflictError(
                f"卡片当前为「{card.state}」，只有已生成/已调优的描述才能回写建议",
                code="INVALID_STATE_FOR_WRITEBACK",
            )
        before = card.clone()
        working = card.clone()
        continued = False
        if working.state == "tuned":
            continue_tuning(working)
            continued = True
        patches: list[dict[str, Any]] = []
        for adv in selected_advices:
            patches.extend(adv.patches)
        try:
            proposed = apply_patches(working, patches)
            proposed.version = bump_version(before.version, "minor")
        except (ValueError, TypeError, KeyError) as exc:
            self._record_rollback(card, f"补丁应用失败：{exc}")
            raise RollbackError(
                f"调优回写失败，已回滚到 {before.version}：{exc}",
                [{"code": "ADVICE_PATCH_INVALID", "severity": "error", "message": str(exc), "path": "advice.patches"}],
            ) from exc
        # 校验使用 bump 后的版本；校验失败同样回滚，原描述对象不被替换。
        validation = validate_card(proposed, params, project_component_count=project_component_count)
        if not validation.ok:
            self._record_rollback(card, "回写后校验失败：" + "；".join(i.message for i in validation.errors[:3]))
            raise RollbackError(
                f"回写后校验失败，已回滚到 {before.version}，请检查建议参数",
                [i.to_dict() for i in validation.issues],
            )
        mark_writeback(
            proposed,
            detail=f"采纳 {len(selected_advices)} 条建议：{', '.join(a.id for a in selected_advices)}",
        )
        return WritebackOutcome(
            before=before,
            after=proposed,
            applied_advices=list(selected_advices),
            validation=validation,
            continued_from_tuned=continued,
        )

    @staticmethod
    def _record_rollback(card: CardSpec, detail: str) -> None:
        card.history.append(
            StateEvent(
                action="回写失败，已回滚",
                from_state=card.state,
                to_state=card.state,
                version=card.version,
                at=now_iso(),
                detail=detail,
            )
        )
