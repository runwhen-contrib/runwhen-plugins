import importlib.util
from pathlib import Path

import pytest

AUTH = Path(__file__).resolve().parents[2] / "connectors/mysql/auth/password.py"
spec = importlib.util.spec_from_file_location("mysql_auth_password", AUTH)
auth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auth)


def env_for(tmp_path, **inputs):
    ref = tmp_path / "ref"
    ref.mkdir()
    (ref / "password").write_text("s3cret#^1\n")
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_OUT_ENV": str(tmp_path / "out"), "RW_AUTH_OUT_ERROR": str(tmp_path / "err")}
    env.update({f"RW_AUTH_INPUT_{k}": v for k, v in inputs.items()})
    return env


def test_builds_the_client_environment(tmp_path):
    env = env_for(tmp_path, HOST="db.example", USER="runwhen_ro+mysql-fraudprod-217", SSL_MODE="preferred")
    assert auth.main(env) == 0
    assert (tmp_path / "out").read_text().splitlines() == [
        "MYSQL_HOST=db.example", "MYSQL_PORT=3306", "MYSQL_USER=runwhen_ro+mysql-fraudprod-217",
        "MYSQL_PASSWORD=s3cret#^1", "MYSQL_DATABASE=", "MYSQL_SSL_MODE=preferred"]


@pytest.mark.parametrize("inputs, needle", [({"USER": "u"}, "input host is required"),
                                            ({"HOST": "h", "USER": "u", "PORT": "99999"}, "port"),
                                            ({"HOST": "h", "USER": "u", "SSL_MODE": "verify_ca"}, "sslMode")])
def test_refuses_bad_inputs(tmp_path, inputs, needle):
    env = env_for(tmp_path, **inputs)
    assert auth.main(env) == 1
    err = (tmp_path / "err").read_text()
    assert needle in err and "s3cret" not in err
