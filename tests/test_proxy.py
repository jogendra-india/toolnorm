import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SERVER = [sys.executable, str(Path(__file__).with_name("fake_server.py"))]


def call(i, **arguments):
    params = {"name": "get", "arguments": arguments}
    return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": params}


def exchange(command, messages, **env):
    data = "".join(json.dumps(m) + "\n" for m in messages).encode()
    return subprocess.run(
        command, input=data, capture_output=True, timeout=30, env={**os.environ, **env}
    )


@pytest.fixture
def wrap(tmp_path):
    def run(messages, *flags, server=SERVER):
        command = [sys.executable, "-m", "toolnorm", "wrap", "--db", str(tmp_path / "t.db")]
        return exchange([*command, *flags, "--", *server], messages)

    return run


TRAINING = [call(i, n=i) for i in range(1, 31)]


def replies(done):
    return {m["id"]: m["result"] for m in map(json.loads, done.stdout.splitlines())}


def test_normal_traffic_is_passed_on_byte_for_byte(wrap):
    messages = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"é": "ü"}}]
    messages += [*TRAINING, call(40, mode="image"), call(41, mode="error")]
    assert wrap(messages).stdout == exchange(SERVER, messages).stdout


def test_a_warning_is_added_as_an_extra_block(wrap):
    content = replies(wrap([*TRAINING, call(99, mode="empty")]))[99]["content"]
    assert content[0] == {"type": "text", "text": "{}"}
    assert content[1]["text"].startswith("[ToolNorm] Warning:")


def test_warning_first(wrap):
    done = wrap([*TRAINING, call(99, mode="empty")], "--warning-first")
    assert "Warning" in replies(done)[99]["content"][0]["text"]


def test_observe_only_changes_nothing_but_logs(wrap):
    messages = [*TRAINING, call(99, mode="empty"), {"id": 100, "method": "tools/list"}]
    done = wrap(messages, "--observe-only")
    assert done.stdout == exchange(SERVER, messages).stdout
    assert b"[toolnorm] get: it is empty" in done.stderr


def test_what_was_learned_survives_a_restart(wrap):
    wrap(TRAINING)
    assert "Warning" in wrap([call(99, mode="empty")]).stdout.decode()


def test_a_flagged_structured_result_becomes_text(wrap):
    training = [call(i, n=i, mode="structured") for i in range(1, 31)]
    results = replies(wrap([*training, call(99, mode="structured-bad")]))
    assert "structuredContent" in results[30]  # normal results keep it
    bad = results[99]
    assert "structuredContent" not in bad
    assert bad["content"][0]["text"] == "summary only"
    assert json.loads(bad["content"][1]["text"])["name"] is None
    assert "`name` is null" in bad["content"][2]["text"]


def test_output_schemas_are_removed_unless_asked_to_keep_them(wrap):
    listing = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
    assert replies(wrap(listing))[1]["tools"] == [{"name": "get", "inputSchema": {}}]
    kept = wrap(listing, "--keep-structured")
    assert kept.stdout == exchange(SERVER, listing).stdout


def test_exit_code_is_passed_on(wrap):
    assert wrap([call(1, mode="exit")]).returncode == 3
    assert wrap([], server=["no-such-command-here"]).returncode == 127


def test_the_server_still_runs_if_the_database_cannot_be_opened(tmp_path):
    (tmp_path / "file").write_text("")
    command = [sys.executable, "-m", "toolnorm", "wrap", "--db", str(tmp_path / "file" / "t.db")]
    done = exchange([*command, "--", *SERVER], TRAINING)
    assert done.stdout == exchange(SERVER, TRAINING).stdout
    assert b"running without checks" in done.stderr


def test_a_crash_inside_a_check_does_not_lose_the_result():
    from toolnorm.proxy import Interceptor

    class Broken:
        def check(self, *_):
            raise RuntimeError("boom")

    interceptor = Interceptor(Broken())
    interceptor.from_client(json.dumps(call(1)).encode())
    with pytest.raises(RuntimeError):  # ``run`` catches this and sends the original line
        interceptor.from_server(b'{"id":1,"result":{"content":[]}}\n')


def test_the_proxy_ends_when_the_server_dies_first(tmp_path):
    command = [sys.executable, "-m", "toolnorm", "wrap", "--db", str(tmp_path / "t.db"), "--"]
    proxy = subprocess.Popen(
        [*command, *SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    proxy.stdin.write((json.dumps(call(1, mode="exit")) + "\n").encode())
    proxy.stdin.flush()  # stdin stays open: the client is still there
    assert proxy.wait(timeout=15) == 3
    assert b"Fatal" not in proxy.stderr.read()
    for stream in (proxy.stdin, proxy.stdout, proxy.stderr):
        stream.close()
