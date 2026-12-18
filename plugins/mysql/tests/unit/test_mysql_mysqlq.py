"""mysqlq.py's fixture protocol: replay needs neither PyMySQL nor a credential."""
import json

from mysql_base import mysqlq


def test_replay_and_mismatch(tmp_path, capsys):
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps([{"argv": ["mysql", "{}"], "rc": 0, "stdout": "{\"results\": {}}\n", "stderr": ""}]))
    env = {"RW_SHIM_MODE": "replay", "RW_SHIM_CALLS": str(calls), "RW_SHIM_STATE": str(tmp_path / "state"),
           "RW_SHIM_MISMATCH": str(tmp_path / "mismatch")}
    assert mysqlq.main(["{}"], env) == 0
    assert capsys.readouterr().out == "{\"results\": {}}\n"
    assert mysqlq.main(["{\"x\": 1}"], env) == mysqlq.MISMATCH_EXIT
    assert "expected no further call" in (tmp_path / "mismatch").read_text()


def test_bad_request_and_ssl_mode(monkeypatch, capsys):
    assert mysqlq.run(["mysql"]) == 4
    monkeypatch.setenv("MYSQL_SSL_MODE", "verify_ca")
    assert mysqlq.run(["mysql", "{}"]) in (3, 4)
