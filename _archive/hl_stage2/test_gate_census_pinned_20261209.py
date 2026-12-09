"""The pinned census keeps each requested controlling gate independently traceable."""
import csv
from pathlib import Path


CSV_PATH = Path(__file__).resolve().parents[2] / "docs" / "gate_census_pinned_20261209.csv"


def rows():
    with CSV_PATH.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def row_for_site(rows, site):
    matches = [row for row in rows if row["site"] == site]
    assert len(matches) == 1, f"expected exactly one row for {site}, got {len(matches)}"
    return matches[0]


def test_each_missing_gate_has_its_own_named_invariant_and_ruling():
    census = rows()
    required = {
        "5346-5347": "ENG-INV-14",
        "5358-5363": "ORD-001;UI-WALLET-005",
        "12552-12554": "ENG-INV-13",
        "12682-12688": "ENG-INV-13",
        "8282-8292": "RISK-004",
        "8293-8298": "ORD-001;RISK-004",
        "5670-5674": "ORD-006;ENG-013;SET-005",
    }
    for site, invariant_id in required.items():
        row = row_for_site(census, site)
        assert row["invariant_id"] == invariant_id
        assert row["condition"].strip()
        assert row["controlling_ruling"].strip()


def test_baseline_booking_is_not_mislabelled_as_a_trade_gate():
    row = row_for_site(rows(), "13155-13158")
    assert row["invariant_id"] == "ENG-008"
    assert row["status"] == "BOOKING"
    assert "no ledger mutation" in row["invariant"].lower()


def test_close_cap_is_sleeve_owned_and_flat_net_conflict_is_separate():
    census = rows()
    cap = row_for_site(census, "7141-7143;7194-7206")
    assert "_sleeve_now" in cap["ownership_primitive"]
    assert "_cap_close_wire_size" in cap["ownership_primitive"]
    assert cap["invariant_id"] == "DEC-07-OWNED-SLEEVE"
    assert "sleeve cap only" in cap["invariant"].lower()

    flat = row_for_site(census, "7163-7179")
    assert flat["status"] == "REMOVE-CANDIDATE"
    assert "Dec 7" in flat["controlling_ruling"]
    assert "aggregate exchange net" in flat["condition"].lower()
    unknown = row_for_site(census, "7156-7162")
    assert "unknown" in unknown["condition"].lower()
    assert "no owed clear" in unknown["invariant"].lower()
