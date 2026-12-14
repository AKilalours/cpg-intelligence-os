# Onboarding a new source: a fixed-width remittance layout

A forward-deployed walkthrough (docs/decisions.md 142). The situation: a customer's retailer sends remittance
advice as fixed-width text instead of the layout already supported. Goal: load it into the same tables, so cash
application and the deduction work run on it unchanged, without trusting a single row that does not add up.

## 1. Look at the file before writing code

One payment is a block of lines. Positions are fixed; amounts are signed cents.

```
HKeHE                          ACH00600039         20140627USD+000000812856
D0001NP1048009                 +000000222564+000000000000+000000222564
D0002NP1048023                 +000000111024+000000000000+000000111024
...
T000007+000000812856
```

| Record | Columns (0-based, end exclusive) |
|---|---|
| `H` header | partner 1-31, payment reference 31-51, date `YYYYMMDD` 51-59, currency 59-62, amount 62-75 |
| `D` line | line number 1-5, invoice reference 5-25, reason code 25-31, gross 31-44, deduction 44-57, net 57-70 |
| `T` trailer | line count 1-7, total of nets 7-20 |

A blank gross (`-` and spaces) marks a deduction-only line: the retailer took money without paying an invoice.

## 2. Profile what is already loaded, to write the rules from data

The 1,296 lines already on file follow two shapes, with no exceptions:

- a cash line: gross present, net = gross - deduction, net above zero;
- a deduction-only line: no gross, a reason code, net = -deduction.

Every payment's amount equals the sum of its lines' nets. Those three facts became the contract.

## 3. The contract (`remittance_fixed` 1.0.0, `cpgos/ingest/remittance_fixed.py`)

| Fault | What happens |
|---|---|
| a line that does not parse, or whose arithmetic is wrong | set aside in `quarantined_row` with its violations; the rest of the payment loads |
| trailer count or total disagrees, header amount disagrees with trailer, unknown partner, no trailer | the whole file is refused; nothing loads; the run is recorded as `rejected` |
| the same file again | not loaded twice (`already_loaded`, or `previously_rejected`) |
| a payment reference already on file | that payment is skipped |

Every load is an `ingestion_run` row with the contract name, version and code version, like every other source.

## 4. Prove it end to end

`tests/test_remittance_fixed.py`, on a simulated ledger:

1. write every payment in the new layout, empty the payment tables, load the file;
2. the loaded lines equal the originals, field for field;
3. cash application, unchanged, proposes the same invoice, method, decision and confidence for every line;
4. a line with broken arithmetic is quarantined and the other lines load;
5. a trailer one cent off refuses the file, and nothing is loaded.

On the full design ledger, read only:

```
$ .venv/bin/python scripts/remittance_fixed.py write remit_fixed.txt
{"status": "written", "payments": 100}
$ .venv/bin/python scripts/remittance_fixed.py check remit_fixed.txt
{"status": "valid", "payments": 100, "lines": 1296, "quarantined": 0}
```

## 5. How long it took (measured, 2026-12-14)

| Step | Clock |
|---|---|
| first look at the existing tables and constraints | 08:49:58 |
| contract, parser, loader and five tests written and passing | 08:52:12 |
| all 100 design payments written and validated in the new layout | 08:52:37 |

**2 minutes 39 seconds of elapsed time**, working with a coding assistant that wrote the code; the owner's
review of the change is not included in that figure. Two mistakes were caught by the tests on the way: the run's
`scope` column expects JSON, not a file name, and the test compared a field the match record does not have.

## What a customer would still need to give

- a real sample file from the retailer (this layout is modelled on common fixed-width remittance advice, not
  copied from any one retailer's specification);
- the retailer's own reason-code list, so codes map to deduction types;
- how the retailer marks a reversed or corrected payment, which this contract does not yet handle.
