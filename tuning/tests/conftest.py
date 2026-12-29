"""pytest 共享夹具：临时数据目录、已预热服务与 Flask 测试客户端。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ohcg.service import OHCGService  # noqa: E402
from ohcg.web import create_app  # noqa: E402


@pytest.fixture()
def service(tmp_path: Path) -> OHCGService:
    """已预热：current-trend 已生成 1.0.0 并有 awaiting_writeback 基准报告。"""

    return OHCGService(tmp_path / "data", auto_bootstrap=True)


@pytest.fixture()
def draft_service(tmp_path: Path) -> OHCGService:
    """三张卡片均为草稿，无生成物与报告。"""

    return OHCGService(tmp_path / "data", auto_bootstrap=False)


@pytest.fixture()
def app(tmp_path: Path):
    """独立、已预热的 Flask 应用；通过 app.extensions['ohcg'] 访问服务。"""

    return create_app(data_dir=tmp_path / "api-data", auto_bootstrap=True, testing=True)


@pytest.fixture()
def client(app):
    return app.test_client()
