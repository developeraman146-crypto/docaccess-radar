# pdf-ledger — Test Specification v0.1

**Status:** APPROVED and IMPLEMENTED.
**Suite:** `tests/test_real_dataset.py` (TC-01..TC-11, TC-14..TC-19, TC-23, E-4), `tests/test_synthetic.py` (TC-12, TC-13, TC-20, TC-21, TC-22, E-1).
**Fixtures:** `tests/fixtures/r305.json` (real, sha256 `5fb53ac4…f1bc8`) and `tests/fixtures/synthetic_identity_cases.json`.

---

## 0. Correction applied (approved ruling #9)

> **TC-20 is a FOUR-run sequence**, not three:
> Run 1 present → `ACTIVE` · Run 2 absent → `MISSING_ONCE` · Run 3 absent → `DISAPPEARED` · Run 4 present → `RETURNED`.

The earlier draft of this spec described a three-run sequence. Corrected here and enforced by `test_tc20_four_run_sequence`, which asserts `len(runs) == 4`.

---

## 1. Fixture inventory

| Fixture | Records | Exercises | Cannot exercise |
|---|---|---|---|
| **Real** — `r305.json` | 35 | 4 of 6 precedence rules; 2 corrupt-but-analysed; 1 missing report; 2 accessible-with-errors; 1 exempt+pass; query/percent/port/extensionless URLs; 27 hosts vs 1 site_origin | R2, R6; missing hashes; duplicate URLs; duplicate hashes |
| **Synthetic** — 4 runs | 7 / 6 / 6 / 7 | R6; missing hash; duplicate content hash; same-URL-changed-content; 4-run absence sequence; E-1 branch tamper | Real-world messiness |

**Synthetic run map**

| Run | Files | Special |
|---|---|---|
| `2026-01-01` | 7 | includes `sequence.pdf` (H1) and `changing.pdf` (H3) |
| `2026-01-02` | 6 | `sequence.pdf` absent; `changing.pdf` now H2 |
| `2026-01-03` | 6 | `sequence.pdf` absent again; `changing.pdf` still H2 |
| `2026-01-04` | 7 | `sequence.pdf` returns (H1) |

---

## 2. Test cases — real dataset

| ID | Test name | Expectation |
|---|---|---|
| FI-0 | `test_fixture_sha256_unchanged` | Fixture digest == `5fb53ac4…f1bc8` |
| **TC-01** | `test_tc01_full_dataset_ingest` | 35 files, 35 docs, 35 obs, 35 distinct `document_id`; INV-8 |
| **TC-02** | `test_tc02_summary_reconciliation` | `accessible`=2, `exempt`=17, totals reconcile |
| **TC-03** | `test_tc03_state_rule_distribution` | R1=1, R2=**0**, R3=2, R4=30, R5=2, R6=**0** |
| TC-03b | `test_tc03b_state_distribution` | pass=2, fail=30, error=3, unverified=0 |
| **TC-04** | `test_tc04_verified_content_hash_invariant` | 35/35 `verified_content_hash is None` |
| **TC-05** | `test_tc05_engine_version_invariant` | 35/35 `engine_version is None`; source `not_available`; no `engine_version` key in payload |
| **TC-06** | `test_tc06_source_url_byte_identity` | `source_url` list == `files[].url` list |
| **TC-07** | `test_tc07_corrupt_but_analysed_is_error_not_fail[1,17]` | `status=="analysed"` + `BrokenFile is True` → **ERROR/R3**, not FAIL, not PASS |
| TC-07b | `test_tc07b_analysed_but_broken_emits_warning` | 2 × `analysed_but_broken` diagnostics |
| **TC-08** | `test_tc08_missing_report_fires_r1_not_r2` | `report is None` + `status=="error"` → ERROR/**R1**; `scope_exempt is None`; `scope_source=="not_available"` |
| **TC-09** | `test_tc09_accessible_true_with_nonempty_errors_is_pass[7,29]` | PASS despite non-empty `errors_raw` (INV-3) |
| **TC-10** | `test_tc10_exempt_and_pass_coexist` | state PASS **and** `scope_exempt is True`; `scope_basis is None` |
| **TC-11** | `test_tc11_exempt_orthogonality_matrix` | (fail,true)=16, (fail,false)=14, (pass,true)=1, (pass,false)=1, (error,false)=2, (error,null)=1 |
| TC-11b | `test_tc11b_scope_basis_always_null` | E-5 |
| TC-11c | `test_tc11c_scope_exempt_warning_emitted` | E-6 warning present, mentions `2018-09-23` |
| **TC-14** | `test_tc14_meaningful_query_preserved` | `?ua=1` retained in source and canonical |
| TC-14b | `test_tc14b_query_does_not_merge_distinct_documents` | `?ua=1` ≠ `?ua=2` |
| **TC-15** | `test_tc15_opaque_query_preserved` | `?pYhLHZ6Ya_…` retained, classified `unknown` |
| **TC-16** | `test_tc16_percent_encoding_not_decoded` | 6 records retain `%20`; no spaces introduced |
| **TC-17** | `test_tc17_extensionless_urls_ingested` | 2 extensionless URLs ingested; nothing filtered |
| **TC-18** | `test_tc18_port_and_http_scheme_retained` | `:443` retained; `http://` not upgraded |
| **TC-19** | `test_tc19_site_origin_differs_from_document_host` | 1 site_origin vs **27** document_hosts |
| TC-19b | `test_tc19b_all_urls_remain_distinct` | 35 distinct canonical URLs, zero collisions |
| E-4 | `test_e4_*` (6 tests) | Vocabulary complete; `Warn` never hard; `TitleTest Fail` soft; unknown → hard |
| **TC-23** | `test_tc23_coverage_warning_emitted` | 4 of 6 rules exercised; missing-hash and duplicate warnings fire |

---

## 3. Test cases — synthetic dataset

| ID | Test name | Expectation |
|---|---|---|
| **TC-12** | `test_tc12_missing_hash_does_not_alter_result_state` | `reported_file_hash is None`, state still FAIL/R4 |
| TC-12b | `test_tc12_missing_hash_emits_warning` | 1 × `hash_unavailable` |
| TC-12c | `test_tc12_null_hash_never_unchanged` | `compare() == UNKNOWN` in **both** directions; never `UNCHANGED` (INV-6) |
| **TC-13** | `test_tc13_accessible_null_without_broken_is_unverified` | `Accessible: null`, `BrokenFile: null` → **UNVERIFIED/R6**; not PASS, not FAIL |
| TC-13b | `test_tc13_unverified_not_counted_as_pass` | 1 unverified, disjoint from pass set |
| **TC-20** | `test_tc20_four_run_sequence` | **4 runs**; present → absent → absent → present; same `document_id` on return |
| TC-20b | `test_tc20_absence_ladder_states` | `[T,F,F,T]`→RETURNED; `[T,F]`→MISSING_ONCE; `[T,F,F]`→DISAPPEARED; `[T,T]`→ACTIVE |
| **TC-21** | `test_tc21_duplicate_hash_keeps_both_documents` | identical hash, **different** `document_id`s, no silent dedupe |
| TC-21b | `test_tc21_duplicate_hash_detectable` | `coverage_report` reports ≥1 duplicate hash |
| **TC-22** | `test_tc22_same_url_changed_hash` | same URL, different hash → `CHANGED` |
| TC-22b | `test_tc22_stable_identity_across_change` | `document_id` unchanged across content change (E-3) |
| TC-22c | `test_tc22_unchanged_hash_is_unchanged` | identical hash → `UNCHANGED` |
| **E-1** | `test_e1_branch_mismatch_raises` | Tampered `bloom` branch raises `BranchMismatchError` |
| E-1b | `test_e1_real_data_branch_consistent` | Real fixture is consistent; ingest succeeds |

---

## 4. Expected real-data outcomes

```
state distribution : pass=2, fail=30, error=3, unverified=0
rule  distribution : R1=1, R2=0, R3=2, R4=30, R5=2, R6=0
```

`error=3` comprises R1 (1, missing artifact) + R3 (2, corrupt but reported "analysed"). Upstream reports `errored=1`; the difference of 2 is precisely the integrity defect this schema exists to catch.

---

## 5. TC-23 coverage warning (expected output)

```
=== TC-23 COVERAGE WARNING ===
  WARNING: Only 4 of 6 precedence rules are exercised by this dataset;
           R2_report_null, R6_otherwise require synthetic fixtures.
  WARNING: No observation has a missing hash: INV-6 (null hash never UNCHANGED)
           is not exercised by this dataset.
  WARNING: No duplicate URLs or content hashes: identity-collision handling is
           not exercised by this dataset.
```

This warning is **part of the product**, not debug output. It is the mechanism that prevents the ledger from claiming coverage it cannot demonstrate.

---

## 6. Out of scope for v0.1

No CLI. No `diff.py`. No network. No PDF parsing. Absence-ladder transition logic (TC-20b) is specified and tested as a pure function only; persistence of `MISSING_ONCE`/`DISAPPEARED` across runs belongs to `diff.py`.
