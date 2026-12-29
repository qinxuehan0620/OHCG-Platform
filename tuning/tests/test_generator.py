"""生成引擎与模板库测试：结构、模板命中、回退、幂等、打包。"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from ohcg.errors import OHCGError, TemplateError, ValidationFailedError
from ohcg.generator import GenerationController
from ohcg.lifecycle import mark_generated, submit_validation
from ohcg.seed import build_demo_project
from ohcg.templates import TemplateRepository, render_template
from ohcg.utils import hash_file_tree

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = ROOT / "ohcg" / "template_library"


def _generated_project(card_id: str = "current-trend"):
    project = build_demo_project()
    card = project.card(card_id)
    assert card is not None
    submit_validation(card, valid=True)
    mark_generated(card)
    return project, card


def test_generate_expected_project_structure_and_manifest(tmp_path: Path):
    project, card = _generated_project()
    before = project.to_dict()
    controller = GenerationController(TemplateRepository(), tmp_path / "generated")
    result = controller.generate(project, card)
    assert project.to_dict() == before  # 生成过程不反向修改描述
    assert result.card_version == "1.0.0"
    assert result.template_hits == 2 and result.component_count == 2
    assert result.template_hit_rate == 1.0
    assert result.manifest["sdk_version"] == "API 12"
    assert result.manifest["template_library"]["version"] == "1.0.0"
    assert result.manifest["compile_status"] == "not_verified_in_this_environment"
    assert result.manifest["fallback_components"] == []
    assert result.manifest["subscribed_params"] == ["BUS_CURRENT"]
    assert len(result.files) == 22
    assert result.content_digest == result.manifest["content_digest"]

    root = result.directory
    expected = [
        "AppScope/app.json5",
        "AppScope/resources/base/media/app_icon.png",
        "build-profile.json5",
        "oh-package.json5",
        "hvigorfile.ts",
        "entry/build-profile.json5",
        "entry/src/main/module.json5",
        "entry/src/main/ets/entryability/EntryAbility.ets",
        "entry/src/main/ets/widget/WidgetCardAbility.ets",
        "entry/src/main/ets/widget/pages/WidgetCard.ets",
        "entry/src/main/ets/pages/Index.ets",
        "entry/src/main/ets/common/TelemetryStore.ets",
        "entry/src/main/resources/base/profile/form_config.json",
        "entry/src/main/resources/base/profile/main_pages.json",
        "entry/src/main/resources/base/element/string.json",
        "entry/src/main/resources/base/element/color.json",
        "entry/src/main/resources/base/media/icon.png",
        "OHCG_GENERATION_NOTES.md",
        "OHCG_GENERATION_LOG.txt",
        "ohcg_generation_manifest.json",
    ]
    for rel in expected:
        assert (root / rel).is_file(), rel

    # 所有 JSON / JSON5 都应是合法 JSON（模板使用带引号的键）。
    for path in sorted(root.rglob("*")):
        if path.suffix in (".json", ".json5"):
            json.loads(path.read_text(encoding="utf-8"))
    # 图标资源为真实 PNG。
    assert (root / "AppScope/resources/base/media/app_icon.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # 生成源码反映描述内容：标题、绑定参数、位置和模板注释。
    widget = (root / "entry/src/main/ets/widget/pages/WidgetCard.ets").read_text(encoding="utf-8")
    assert "电源电流趋势" in widget
    assert "comp-current-chart" in widget
    assert "BUS_CURRENT" in widget
    assert "x: '4.00%'" in widget and "width('92.00%')" in widget
    assert "{{" not in widget and "}}" not in widget
    store = (root / "entry/src/main/ets/common/TelemetryStore.ets").read_text(encoding="utf-8")
    assert "'BUS_CURRENT'" in store
    assert "{{" not in store
    manifest = json.loads((root / "ohcg_generation_manifest.json").read_text(encoding="utf-8"))
    assert all(c["hit"] for c in manifest["components"])
    assert manifest["components"][0]["template"]["id"].startswith("timeline_chart@")


def test_generation_is_idempotent_across_output_roots(tmp_path: Path):
    project, card = _generated_project()
    controller = GenerationController(TemplateRepository())
    first = controller.generate(project, card, output_root=tmp_path / "a")
    second = controller.generate(project, card, output_root=tmp_path / "b")
    assert first.content_digest == second.content_digest
    assert hash_file_tree(first.directory) == hash_file_tree(second.directory)
    # 同一输出根重复生成也保持字节一致，且临时目录被清理。
    third = controller.generate(project, card, output_root=tmp_path / "a")
    assert hash_file_tree(first.directory) == hash_file_tree(third.directory)
    staging = tmp_path / "a" / ".staging"
    assert not any(staging.iterdir()) if staging.exists() else True


def test_missing_component_template_uses_generic_fallback(tmp_path: Path):
    lib = tmp_path / "lib"
    shutil.copytree(LIBRARY, lib)
    catalog_path = lib / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    catalog["component_templates"]["timeline_chart"]["file"] = "components/removed.ets.tmpl"
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    project, card = _generated_project()
    controller = GenerationController(TemplateRepository(lib), tmp_path / "out")
    result = controller.generate(project, card)
    assert result.template_hits == 1 and result.component_count == 2
    assert result.template_hit_rate == 0.5
    assert len(result.manifest["fallback_components"]) == 1
    fallback = result.manifest["fallback_components"][0]
    assert fallback["component_id"] == "comp-current-chart"
    assert "缺失" in fallback["reason"]
    widget = (result.directory / "entry/src/main/ets/widget/pages/WidgetCard.ets").read_text(encoding="utf-8")
    assert "通用骨架回退" in widget
    notes = (result.directory / "OHCG_GENERATION_NOTES.md").read_text(encoding="utf-8")
    assert "回退提示" in notes and "comp-current-chart" in notes


def test_api_whitelist_and_sdk_compatibility(tmp_path: Path):
    repo = TemplateRepository()
    report = repo.verify_api_whitelist()
    assert report["ok"] and report["checked_templates"] == 8
    repo.verify_sdk_compatibility("API 12")
    with pytest.raises(TemplateError) as exc:
        repo.verify_sdk_compatibility("API 18")
    assert exc.value.code == "SDK_INCOMPATIBLE"

    lib = tmp_path / "lib"
    shutil.copytree(LIBRARY, lib)
    catalog_path = lib / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    catalog["component_templates"]["telemetry_value"]["apis"].append("EvilNativeBridge")
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(TemplateError) as exc:
        TemplateRepository(lib).verify_api_whitelist()
    assert exc.value.code == "API_WHITELIST_VIOLATION"


def test_missing_base_template_fails_without_half_target(tmp_path: Path):
    lib = tmp_path / "lib"
    shutil.copytree(LIBRARY, lib)
    catalog_path = lib / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    catalog["project_files"].append({"path": "broken.txt", "template": "base/does-not-exist.tmpl"})
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    project, card = _generated_project()
    controller = GenerationController(TemplateRepository(lib), tmp_path / "out")
    with pytest.raises(TemplateError) as exc:
        controller.generate(project, card)
    assert exc.value.code == "BASE_TEMPLATE_MISSING"
    target = tmp_path / "out" / "ohcg-demo" / "current-trend" / "1.0.0"
    assert not target.exists()  # 不产生半成品目标目录
    # 异常流 5a：保留中间产物
    staging = tmp_path / "out" / ".staging" / "ohcg-demo-current-trend-1.0.0"
    assert staging.exists()


def test_generate_requires_valid_and_generated_ready_state(tmp_path: Path):
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    controller = GenerationController(TemplateRepository(), tmp_path / "out")
    with pytest.raises(OHCGError) as exc:
        controller.generate(project, card)
    assert exc.value.code == "INVALID_STATE"
    # 卡片本身有效但仍是草稿：生成器要求先经过校验状态迁移
    from ohcg.validation import validate_project

    # 直接设置冲突/超限，触发校验失败
    submit_validation(card, valid=True)
    mark_generated(card)
    card.components[0].x = 80
    with pytest.raises(ValidationFailedError):
        controller.generate(project, card)
    assert validate_project(project).ok is False


def test_render_template_rejects_missing_variable():
    with pytest.raises(TemplateError) as exc:
        render_template("hello {{ missing }}", {"present": 1})
    assert exc.value.code == "TEMPLATE_VARIABLE_MISSING"
    assert render_template("{{ a }} + {{b}}", {"a": 1, "b": 2}) == "1 + 2"


def test_export_and_package_generated_result(tmp_path: Path):
    project, card = _generated_project()
    controller = GenerationController(TemplateRepository(), tmp_path / "generated")
    result = controller.generate(project, card)
    exported = controller.export(result, tmp_path / "exported")
    assert exported.is_dir()
    assert (exported / "entry/src/main/ets/widget/pages/WidgetCard.ets").is_file()
    zip1 = controller.package(result, tmp_path / "zips" / "one.zip")
    zip2 = controller.package(controller.generate(project, card), tmp_path / "zips" / "two.zip")
    assert zip1.read_bytes() == zip2.read_bytes()  # 固定条目时间戳，可复现
    with zipfile.ZipFile(zip1) as zf:
        names = set(zf.namelist())
        assert "entry/src/main/ets/widget/pages/WidgetCard.ets" in names
        assert "ohcg_generation_manifest.json" in names
        assert "OHCG_GENERATION_NOTES.md" in names
        assert all(".." not in n for n in names)


def test_user_title_with_double_braces_is_not_mistaken_for_unresolved_template(tmp_path: Path):
    """合法标题包含 {{...}} 文本时应正常生成，不能被占位符泄漏检查误报。"""

    project, card = _generated_project()
    chart = card.component("comp-current-chart")
    assert chart is not None
    chart.props["title"] = "电流 {{A}} 趋势"
    card.name = "电源{{趋势}}"
    result = GenerationController(TemplateRepository(), tmp_path / "out").generate(project, card)
    widget = (result.directory / "entry/src/main/ets/widget/pages/WidgetCard.ets").read_text(encoding="utf-8")
    assert "电流 {{A}} 趋势" in widget
    assert result.content_digest
    notes = (result.directory / "OHCG_GENERATION_NOTES.md").read_text(encoding="utf-8")
    assert "电源{{趋势}}" in notes


def test_export_rejects_existing_file_as_target(tmp_path: Path):
    project, card = _generated_project()
    controller = GenerationController(TemplateRepository(), tmp_path / "generated")
    result = controller.generate(project, card)
    target = tmp_path / "not-a-directory"
    target.write_text("occupied", encoding="utf-8")
    with pytest.raises(OHCGError) as exc:
        controller.export(result, target)
    assert exc.value.code == "EXPORT_TARGET_INVALID"
    assert target.read_text(encoding="utf-8") == "occupied"  # 不覆盖原文件
