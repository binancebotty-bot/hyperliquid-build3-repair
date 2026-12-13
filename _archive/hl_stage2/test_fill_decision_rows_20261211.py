"""ITEM 4 RED tests: every leader fill ends with a named decision row.

Two classes were silent in the live ledger:
  * a poll re-read of a fill already in the process idempotency set was dropped with no row when no
    durable row existed (merged sibling ids, an acceptance persisted without a row);
  * a thin/unlisted-coin skip wrote an order intent and a deduped ALERT, but the per-fill named skip
    row was suppressed by the ALERT having marked the fill rowed.

Both are reproduced here without network or exchange access. Run directly:
    python test_fill_decision_rows_20261211.py
"""

import csv
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="fillrows_"))
os.environ.update(
    {
        "HL_LIVE_AUDIT_DIR": str(TMP),
        "HL_LIVE_CONFIG_FILE": str(TMP / "live_config.json"),
        "HL_LIVE_SOURCE_FILLS": str(TMP / "none.csv"),
        "HL_LIVE_ENV_FILE": str(TMP / "none.env"),
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0",
        "HL_LIVE_MOCK_SEND": "1",
    }
)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core_mod  # noqa: E402

LEADER = "0x" + "a" * 40
AUDIT = TMP / "append_only"


def write_config():
    Path(os.environ["HL_LIVE_CONFIG_FILE"]).write_text(
        json.dumps(
            {
                "global_controls": {"send_mode": "OFF", "min_24h_notional_usd": 10000},
                "wallets": {
                    LEADER: {
                        "enabled": True,
                        "enabled_at_ms": 1,
                        "mode": "LIVE",
                        "copy_mode": "fixed",
                        "fixed_notional": 100,
                        "sender_alias": "alias-a",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    now = int(time.time() * 1000)
    (TMP / "exchange_account_snapshot.json").write_text(
        json.dumps({"snapshot_id": "snap", "created_at_ms": now}), encoding="utf-8"
    )
    (TMP / "copy_poll_state.json").write_text(
        json.dumps(
            {
                "last_copy_poll_ms": now,
                "last_exchange_snapshot_refresh_ms": now,
                "last_exchange_snapshot_id": "snap",
            }
        ),
        encoding="utf-8",
    )


def write_source(path, fid, coin="NOTACOIN", ts=None):
    ts = ts or int(time.time() * 1000) - 1000
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "wallet",
                "timestamp_ms",
                "coin",
                "side",
                "px",
                "sz",
                "hash",
                "startPosition",
            ],
        )
        w.writeheader()
        w.writerow(
            {
                "wallet": LEADER,
                "timestamp_ms": ts,
                "coin": coin,
                "side": "BUY",
                "px": "100",
                "sz": "1",
                "hash": fid,
                "startPosition": "0",
            }
        )
    return ts


def rows_for(fid):
    out = []
    for name in ("order_intents.csv", "reconciliation.csv", "send_attempts.csv"):
        p = AUDIT / name
        if not p.exists():
            continue
        with p.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                blob = " ".join(
                    str(row.get(k) or "")
                    for k in ("leader_fill_id", "notes", "intent_id", "leader_wallet")
                )
                if fid in blob:
                    out.append((name, row))
    return out


class FillDecisionRows(unittest.TestCase):
    def test_already_handled_fill_without_durable_row_gets_named_skip_row(self):
        write_config()
        src = TMP / "src_already.csv"
        write_source(src, "NODECISION")
        core = core_mod.LiveCopyCore(source_csv=src)
        core._idem_accepted.add("NODECISION")
        core.run_cycle(
            use_source_csv=True,
            poll_live=False,
            poll_copy=False,
            reconcile_exchange=False,
        )
        self.assertTrue(
            any(
                r.get("terminal_state") == "SKIP_ALREADY_HANDLED_NO_DECISION_ROW"
                for _n, r in rows_for("NODECISION")
            ),
            "already-handled leader fill without a durable row must end as a NAMED skip row",
        )

    def test_thin_or_unlisted_skip_gets_named_skip_row_and_intent_sizing_columns(self):
        write_config()
        src = TMP / "src_thin.csv"
        fill_ts = write_source(src, "THINSKIP")
        core = core_mod.LiveCopyCore(source_csv=src)
        summary = core.run_cycle(
            use_source_csv=True,
            poll_live=False,
            poll_copy=False,
            reconcile_exchange=False,
        )
        self.assertEqual(
            1, summary.leader_fills_seen, "fixture must process exactly one leader fill"
        )
        skip_rows = [
            r
            for _n, r in rows_for("THINSKIP")
            if r.get("terminal_state") == "SEND_NOT_ATTEMPTED_SYMBOL_UNAVAILABLE"
        ]
        self.assertTrue(
            skip_rows, "thin/unlisted coin skip must leave a NAMED skip row"
        )
        self.assertIn("reason=", str(skip_rows[0].get("notes") or ""))
        intents = [r for n, r in rows_for("THINSKIP") if n == "order_intents.csv"]
        self.assertTrue(
            intents, "the fill must also have its per-fill decision (intent) row"
        )
        row = intents[0]
        self.assertIn(
            "leader_fill_time_ms", row, "intent row must carry the leader fill time"
        )
        self.assertIn("expected_size", row, "intent row must carry the expected size")
        self.assertIn("sizing_inputs", row, "intent row must carry the sizing inputs")
        self.assertEqual(
            str(fill_ts), str(row.get("leader_fill_time_ms") or "").strip()
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
