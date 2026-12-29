"""Flask Web 层：为低保真原型提供 JSON API 与静态前端。"""

from __future__ import annotations

import logging
import os
import platform
import traceback
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flask import Flask, Response, jsonify, render_template, request, send_file

from . import __version__
from .errors import InvalidInputError, OHCGError
from .service import OHCGService
from .templates import TemplateRepository

ROOT = Path(__file__).resolve().parent.parent
logger = logging.getLogger("ohcg.web")
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'self'"
)


def _json_body() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise InvalidInputError("请求体必须是 JSON 对象", code="JSON_BODY_INVALID")
    return data


def create_app(
    *,
    data_dir: str | Path | None = None,
    template_repository: TemplateRepository | None = None,
    auto_bootstrap: bool = True,
    testing: bool = False,
) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(ROOT / "web" / "templates"),
        static_folder=str(ROOT / "web" / "static"),
        static_url_path="/static",
    )
    app.config["JSON_AS_ASCII"] = False
    app.config["TESTING"] = testing
    # 仅本机 JSON 原型：限制请求体，避免大请求占用内存/磁盘；最大 1 MiB 足够提交单个描述。
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
    app.json.ensure_ascii = False
    if data_dir is None:
        data_dir = os.environ.get("OHCG_DATA_DIR") or str(ROOT / "data")
    service = OHCGService(
        Path(data_dir),
        template_repository=template_repository,
        auto_bootstrap=auto_bootstrap,
    )
    app.extensions["ohcg"] = service

    # ------------------------------------------------------------------ 页面
    @app.get("/")
    def index() -> str:
        return render_template(
            "index.html",
            app_version=__version__,
            python_version=platform.python_version(),
        )

    @app.get("/favicon.ico")
    def favicon() -> Response:
        icon = self_static_path("favicon.svg")
        if icon.exists():
            return send_file(icon, mimetype="image/svg+xml")
        return Response(status=204)

    def self_static_path(name: str) -> Path:
        return ROOT / "web" / "static" / name

    @app.before_request
    def block_cross_origin_mutations():
        """同源防护：浏览器跨站表单/脚本不得修改本地状态（CSRF）。

        不依赖 cookie 会话，而是校验浏览器自动携带的 Origin / Sec-Fetch-Site。
        非浏览器客户端（curl、pytest test_client、采集脚本）不带这些头时保持可用。
        """

        if not request.path.startswith("/api/") or request.method not in _UNSAFE_METHODS:
            return None
        origin = request.headers.get("Origin")
        if origin:
            try:
                origin_host = urlsplit(origin).netloc.lower()
            except ValueError:
                origin_host = ""
            if origin_host != request.host.lower():
                return jsonify({"error": {"code": "CROSS_ORIGIN_BLOCKED", "message": "已拒绝跨站修改请求"}}), 403
        site = request.headers.get("Sec-Fetch-Site", "").lower()
        if site in {"cross-site", "same-site"}:
            return jsonify({"error": {"code": "CROSS_ORIGIN_BLOCKED", "message": "已拒绝跨站修改请求"}}), 403
        return None

    @app.after_request
    def no_store_api(response: Response) -> Response:
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.path == "/":
            response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = _CONTENT_SECURITY_POLICY
        return response

    # ------------------------------------------------------------------ 元信息与状态
    @app.get("/api/health")
    def api_health() -> Response:
        return jsonify(
            {
                "status": "ok",
                "service": "ohcg",
                "version": __version__,
                "python": platform.python_version(),
                "sdk_version": "API 12",
            }
        )

    @app.get("/api/meta")
    def api_meta() -> Response:
        return jsonify(service.meta())

    @app.get("/api/state")
    def api_state() -> Response:
        return jsonify(service.snapshot())

    @app.post("/api/reset")
    def api_reset() -> Response:
        body = _json_body()
        return jsonify(service.reset_demo(str(body.get("mode", "ready"))))

    @app.post("/api/cards/<card_id>/activate")
    def api_activate(card_id: str) -> Response:
        return jsonify(service.set_active_card(card_id))

    # ------------------------------------------------------------------ 装配
    @app.post("/api/cards/<card_id>/components")
    def api_add_component(card_id: str) -> Response:
        return jsonify(service.add_component(card_id, _json_body())), 201

    @app.put("/api/cards/<card_id>/components/<component_id>")
    def api_update_component(card_id: str, component_id: str) -> Response:
        return jsonify(service.update_component(card_id, component_id, _json_body()))

    @app.delete("/api/cards/<card_id>/components/<component_id>")
    def api_remove_component(card_id: str, component_id: str) -> Response:
        return jsonify(service.remove_component(card_id, component_id))

    @app.post("/api/cards/<card_id>/components/<component_id>/duplicate")
    def api_duplicate_component(card_id: str, component_id: str) -> Response:
        return jsonify(service.duplicate_component(card_id, component_id)), 201

    @app.post("/api/cards/<card_id>/components/<component_id>/bind")
    def api_bind_component(card_id: str, component_id: str) -> Response:
        return jsonify(service.bind_component(card_id, component_id, _json_body()))

    @app.post("/api/cards/<card_id>/components/<component_id>/align")
    def api_align_component(card_id: str, component_id: str) -> Response:
        body = _json_body()
        return jsonify(service.align_component(card_id, component_id, str(body.get("mode", ""))))

    @app.post("/api/cards/<card_id>/components/<component_id>/layer")
    def api_layer_component(card_id: str, component_id: str) -> Response:
        body = _json_body()
        return jsonify(service.change_layer(card_id, component_id, str(body.get("direction", ""))))

    # ------------------------------------------------------------------ 校验/生成/归档
    @app.post("/api/cards/<card_id>/validate")
    def api_validate(card_id: str) -> Response:
        return jsonify(service.validate_card(card_id))

    @app.post("/api/cards/<card_id>/generate")
    def api_generate(card_id: str) -> Response:
        return jsonify(service.generate_card(card_id))

    @app.post("/api/cards/<card_id>/archive")
    def api_archive(card_id: str) -> Response:
        return jsonify(service.archive_card(card_id))

    # ------------------------------------------------------------------ 调优与报告
    @app.post("/api/cards/<card_id>/tuning/analyze")
    def api_analyze(card_id: str) -> Response:
        return jsonify(service.analyze_card(card_id, _json_body()))

    @app.post("/api/cards/<card_id>/tuning/apply")
    def api_apply(card_id: str) -> Response:
        return jsonify(service.apply_tuning(card_id, _json_body()))

    @app.get("/api/reports/<report_id>")
    def api_report(report_id: str) -> Response:
        return jsonify(service.get_report(report_id))

    @app.get("/api/reports/<report_id>/export")
    def api_export_report(report_id: str) -> Response:
        fmt = request.args.get("format", "md").lower()
        content, mimetype, filename = service.export_report(report_id, fmt)
        response = Response(content, mimetype=mimetype.split(";")[0])
        response.headers["Content-Type"] = mimetype
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    # ------------------------------------------------------------------ 生成物
    @app.get("/api/cards/<card_id>/generated")
    def api_generated_tree(card_id: str) -> Response:
        return jsonify(service.generated_tree(card_id))

    @app.get("/api/cards/<card_id>/generated/file")
    def api_generated_file(card_id: str) -> Response:
        rel_path = request.args.get("path", "")
        if not rel_path:
            raise InvalidInputError("缺少 path 查询参数", code="PATH_REQUIRED")
        return jsonify(service.generated_file(card_id, rel_path))

    @app.get("/api/cards/<card_id>/export")
    def api_export_zip(card_id: str) -> Response:
        path, filename = service.export_generated_zip(card_id)
        response = Response(path.read_bytes(), mimetype="application/zip")
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    # ------------------------------------------------------------------ 错误处理
    @app.errorhandler(OHCGError)
    def handle_ohcg(exc: OHCGError):
        if request.path.startswith("/api/"):
            return jsonify(exc.to_dict()), exc.status
        return exc.message, exc.status

    @app.errorhandler(ValueError)
    def handle_value(exc: ValueError):
        if request.path.startswith("/api/"):
            return jsonify({"error": {"code": "INVALID_INPUT", "message": str(exc)}}), 422
        return str(exc), 422

    @app.errorhandler(404)
    def handle_404(exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": {"code": "NOT_FOUND", "message": "接口或资源不存在"}}), 404
        return render_template("index.html", app_version=__version__, python_version=platform.python_version()), 404

    @app.errorhandler(405)
    def handle_405(exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": {"code": "METHOD_NOT_ALLOWED", "message": "请求方法不被该接口支持"}}), 405
        return "请求方法不被支持", 405

    @app.errorhandler(413)
    def handle_413(exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": {"code": "PAYLOAD_TOO_LARGE", "message": "请求体超过 1 MiB 限制"}}), 413
        return "请求体过大", 413

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):
        logger.error("Unhandled error on %s: %s\n%s", request.path, exc, traceback.format_exc())
        if app.config.get("TESTING"):
            raise exc
        if request.path.startswith("/api/"):
            return (
                jsonify(
                    {
                        "error": {
                            "code": "INTERNAL_ERROR",
                            "message": "服务内部错误，请查看服务端日志",
                        }
                    }
                ),
                500,
            )
        return "服务内部错误", 500

    return app
