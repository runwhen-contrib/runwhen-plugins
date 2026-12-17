# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

import json
import os

from runwhen_capability.sync import SyncClient, load_credential

from splunk_base import discovery as dc
from splunk_base.errors import RwError


def main(ctx):
    settings = ctx.settings
    outputs, sync = dc.discover(
        ctx, settings.max_items, settings.discover_hosts, settings.host_window, settings.search_timeout
    )
    # an artifact output is a file under $RW_OUT; the script returns no value for it
    out_dir = os.environ.get("RW_OUT")
    if not out_dir:
        raise RwError("internal", "RW_OUT is not set: nowhere to write the sync artifact")
    with open(os.path.join(out_dir, "sync.json"), "w", encoding="utf-8") as out:
        json.dump(sync, out, indent=2, sort_keys=True)
        out.write("\n")

    # runwhen/sync is minted per run by the lease: a file path or inline JSON. Without it
    # (rwtask run, tests) the sync is only written to the artifact.
    credential = os.environ.get("RW_SYNC_CREDENTIAL")
    if credential:
        client = SyncClient(load_credential(credential))
        commit, rejected = client.push(sync)
        if rejected:
            codes = sorted({r.get("code") for r in rejected})
            ctx.error("internal", f"the platform rejected {len(rejected)} items: {codes}", scope="sync")
        if commit.get("status") == "held":
            reason = commit.get("heldReason") or "no reason given"
            ctx.error("internal", f"the platform held the commit: {reason}", scope="sync")
    return outputs
