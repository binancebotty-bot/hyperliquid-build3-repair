"""Test double for fill-proven ownership (fixtures only; production never imports this).

Pending-close fixtures set a leader sleeve directly on the ledger and never write fill rows. Since 2026-12-10 the
pending-close cap and clear decisions need fill-proven ownership, and an unreadable/absent fills file is UNKNOWN. These
fixtures test the cap, uplift and merge logic, not fill proof, so they install this double: it treats the leader's
sleeve as fill-proven. The sleeve is owned exactly when the close side opposes it. Test files that check the real fills
path do not install it."""
from __future__ import annotations


def install_sleeve_owned(core) -> None:
    def _fill_proven_owned_strict(self, intent):
        sleeve = fnum_of(self.ledger.sleeve(intent.fill.leader_wallet, core.canonical_coin_key(intent.fill.coin)))
        close_sign = core.ManualLedger.signed_delta(intent.copy_side, 1.0)
        return max(0.0, -sleeve * close_sign)

    core.SenderGateway._fill_proven_owned_strict = _fill_proven_owned_strict


def fnum_of(sleeve) -> float:
    try:
        return float((sleeve or {}).get("signed_size") or 0.0)
    except (TypeError, ValueError):
        return 0.0
