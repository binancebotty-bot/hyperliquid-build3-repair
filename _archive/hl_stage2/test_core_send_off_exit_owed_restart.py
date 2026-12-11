"""A send-off exit remains owed after its poll cursor passes the overlap and the queue restarts."""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import HL_Live_Copy_Service_Core as c


def test_send_off_exit_survives_cursor_advance_and_restart():
    wallet = "0x" + "a" * 40
    fill_ms = 1_000_000
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        owed_path = root / "owed_closes.json"
        cursor_path = root / "core_runtime.json"
        queue = c.OwedCloseQueue(owed_path)
        sender = c.SenderGateway.__new__(c.SenderGateway)
        sender.owed = queue
        sender._sleeve_now = lambda _intent: 0.8
        intent = SimpleNamespace(
            fill=SimpleNamespace(leader_wallet=wallet, coin="BTC", timestamp_ms=fill_ms),
            intent_id="exit-off-1", copy_side="SELL", copy_size=0.8,
            reduce_only_intended=True, reason="EXIT",
        )

        # Sending OFF records at most the engine-owned sleeve.
        sender._hold_close_no_ownership(intent, "sending is OFF")
        cursor = fill_ms + c.LEADER_POLL_OVERLAP_MS + 1
        cursor_path.write_text(json.dumps({"last_leader_poll_cursor_ms": {wallet: cursor}}), encoding="utf-8")

        # Simulate restart: the durable cursor is beyond the exit, while the existing owed queue reloads it.
        restarted = c.OwedCloseQueue(owed_path)
        saved_cursor = json.loads(cursor_path.read_text(encoding="utf-8"))["last_leader_poll_cursor_ms"][wallet]
        entry = restarted.get(wallet, "BTC")
        assert saved_cursor > fill_ms + c.LEADER_POLL_OVERLAP_MS
        assert entry["owed"] == 0.8 and entry["held"] is True
        assert entry["owed"] <= abs(sender._sleeve_now(intent))

        # The existing close consumer re-sends only what remains inside the owned sleeve.
        sender.owed = restarted
        sender._floor_wire_size = lambda size, _decimals: size
        timing = {}
        drain = c.SenderGateway._held_resend(sender, intent, 0.2, None, timing)
        assert drain == 0.6
        assert drain <= abs(sender._sleeve_now(intent)) - 0.2
        c.SenderGateway._settle_owed_drain(sender, intent, timing, drain)
        assert restarted.get(wallet, "BTC")["owed"] == 0.2
