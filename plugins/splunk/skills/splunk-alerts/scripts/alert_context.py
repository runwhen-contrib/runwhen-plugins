# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from splunk_base.triage import alert_context


def main(ctx, saved_search="", trigger_time="", before="30m", after="5m", earliest="", latest="", index="",
         max_signatures=15):
    settings = ctx.settings
    return {
        "context": alert_context(ctx, saved_search, trigger_time, before, after, earliest, latest, index,
                                 max_signatures, settings.search_timeout, settings.max_bytes)
    }
