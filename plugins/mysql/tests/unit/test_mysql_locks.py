from mysql_locks.db import Results
from mysql_locks.locks import build

COLS = ["waitingTrx", "blockingTrx", "lockSchema", "lockTable", "lockIndex", "lockType", "waitingMode", "blockingMode",
        "waitingPid", "waitSeconds", "waitingQuery", "waitingUser", "waitingHost", "blockingPid", "blockingTrxState",
        "blockingTrxAgeSeconds", "blockingRowsLocked", "blockingRowsModified", "blockingQuery", "blockingUser",
        "blockingHost", "blockingDb", "blockingCommand", "blockingTime"]


def row(w, b, wpid, bpid, wait, bstate="RUNNING"):
    return [w, b, "app", "orders", "PRIMARY", "RECORD", "X,REC_NOT_GAP", "X", wpid, wait, "UPDATE orders SET s = 'x' WHERE id = 7",
            "app", "10.0.0.5", bpid, bstate, 300, 12, 3, "UPDATE orders SET s = 'y' WHERE id = 7", "batch", "10.0.0.9",
            "app", "Sleep", 290]


def test_chain_depth_and_root_blocker():
    res = Results({"results": {
        "waits": {"columns": COLS, "rows": [row(2, 1, 20, 10, 30), row(3, 2, 30, 20, 10, "LOCK WAIT")]},
        "status": {"columns": ["name", "value"], "rows": [["Innodb_row_lock_current_waits", "2"]]},
        "timeout": {"columns": ["lockWaitTimeout"], "rows": [[50]]}}})
    out = build(res, 200)
    assert out["maxDepth"] == 2
    roots = out["rootBlockers"]["items"]
    assert [r["pid"] for r in roots] == [10] and roots[0]["waiters"] == 1 and roots[0]["waitersIncludingChains"] == 2
    assert roots[0]["command"] == "Sleep" and roots[0]["statement"] == "UPDATE orders SET s = ? WHERE id = ?"
    assert {w["trxId"]: w["depth"] for w in out["waiters"]["items"]} == {"2": 1, "3": 2}
    assert out["status"] == {"currentWaits": 2, "waitsSinceStart": None, "longestWaitMs": None,
                             "deadlocksSinceStart": None, "lockWaitTimeoutSeconds": 50}
