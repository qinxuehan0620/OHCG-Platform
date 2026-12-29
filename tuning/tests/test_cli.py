"""CLI 回归测试：`python run.py --port ...` 默认等价于 `serve`。"""

from __future__ import annotations

import pytest

from ohcg import __main__ as cli


def test_default_command_is_serve(monkeypatch):
    captured = {}

    def fake_serve(args):
        captured["host"] = args.host
        captured["port"] = args.port
        captured["draft"] = args.draft
        captured["open"] = args.open
        return 0

    monkeypatch.setattr(cli, "_cmd_serve", fake_serve)
    assert cli.main(["--port", "5123", "--draft"]) == 0
    assert captured == {"host": "127.0.0.1", "port": 5123, "draft": True, "open": False}


def test_explicit_serve_command(monkeypatch):
    captured = {}

    def fake_serve(args):
        captured["port"] = args.port
        captured["draft"] = args.draft
        return 0

    monkeypatch.setattr(cli, "_cmd_serve", fake_serve)
    assert cli.main(["serve", "--port", "5001"]) == 0
    assert captured == {"port": 5001, "draft": False}


def test_info_command_prints_environment(capsys):
    assert cli.main(["info"]) == 0
    output = capsys.readouterr().out
    assert "OHCG" in output
    assert "Python" in output
    assert "3.12" in output
    assert "API 12" in output


def test_version_flag_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert "1.0.0" in capsys.readouterr().out
