import pytest

from toolnorm import ToolNorm
from toolnorm.cli import main, server_name


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    monkeypatch.setenv("TOOLNORM_DB", str(path))
    guard = ToolNorm(server="shop")
    for i in range(40):
        guard.check("orders", {"i": i}, {"id": i + 1, "<b>": "x", "items": [i] * (i % 3 + 1)})
    guard.check("orders", {"i": 99}, {})
    guard.close()
    return path


def test_status_show_history(db, capsys):
    assert main(["status"]) == 0
    assert "orders" in capsys.readouterr().out
    assert main(["show", "orders"]) == 0
    out = capsys.readouterr().out
    assert "1 to 40" in out
    assert "40 normal results" in out
    assert main(["history"]) == 0
    assert "it is empty" in capsys.readouterr().out
    assert main(["show", "nope"]) == 1


def test_report_is_escaped(db, tmp_path):
    out = tmp_path / "r.html"
    assert main(["report", "-o", str(out)]) == 0
    text = out.read_text()
    assert "orders" in text
    assert "<b>`" not in text
    assert "it is empty" in text


def test_accept_and_forget(db, capsys):
    assert main(["accept", "orders"]) == 0
    guard = ToolNorm(server="shop")
    assert guard.check("orders", {"i": 100}, {}).ok
    guard.close()
    assert main(["forget", "orders"]) == 0
    assert main(["forget", "orders"]) == 1
    capsys.readouterr()
    main(["status"])
    assert "Nothing learned" in capsys.readouterr().out


def test_a_name_shared_by_two_servers_needs_a_choice(db, capsys):
    guard = ToolNorm(server="other")
    guard.check("orders", {}, {"id": 1})
    guard.close()
    assert main(["forget", "orders"]) == 1
    assert main(["forget", "orders", "--server", "other"]) == 0


def test_demo_flags_every_bad_result_and_only_those(capsys):
    assert main(["demo", "--fast"]) == 0
    out = capsys.readouterr().out
    assert out.count("[ToolNorm] Warning") == 5
    assert out.count("no warning") == 1
    assert "Warnings: 0" in out


@pytest.mark.parametrize(
    ("command", "name"),
    [
        (["npx", "-y", "@scope/server-files@1.2", "/tmp"], "server-files"),
        (["uvx", "mcp-server-git"], "mcp-server-git"),
        (["python", "/opt/tools/server.py"], "server.py"),
        (["my-server"], "my-server"),
    ],
)
def test_server_name(command, name):
    assert server_name(command) == name
