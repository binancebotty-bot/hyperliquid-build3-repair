# NAMED GAP: D1 — with settings unreadable, closes are refused too (line-5 collision)

**Status:** GAP. Red test + this document. No engine change, deliberately.

## What the rule asks for

D1: a named fault is loud, entries place no orders, nothing is guessed around it.
Line-5 obligation as relayed: a leader CLOSE must still send even while that fault is live.

## What the engine actually does (measured, not read)

`test_d1_zero_orders_on_fault_20261208.py` drives the real `send_if_allowed` gate with a corrupt settings file
(`{broken`) and a recorder in place of the physical `_place_order`. With `HL_LIVE_LIQ_PARITY=0` so the control is
faithful (without it a valid entry is blocked by `LIQ_PARITY_BLOCKED`, unrelated to this rule):

```
RESULT::CONTROL_VALID_ENTRY_SENDS_PASS            <- fidelity: the recorder does capture real sends
RESULT::FAULT_ENTRY_PLACES_ZERO_ORDERS_PASS       <- D1 holds for entries
RESULT::FAULT_CLOSE_STILL_SENDS_FAIL | (False, 'MASTER_REAL_ORDERS_OFF', [])
TOTAL=3 FAILED=1
```

So: entries are correctly blocked, **and so is the close** — refused with `MASTER_REAL_ORDERS_OFF`, with nothing
reaching the exchange.

## Mechanism

`ConfigManager.master_switch_now()` -> `send_mode_now()` reads the settings non-strictly and **fails closed** to
`sending OFF` when the file cannot be parsed. `send_if_allowed` then takes the `MASTER_REAL_ORDERS_OFF` branch and
`_hold_close_no_ownership(intent, "sending is OFF")` for every lifecycle, closes included. The unreadable file is
therefore silently indistinguishable from an operator putting the switch OFF: no loud fault is raised at the gate.

## Why I did not "fix" it at the gate

A one-line bypass ("if settings unreadable and lifecycle is EXIT, proceed") would make the test green and would also
mean **sending orders while the operator may have deliberately put sending OFF and the file got corrupted**. That is a
risk-policy decision, not a defect to be patched at 23:50 before a soak. Both readings are defensible:

(a) Closes always go (Boss line-5): bypass the master switch for EXIT/REDUCE when the file is unreadable, and raise a
    loud fault row so the operator sees it.
(b) Master switch is absolute: keep the block, but make it LOUD — a red fault row saying SETTINGS_UNREADABLE, so the
    silence (the current behaviour) is fixed even though the close is still held.

(b) is the smaller and safer change and still satisfies "no patching around faults / a fault is loud". (a) satisfies
line 5 to the letter. They are mutually exclusive when the file is corrupt, which is why I am asking rather than choosing.

## What is already proven

- The D2 fault itself (`SETTINGS_UNREADABLE` raise) is covered by `test_d2_settings_read_failure_is_fault_red.py`.
- Entries place zero orders on the fault — proven above, with a working control.
- The close path itself is healthy when settings are valid (control case sends).

## Fix shape once the policy is chosen

1. Give `ConfigManager` an explicit `settings_unreadable()` signal (attempt the strict load, catch the named runtime
   error) instead of collapsing to "OFF".
2. In `send_if_allowed`: either bypass the master-switch block for EXIT/REDUCE when unreadable (policy a), or keep the
   block and emit the loud fault row (policy b).
3. Keep this test as the acceptance test; it is already written to exercise both lifecycles with a working control.
