# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from kafka_base.admin import Broker
from kafka_base.explore import check_command
from kafka_base.text import cut


def main(ctx, command, pod="", container="", bootstrap_server="localhost:9092"):
    tool, args = check_command(command)
    b = Broker(ctx, pod, container, bootstrap_server)
    out, err = b.run(tool, *args)
    limit = ctx.settings.max_output_bytes
    size = len(out.encode())
    return {"result": {"broker": b.where(), "argv": [tool, "--bootstrap-server", bootstrap_server, *args],
                       "stdout": cut(out, limit), "stderr": cut(err, 16384), "bytes": size, "truncated": size > limit}}
