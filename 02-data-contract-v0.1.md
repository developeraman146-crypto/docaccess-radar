# pdf-ledger — Data Contract v0.1

**Status:** APPROVED. Implemented in `src/pdf_ledger/model.py`, `src/pdf_ledger/adapters/mgifford.py` and `src/pdf_ledger/diff.py`.
**Revision:** v0.1.1 — review fixes **F-1** (entry provenance) and **F-2** (`lowercase_scheme` audit record) applied. No verdict, rule, `document_id` or canonical-output behaviour changed.
**Schema version:** `0.1`
**Evidence base:** Issue #305, `lib.hoover.mcdaniel.edu`, 35 records, sha256 `5fb53ac4…f1bc8`.
**Frozen:** the canonicalisation ladder in §4 is frozen under schema 0.1. Any change requires a schema version bump.

---

## 1. Approved rulings

| ID | Ruling |
|---|---|
| **E-1** | Adapter reads **top-level** fields (the bloom mirror). At ingest it asserts top-level `report` equals `analyses.bloom.report`; on mismatch it raises `BranchMismatchError`. It never silently picks a branch. |
| **E-2** | Canonicalisation: strip fragment → lowercase scheme+host only → **retain** query → **retain** percent-encoding → port stripping **off**. Every applied step recorded in `canonicalization.applied`. All 35 URLs remain distinct. |
| **E-3** | `document_id = sha256(site_origin + canonical_url)`. **Frozen** under schema 0.1. |
| **E-4** | `Warn` is **never** a hard failure. `TitleTest` Fail is **soft**. HARD = TaggedTest, EmptyTextTest, ProtectedTest. SOFT = TitleTest, LanguageTest, BookmarksTest. Every other `*Test` defaults to HARD. |
| **E-5** | `scope_basis` stays `null`. The ledger never implies a legal rationale. |
| **E-6** | `Exempt` passed through verbatim, with a loud warning that the 2018-09-23 cutoff is reporter-side with no demonstrated legal meaning. Never presented as legally verified. |
| **E-7** | `engine_version` stays `null`, `engine_version_source = "not_available"`. Never invented. |
| **E-8** | `file_hash` is **reported only**. `verified_content_hash` stays `null` (INV-1). |

### 1.1 Review fixes (v0.1.1)

| Fix | Defect | Resolution |
|---|---|---|
| **F-1** | `LedgerEntry.provenance` lacked `source_file`, `source_file_sha256`, `summary_snapshot`, `ingested_at`, so a bare JSONL line could not be pinned to its source file | `read()` accepts optional `source_file`, `source_file_sha256`, `ingested_at`; `ingest_file()` computes the file sha256 and injects a timestamp; `entries()` writes all four into provenance. All have documented behaviour when absent (see §7.1) |
| **F-2** | `canonicalize_url()` compared `parts.scheme` against its own lowercase *after* `urlsplit()`, which already lowercases the scheme — so `lowercase_scheme` could never be recorded | Scheme case is now read from the **raw** URL with a regex before `urlsplit()`. Canonical output is byte-identical; only the audit tuple is corrected. Covered by `tests/test_fixes.py::test_f2_*` |

**F-2 behaviour matrix** (regression-tested):

| Input | `applied` |
|---|---|
| `HTTP://Example.ORG/Path/Doc.pdf#frag` | `('strip_fragment', 'lowercase_scheme', 'lowercase_host')` |
| `Https://example.org/a.pdf` | `('lowercase_scheme',)` |
| `https://Example.ORG/a.pdf` | `('lowercase_host',)` |
| `https://example.org/plain.pdf` | `()` |

---

## 2. Invariants

| ID | Invariant | Enforced by |
|---|---|---|
| **INV-1** | `verified_content_hash is None` for 100% of v0.1 observations | `test_tc04` |
| **INV-2** | `engine_version` never synthesised from `PDFVersion`/`Producer`/`Creator` | `test_tc05` |
| **INV-3** | `result_state` never derived from `errors_raw` | `test_tc09` |
| **INV-4** | `scope_exempt` never influences `result_state` | `test_tc11` |
| **INV-5** | `source_url` byte-identical to reporter's `url` | `test_tc06` |
| **INV-6** | A null hash never yields `UNCHANGED` | `test_tc12_null_hash_never_unchanged` |
| **INV-7** | Every observation carries a `state_rule` | `test_tc03` |
| **INV-8** | `len(observations) == summary.total_files` | adapter + `test_tc01` |

---

## 3. Result states

| State | Meaning | Rule |
|---|---|---|
| `pass` | Report says accessible, no hard error | R5 |
| `fail` | Report says not accessible, no hard error | R4 |
| `error` | The check could not be performed, or the file is corrupt | R1/R2/R3 |
| `unverified` | The check ran but produced no usable verdict | R6 |

**Precedence ladder** — first match wins, strict identity checks only:

```
R1  status == "error"                → (error,      R1_status_error)
R2  report is None                   → (error,      R2_report_null)
R3  report.BrokenFile is True        → (error,      R3_broken_file)
R4  report.Accessible is False       → (fail,       R4_accessible_false)
R5  report.Accessible is True        → (pass,       R5_accessible_true)
R6  otherwise                        → (unverified, R6_otherwise)
```

### 3.1 Why strictness is mandatory, not stylistic

`BrokenFile` is **`null` in `bloom` but `false` in `original`** for the same document (verified: `bloom` → null×32/true×2; `original` → false×28/true×2). `null` means *not assessed*; `false` means *assessed and fine*. Coercing `null → False` would silently convert "we did not check" into "we checked and it passed".

### 3.2 Rule reachability on real data

| Rule | Fires on the 35 real records |
|---|---|
| R1 | **1** |
| R2 | **0** — shadowed by R1 (`report is None` only occurs with `status: "error"`) |
| R3 | **2** |
| R4 | **30** |
| R5 | **2** |
| R6 | **0** |

**4 of 6 rules are exercised by real data.** R2 and R6 require synthetic fixtures, and the test suite says so via TC-23.

---

## 4. Canonicalisation (frozen, ruling E-2)

Applied in order; each step that changed something is recorded in `canonicalization.applied`.

| Step | Action | Recorded as |
|---|---|---|
| 1 | Strip fragment (`#…`) | `strip_fragment` |
| 2 | Lowercase **scheme** only | `lowercase_scheme` |
| 3 | Lowercase **host** only | `lowercase_host` |
| 4 | **Retain** query string | — (never stripped) |
| 5 | **Retain** percent-encoding | — (never decoded) |
| 6 | Port stripping **OFF** | — (port retained verbatim) |

**Rationale:** over-merging is unrecoverable; under-merging is merely untidy. All 35 URLs in the fixture remain distinct after canonicalisation (verified: 35 distinct, zero collisions).

**E-2b:** v0.1 performs no query-string classification. `query_classification` is always `"unknown"`. The two query-bearing records (`?ua=1` meaningful, `?pYhLHZ6Ya_…` opaque) are both retained verbatim, which is the correct conservative default.

**E-3b (note on the approved hash):** `document_id` hashes the literal concatenation `site_origin + canonical_url`. Because `site_origin` is a bare hostname and `canonical_url` always begins with `scheme://`, the concatenation is unambiguous in practice. A separator would have been marginally safer; it is recorded here rather than changed, since E-3 is frozen.

---

## 5. Scope exemption — orthogonal by construction (E-5, E-6)

`scope_exempt` is **never** an input to `resolve_result_state`. Observed matrix on real data:

| `result_state` | `scope_exempt` | Count |
|---|---|---|
| fail | true | 16 |
| fail | false | 14 |
| pass | true | 1 |
| pass | false | 1 |
| error | false | 2 |
| error | null | 1 |
| **Total** | | **35** |

`scope_basis` is always `null`. `scope_source` distinguishes `"reporter_field"` (the reporter told us) from `"not_available"` (no information at all) — collapsing those two is how `null` becomes a silent `false`.

### 5.1 The E-6 warning, verbatim

> `Exempt` is a reporter-side flag derived from a hardcoded 2018-09-23 cutoff (Luxembourg). It has no demonstrated legal meaning for the crawled site. Passed through verbatim; never present this as legally verified.

Emitted once per ingest whenever any record carries `Exempt`. Verified data supporting this: 17/34 records are `Exempt: true`, the latest exempt date is **2018-09-11**, the earliest non-exempt date is **2019-05-30** — an exact match for Luxembourg's national deadline, applied to a **Pennsylvania college library**.

---

## 6. Test severity vocabulary (E-4)

Every `*Test` field present in the fixture, with severity and rationale. `Warn` and `NotApplicable` never count as hard failures, regardless of test.

| Test | Severity | Rationale |
|---|---|---|
| `TaggedTest` | **HARD** | No structure tree means assistive technology cannot navigate the document at all. |
| `EmptyTextTest` | **HARD** | Image-only content; nothing for a screen reader to read without OCR. |
| `ProtectedTest` | **HARD** | Security settings block assistive-technology access to the text. |
| `TitleTest` | **SOFT** | Missing title is a WCAG 2.4.2 defect but the document remains readable. |
| `LanguageTest` | **SOFT** | Missing/incorrect language causes mispronunciation, not unreadability. |
| `BookmarksTest` | **SOFT** | Navigation aid for long documents; absence is usability, not a blocker. |
| `TaggedContentTest` | HARD | Real content outside the structure tree will be skipped. |
| `TaggedAnnotationsTest` | HARD | Annotations absent from the structure tree are unreachable. |
| `FiguresAltTextTest` | HARD | Figures without alternate text are silent to assistive technology. |
| `NestedAltTextTest` | HARD | Nested elements with broken alt text lose their semantics. |
| `HeadingsTest` | HARD | Broken heading hierarchy destroys navigation landmarks. |
| `ListsTest` | HARD | List semantics lost; content still reads but structure is gone. |
| `TablesTest` | HARD | Data tables without header associations cannot be navigated. |
| `FormsTest` | HARD | Form controls without labels cannot be operated. |
| `TaggedFormFieldsTest` | HARD | Form fields absent from the structure tree are unreachable. |
| `HidesAnnotationTest` | HARD | Hidden annotations that are not artefacts leak into reading order. |
| *any other* | HARD | Default per E-4. |

`derive_hard_failures()` returns only tests where the value is exactly `"Fail"` **and** severity is HARD.

---

## 7. Field mapping

| pdf-ledger field | mgifford source | Transform | Notes |
|---|---|---|---|
| `run_id` | `summary.generated_at` | verbatim | single value per file |
| `observed_at` | `analyses.bloom.analysed_at` → `crawled_at` | verbatim | 35 distinct |
| `source_url` | `files[].url` | **none** | INV-5 |
| `canonical_url` | `files[].url` | §4 ladder | never replaces `source_url` |
| `document_host` | — | `urlsplit(url).hostname` | **27 distinct** |
| `site_origin` | `files[].site` | verbatim | **1 value**; ≠ document_host |
| `document_id` | — | `sha256(site_origin+canonical_url)` | E-3, frozen |
| `reported_file_hash` | `files[].file_hash` | `{sha256, value}` | 64 hex, 35/35 |
| `reported_file_hash_legacy` | `files[].md5` | `{md5, value}` | 32 hex, 35/35 |
| `verified_content_hash` | — | **always `None`** | INV-1 / E-8 |
| `result_state` | `status`, `report.*` | §3 ladder | |
| `state_rule` | — | emitted by ladder | INV-7 |
| `scope_exempt` | `report.Exempt` | `None` if report null | three-valued |
| `scope_basis` | — | **always `None`** | E-5 |
| `scope_source` | — | `reporter_field` / `not_available` | |
| `findings` | `report.*Test` | verbatim, 16 known fields | `Pass`/`Fail`/`Warn`/`NotApplicable`/`null` |
| `hard_failures` | — | `derive_hard_failures` | never from `errors` |
| `unverified_findings` | — | tests with `None` value | |
| `errors_raw` | `files[].errors` | verbatim tuple | INV-3; 1 element in 35/35 |
| `engine_name` | `files[].engine` | verbatim | `"bloom"` |
| `engine_version` | — | **`None` + `not_available`** | INV-2 / E-7 |

### 7.1 Entry provenance (F-1)

Every `LedgerEntry.provenance` carries:

| Key | Source | When absent |
|---|---|---|
| `adapter` | constant `mgifford/pdf-crawler@report.json` | never |
| `adapter_version` | constant `0.1` | never |
| `run_id` | `summary.generated_at` | `""` + `missing_run_id` diagnostic |
| `source_file` | path passed to `ingest_file()` / `read()` | `null` (payload was passed in memory) |
| `source_file_sha256` | computed over the file bytes at ingest | `null` |
| `summary_snapshot` | 11 counters copied from `summary` | `{}` |
| `ingested_at` | injected; defaults to UTC now | `null` |

`summary_snapshot` keys: `generated_at`, `total_files`, `analysed`, `pending`, `errored`, `accessible`, `issues_found`, `totally_inaccessible`, `broken`, `exempt`, `pages_crawled`.

Verified on the real fixture: `source_file_sha256 == 5fb53ac4…f1bc8` on all 35 entries, and a bare JSON line of `provenance` alone is sufficient to reconcile the run (`test_f1_entry_is_self_contained_jsonl_roundtrip`).

**Deliberately unmapped:** `comparison`, `analyses.original`, `filename`, `link_text`, `notes`, `DocCategory`, `file_size_bytes`, `crawled_at`.

---

## 8. Missing hashes and duplicate identities

**Missing hash.** `reported_file_hash` becomes `None`; `result_state` is computed normally and is unaffected. Ingest emits a `hash_unavailable` warning. Change detection must return `UNKNOWN` — **never `UNCHANGED`** (INV-6). A missing hash means "re-read the document", not "nothing changed".

**Duplicate content hash.** Two distinct URLs sharing one hash produce **two distinct documents**, both retained, never silently merged. Deduplication is a reporting concern (a `content_hash_collision` cross-link), not an ingest-time deletion.

**Duplicate URL.** Not observed in the fixture. Treated as the same document across runs (`document_id` is derived from URL, not content); a changed hash on the same URL is `CHANGED`.

**Hash present ≠ content verified.** Record 11 has a reported hash for a file that was never analysed. `reported_file_hash` and `result_state` must always be read together.

---

## 8.1 Cross-run comparison (`diff.py`)

### Presence — keyed by `document_id`

| State | Definition |
|---|---|
| `NEW` | never seen before, present now |
| `ACTIVE` | present in both compared runs |
| `MISSING_ONCE` | absent this run, **1** consecutive miss |
| `DISAPPEARED` | absent for **>= 2** consecutive runs (`ABSENCE_THRESHOLD`) |
| `RETURNED` | previously missing/disappeared, present now |

A pure two-run diff cannot distinguish one miss from two, so `DiffEngine` carries absence counters. With no history it degrades honestly to `MISSING_ONCE` rather than inventing `DISAPPEARED` — under-reporting an absence is safer than fabricating one.

### Content

`CHANGED` (both hashes present, different) · `UNCHANGED` (both present, equal) · `UNKNOWN` (**either side `None` — INV-6**). `compare_content(None, None)` is `UNKNOWN`, never `UNCHANGED`.

### Verdict transitions

Recorded **orthogonally** to content, formatted `PREV->CURR` (uppercase), e.g. `FAIL->FAIL`, `FAIL->PASS`, `FAIL->ERROR`. `FAIL->FAIL` with a changed hash is `CHANGED` *and* a recorded transition — the TC-22 case.

Severity order for regression detection: `PASS < UNVERIFIED < FAIL < ERROR`. `ERROR` outranks `FAIL` because we know strictly less and the file is broken.

### Collisions

Two distinct URLs sharing one hash remain **two** documents, cross-linked via `content_hash_collision=true` with `collision_with` naming the partners. Ingest never merges; colliding documents emit a warning.

### CLI exit code — a gate, separate from `is_regression`

`diff` is intended to gate CI, and the gate is deliberately **wider** than the
regression predicate.

| Exit | Condition |
|---|---|
| `0` | no regressions **and** no `DISAPPEARED` documents |
| `1` | usage or data error (bad path, unknown `--run`) |
| `2` | **one or more regressions OR one or more `DISAPPEARED` documents** |

`MISSING_ONCE` alone exits **`0`**. A single miss is routinely a crawl hiccup
and the absence is not yet confirmed; `DISAPPEARED` means two or more
consecutive misses, already confirmed by `ABSENCE_THRESHOLD`.

**The two notions are intentionally distinct and must not be conflated.**

* `DocumentDelta.is_regression` — content `CHANGED`, or verdict worsened by
  severity rank. Nothing else. In particular `RETURNED` is *not* a regression
  (ruling D-2): a document that vanished and came back byte-identical with an
  unchanged verdict is a clean return.
* the exit code — `is_regression` **or** presence `DISAPPEARED`.

Consequently **a run can report 0 regressions and still exit 2.** An example
from the test suite: a document absent in two consecutive runs produces
`regressions 0` / `DISAPPEARED 1` / exit 2. Widening `is_regression` to cover
disappearance was considered and rejected: it would make the printed regression
count disagree with the definition used everywhere else, and it would erase the
distinction between *a document got worse* and *a document left the population*.

When the gate fires, `diff` prints an explicit `exit status` block naming the
reason, e.g.

```
exit status
------------------------------------------------------------------
  exit 2: 1 DISAPPEARED document(s) (>= 2 consecutive misses)
```

The threshold in that message is read from `ABSENCE_THRESHOLD`, not hardcoded,
so the prose cannot drift from the constant. No `--fail-on` flag exists in
v0.1; the rule is fixed.

### Reproducing a middle run — causality

`diff --run <id>` reconstructs prior state from runs **strictly before** the
named run (`runs[:idx]`), never from "every run except this one". Including
later runs is a causality violation and fails in two observable ways:

* a document absent in both the run before and the run itself is reset to zero
  absences by the later run and **vanishes from the report entirely** (its
  absence counter is gone and it is in neither the current nor the previous
  run), so `DISAPPEARED` reads 0 and the universe is short by one;
* a document first seen *in* the named run gets a baseline from a run that has
  not happened yet, so it reports `RETURNED` instead of `NEW`.

The default path (no `--run`) compares the two most recent runs and is
unaffected.

---

## 8.2 Ledger persistence (`ledger.py`)

The ledger is the durable audit trail. It is **append-only JSONL**: one JSON
object per line, one line per document per run. Nothing is ever rewritten,
truncated or compacted in place.

### Line format

Each line is a self-contained `LedgerEntry` (F-1, §7.1):

```json
{"ledger_schema":"0.1","entry_id":"...","document":{...},"observation":{...},
 "provenance":{"source_file":"...","source_file_sha256":"...",
               "summary_snapshot":{...},"ingested_at":"...","run_id":"..."}}
```

A bare line is sufficient to pin the observation to its source report: the
`provenance` block alone reconciles the run (`source_file_sha256` matches the
report byte-for-byte, `summary_snapshot` carries all eleven summary counters).
No join against other lines is required. **This is the point of F-1** — an
entry that needs its neighbours to be interpretable is not an audit record.

### Durability

`append` / `append_many` write, then `flush()`, then `fsync()` before returning.
A crash after a run is ingested therefore loses nothing already reported to the
operator. `append_many` takes a whole run in one batch so a partially written
run is not observable in normal operation.

### `load()` reconstruction

`Ledger.load()` replays the file in order and reconstructs everything
`DiffEngine` needs, so a process restart is invisible to the diff:

| Rebuilt | Source |
|---|---|
| `seen_before` | every `document_id` present anywhere in the ledger |
| `absences` | **replayed from run order**, not stored |
| `last_seen_url` | last observation per document (D-1) |
| `last_seen_observations` | last observation of **every** document, across the whole ledger (L-2) |
| `previous_observations` | the entries of the **last run** only |
| `last_run_id` | the final distinct `run_id` encountered |

**Absence counters are replayed, not persisted as mutable state.** An append-only
log should not need a mutable sidecar; deriving the counters from the run order
makes them auditable by hand and guarantees the live engine and the replay
cannot drift. (They *did* drift once — see L-1 — which is why both paths are now
pinned by a test asserting they agree.)

`last_seen_observations` covers **every** document the ledger has ever held, not
just the last run. This is what makes the D-2 baseline survive a restart: a
document absent from the final run still has something to be compared against
when it returns, so the return is judged `UNCHANGED` / `FAIL->FAIL` rather than
`content=None`.

`restore_engine()` applies that state to a fresh `DiffEngine`.

### Truncated tail

A crash mid-write can leave a partial final line. `load()` skips a trailing
unparseable line and records a diagnostic rather than raising: the rest of the
ledger is intact and readable, and refusing to load it would discard good
history to punish a bad tail. A malformed line in the **middle** of the file is
not tolerated — that is corruption, not a torn write.

### Schema enforcement

Every line carries `"ledger_schema":"0.1"`. `entry_from_dict` **rejects any
other value** and fails loudly. There is no silent half-parse of a future v0.2 line
by a v0.1 reader: unknown fields would be dropped, and dropped fields in an
audit record are worse than an error.

### `last_run_only`

`load(last_run_only=True)` returns only the entries belonging to the final run.
This is a **read optimisation for latest-state queries only**. Absence counters
and the D-2 baseline must be derived from the full ledger, so anything that needs
diff semantics uses the default full load.

### One ledger per site

A ledger file is assumed to describe **one site's** run history. Run order is
inferred from the order run ids first appear, and `previous_observations` is
taken as the last contiguous group.

**Interleaving runs from two sites in one file breaks this heuristic**: the
"last run" becomes whichever run id was seen most recently, which may belong to
the other site, and absence counters will count the other site's runs as
absences. Multi-site use requires one ledger file per site.

### Re-ingesting a run

`ingest` of a `run_id` already present in the ledger is a **no-op**, reported as
`ALREADY INGESTED`, exit `0`. `--force` appends anyway.

Rationale: duplicating a run doubles every count and corrupts the absence
counters (a duplicated run can never make a document look absent, but it does
skew the population and the replay). The ledger is an audit record; silently
accepting the same run twice is a data-integrity failure, not a convenience.
Appending twice in a row is never the *silent* outcome.

---

## 9. Unresolved in v0.1

| ID | Item | Status |
|---|---|---|
| E-8 | Whether `file_hash` is sha256 of raw bytes | **Unverified assumption.** 64 hex is consistent. Not verified against file bytes (no PDFs downloaded). |
| E-7 | No source for `engine_version` | `null` permanently unless captured upstream or pinned at ingest. |
| E-9 | Second adapter shape | simplA11y CSV has **no URL field**; the contract must survive an adapter that cannot supply `source_url`. Untested. |
| E-6 | Jurisdiction for `Exempt` | Passed through with a warning. No legal interpretation offered. |
| — | `pages_crawled: 0` | No page denominator; per-page coverage cannot be computed for this run. |
