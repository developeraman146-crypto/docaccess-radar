# pdf-ledger

An append-only evidence ledger for **web PDF accessibility findings**, plus a
cross-run diff that tells you which documents changed, which got worse, and which
quietly left the crawl.

`pdf-ledger` does not crawl, fetch, or parse PDFs. It ingests the `report.json`
already produced by an accessibility crawler, converts each record into a
schema-checked observation with a deterministic document identity, and stores it
one JSON object per line. Nothing is ever rewritten in place.

The design constraint is that **the ledger must not claim more than the evidence
supports**. Where the evidence is missing, the field is `null` and a warning says
so, rather than a plausible default being invented. Most of what follows exists to
enforce that.

- Schema version: `0.1` (frozen)
- Python: 3.9+ (stdlib only, no dependencies)
- Status: v0.1.0

---

## Contents

| File | What it is |
|---|---|
| `src/pdf_ledger/model.py` | Data contract: enums, severity vocabulary, canonicalisation, `Observation` / `Document` / `LedgerEntry` |
| `src/pdf_ledger/adapters/mgifford.py` | The v0.1 adapter (mgifford `pdf-crawler` `report.json` shape) |
| `src/pdf_ledger/ledger.py` | Append-only JSONL persistence, state replay, torn-tail handling |
| `src/pdf_ledger/diff.py` | Pure cross-run comparison: presence, content, verdict transitions, collisions |
| `src/pdf_ledger/cli.py` | `ingest` and `diff` subcommands, `argparse` only |
| `02-data-contract-v0.1.md` | The approved contract: rulings, invariants, field mapping, durability model |
| `03-test-spec-v0.1.md` | The approved test specification: case-by-case expectations |
| `tests/fixtures/r305.json` | The real Issue #305 evidence base (35 records) |
| `tests/fixtures/synthetic_identity_cases.json` | 4 synthetic runs covering what the real data cannot reach |

---

## The evidence base: Issue #305

v0.1 was built against **one real dataset** — 35 PDF records crawled from
`lib.hoover.mcdaniel.edu`, captured in Issue #305, pinned at sha256
`5fb53ac4…f1bc8` (full digest:
`5fb53ac47028f5f3bbe9bee2448cc77dd12f02d92fdb9ca7df511b61f68f1bc8`). A change
to that fixture is a test failure, not a fixture update
(`tests/test_real_dataset.py::test_fixture_sha256_unchanged`).

Ingesting it produces:

```
state    : pass=2  fail=30  error=3  unverified=0
```

Two passing documents out of thirty-five. The three `error` records are worth
naming, because they are the reason this schema exists:

- **1 × R1** — the check could not run at all (missing artifact).
- **2 × R3** — the file is corrupt (`BrokenFile: true`) yet the upstream record
  says `status: "analysed"`.

Upstream's own summary reports `errored=1`. Treating those two corrupt-but-
"analysed" records as results would have produced 32 fail / 1 error. The ledger
records 30 fail / 3 error instead, and emits an `analysed_but_broken` warning for
each: a corrupt file was never successfully analysed, whatever the status field
says.

Rule reachability on this data — the middle of the tool's honesty:

| Rule | Fires |
|---|---|
| R1 `status == "error"` | 1 |
| R2 `report is None` | 0 — shadowed by R1 |
| R3 `BrokenFile is True` | 2 |
| R4 `Accessible is False` | 30 |
| R5 `Accessible is True` | 2 |
| R6 otherwise | 0 |

**4 of 6 rules are exercised by real data.** That is a coverage gap, and it is
printed on every ingest (see [TC-23](#the-tc-23-coverage-warning)) rather than
being left in the test suite where an operator would never see it.

---

## Install

No dependencies, no build step required — but for the `pdf-ledger` console
script:

```bash
git clone https://github.com/developeraman146-crypto/docaccess-radar.git
cd docaccess-radar
python3 -m pip install -e .
pdf-ledger --version        # pdf-ledger 0.1.0
```

Or skip installation and run it straight from the checkout:

```bash
export PYTHONPATH=src
python3 -m pdf_ledger --version
```

Both forms are the same entry point (`pdf_ledger.cli:main`).

---

## Run

### Ingest a run

```bash
pdf-ledger ingest report.json --ledger library.jsonl
```

```
pdf-ledger ingest
------------------------------------------------------------------
report   : report.json
run_id   : 2026-11-06T17:26:56.283856+00:00
ledger   : library.jsonl
entries  : 35 appended
state    : pass=2  fail=30  error=3  unverified=0

coverage warnings
------------------------------------------------------------------
  ! Only 4 of 6 precedence rules are exercised by this dataset; R2_report_null, R6_otherwise require synthetic fixtures.
  ! No observation has a missing hash: INV-6 (null hash never UNCHANGED) is not exercised by this dataset.
  ! No duplicate URLs or content hashes: identity-collision handling is not exercised by this dataset.

ingest warnings
------------------------------------------------------------------
  ! [scope_exempt_reporter_side] Exempt is a reporter-side flag derived from a hardcoded 2018-09-23 cutoff (Luxembourg). It has no demonstrated legal meaning for the crawled site. Passed through verbatim; never present this as legally verified.
  ! [pages_crawled_absent] summary.pages_crawled == 0: no page denominator is available, so document-per-page coverage cannot be computed for this run.
  ! [analysed_but_broken] record 1 (…) reports status='analysed' but BrokenFile=true; classified ERROR, not analysed.
```

The run id is the report's own `summary.generated_at`, not a timestamp of the
ingest, so re-ingesting the same report is recognisably the same run.

**Idempotent by default.** Ingesting a `run_id` that is already in the ledger
appends nothing, prints `ALREADY INGESTED`, and exits `0`. A duplicated run would
double every count and corrupt the absence counters, so appending twice is only
ever an explicit act:

```bash
pdf-ledger ingest report.json --ledger library.jsonl --force   # append anyway
```

`--now ISO8601` pins `ingested_at` for reproducible output.

### Diff two runs

```bash
pdf-ledger diff --ledger library.jsonl              # two most recent runs
pdf-ledger diff --ledger library.jsonl --run <run>  # that run vs its predecessor
```

```
presence
------------------------------------------------------------------
  ACTIVE         6
  NEW            0
  MISSING_ONCE   0
  DISAPPEARED    1
  RETURNED       0

content
------------------------------------------------------------------
  CHANGED        0
  UNCHANGED      5
  UNKNOWN        1

presence changes
------------------------------------------------------------------
  DISAPPEARED   https://synthetic.example.gov/docs/sequence.pdf

verdict transitions
------------------------------------------------------------------
  FAIL->FAIL       5
  UNVERIFIED->UNVERIFIED 1

regressions
------------------------------------------------------------------
  (none)

content-hash collisions
------------------------------------------------------------------
  https://synthetic.example.gov/docs/dup-a.pdf
      shares content hash with 1 other document(s)

exit status
------------------------------------------------------------------
  exit 2: 1 DISAPPEARED document(s) (>= 2 consecutive misses)
```

### Exit codes

| Code | Meaning |
|---|---|
| `0` | no regressions and no `DISAPPEARED` documents |
| `1` | usage or data error (missing path, unknown `--run`, empty ledger) |
| `2` | one or more regressions **or** one or more `DISAPPEARED` documents |

Note that the example above is **0 regressions, exit 2**. That is deliberate; see
[the exit-code rule](#exit-codes-are-wider-than-regressions).

### Demoing without a crawler

The synthetic fixture is four complete runs, written to be ingestible as-is:

```bash
python3 -c "import json;[open(f'/tmp/run{i}.json','w').write(json.dumps(r['report'])) for i,r in enumerate(json.load(open('tests/fixtures/synthetic_identity_cases.json'))['runs'],1)]"
for i in 1 2 3 4; do pdf-ledger ingest /tmp/run$i.json --ledger /tmp/syn.jsonl; done
pdf-ledger diff --ledger /tmp/syn.jsonl
```

---

## The precedence ladder

`result_state` is resolved by the first matching rule. Six rules, strict identity
checks, no coercion:

```
R1  status == "error"           → (error,      R1_status_error)
R2  report is None              → (error,      R2_report_null)
R3  report.BrokenFile is True   → (error,      R3_broken_file)
R4  report.Accessible is False  → (fail,       R4_accessible_false)
R5  report.Accessible is True   → (pass,       R5_accessible_true)
R6  otherwise                   → (unverified, R6_otherwise)
```

Four states, closed set: `pass`, `fail`, `error`, `unverified`. Every observation
persists the rule that produced it (`state_rule`), so a verdict can be audited
without re-running the ladder.

### Why the strictness matters

`BrokenFile` is `null` in one branch of the upstream payload and `false` in the
other, for the same document (`bloom`: null ×32 / true ×2; `original`: false ×28 /
true ×2). `null` means *not assessed*; `false` means *assessed and fine*.
Coercing `null → false` silently converts "we did not check" into "we checked and
it passed" — the single most damaging thing this ledger could do. The same
reasoning applies to `Accessible: null` with `BrokenFile: null`, which becomes
`unverified` (R6), never `pass` or `fail`.

Two further rules that are easy to get wrong:

- **`errors_raw` does not determine the verdict (INV-3).** Two real records are
  `Accessible: true` with a non-empty `errors` array. They are `pass`.
- **`Exempt` does not determine the verdict (INV-4).** Scope exemption is recorded
  but is never an input to the ladder. On this data, `fail`+`exempt` (16) and
  `pass`+`exempt` (1) both occur.

### Identity and canonicalisation

`document_id = sha256(site_origin + canonical_url)`, prefixed `doc_`. Deterministic,
UUID-free, stable across content changes — same URL, changed bytes, same document.

The canonicalisation ladder is **frozen under schema 0.1**; changing it requires a
schema bump:

| Step | Action | Recorded as |
|---|---|---|
| 1 | strip fragment (`#…`) | `strip_fragment` |
| 2 | lowercase **scheme** only | `lowercase_scheme` |
| 3 | lowercase **host** only | `lowercase_host` |
| 4 | **retain** query string | — |
| 5 | **retain** percent-encoding (never decoded) | — |
| 6 | port stripping **off** | — |

Over-merging two documents is unrecoverable; under-merging is merely untidy. All
35 URLs in the evidence base remain distinct after canonicalisation (0
collisions), and `source_url` is kept byte-identical to the reporter's `url` —
canonicalisation never replaces the original.

---

## The invariants

The contract's guarantees, each pinned by a test:

| ID | Invariant |
|---|---|
| **INV-1** | `verified_content_hash is None` for 100% of v0.1 observations |
| **INV-2** | `engine_version` is never synthesised from `PDFVersion` / `Producer` / `Creator` |
| **INV-3** | `result_state` is never derived from `errors_raw` |
| **INV-4** | `scope_exempt` never influences `result_state` |
| **INV-5** | `source_url` is byte-identical to the reporter's `url` |
| **INV-6** | a null hash never yields `UNCHANGED` — `compare_content(None, None)` is `UNKNOWN` |
| **INV-7** | every observation carries a `state_rule` |
| **INV-8** | `len(observations) == summary.total_files` for a well-formed report |

INV-1 and INV-2 both say the same thing in different places: an absent fact stays
absent. `file_hash` is recorded as *reported* (`reported_file_hash`); it is never
presented as verified, because v0.1 never opens the PDF. Record 11 has a hash for
a file that was never analysed — hash present is not content verified, and the two
fields must be read together.

Additional structural guarantees:

- **Append-only.** Nothing is rewritten, truncated, or compacted in place. Writes
  are `flush()` + `fsync()`ed per batch.
- **Self-contained lines.** Every JSONL line carries its own provenance —
  `source_file`, `source_file_sha256`, `summary_snapshot` (11 counters),
  `ingested_at`. A single line reconciles the run without joining neighbours.
- **Schema enforcement.** A line whose `ledger_schema` is not `0.1` is rejected
  outright. Dropping unknown fields from an audit record is worse than an error.
- **Absence counters are replayed, not stored.** `MISSING_ONCE` → `DISAPPEARED`
  survives a process restart, and is recomputable by hand from the run order.
- **Two distinct documents sharing one content hash stay two documents.** Collision
  is a cross-link in the report, never an ingest-time deletion.
- **Causality.** `diff --run <id>` reconstructs history from runs *strictly
  before* that run. Including later runs makes a document absent from both
  compared runs vanish from the report entirely, and makes a first-seen document
  report `RETURNED` instead of `NEW`.

### Exit codes are wider than regressions

Two deliberately separate notions:

- `is_regression` — content `CHANGED`, or the verdict got worse. Severity order
  `PASS < UNVERIFIED < FAIL < ERROR`. `ERROR` outranks `FAIL` because less is
  known and the file is broken. `RETURNED` is **not** a regression: a document
  that vanished and came back byte-identical with the same verdict is a clean
  return.
- the exit code — `is_regression` **or** any `DISAPPEARED`.

So a run can print `regressions: (none)` and still exit `2` because one document
has now been missing for two consecutive runs. `MISSING_ONCE` alone exits `0`: a
single miss is routinely a crawl hiccup and the absence is not yet confirmed.
Widening `is_regression` to cover disappearance was considered and rejected — it
would make the printed regression count disagree with the definition used
everywhere else, and erase the distinction between *a document got worse* and *a
document left the population*.

---

## The TC-23 coverage warning

Part of the product, not debug output. Every ingest re-derives what the dataset
does **not** exercise and says so:

```
  ! Only 4 of 6 precedence rules are exercised by this dataset; R2_report_null, R6_otherwise require synthetic fixtures.
  ! No observation has a missing hash: INV-6 (null hash never UNCHANGED) is not exercised by this dataset.
  ! No duplicate URLs or content hashes: identity-collision handling is not exercised by this dataset.
```

A green test suite proves the code matches a spec. It does not prove the data
reached the code. This warning is the mechanism that stops the ledger from
claiming coverage it cannot demonstrate, which matters most precisely when the
numbers look good.

---

## Honest limits of v0.1

Read this before trusting an output.

1. **Single-site ledger.** A ledger file describes one site's run history. Run
   order is inferred from the order run ids first appear, and "the previous run"
   is the last contiguous group. Interleaving two sites in one file breaks that
   heuristic: the "last run" may belong to the other site, and absence counters
   will count the other site's runs as absences. Multi-site use requires one
   ledger file per site — there is no site key, no routing, no guard.
2. **TC-23 coverage warning.** The evidence base exercises 4 of 6 precedence
   rules. R2 and R6 are reachable only through synthetic fixtures; missing-hash
   and duplicate-hash handling likewise. This warning is printed on every ingest
   and must not be silenced into looking like noise — it is the standing
   statement that real data has not visited those paths.
3. **E-9: the second adapter is untested.** The contract's second target,
   simplA11y CSV, has **no URL field**. `source_url` is the identity anchor
   (`document_id` depends on it), so an adapter that cannot supply it is a shape
   the v0.1 contract has never been run against. `MgiffordAdapter` is the only
   adapter that exists. Nothing in the code has been exercised against a
   URL-less source.
4. **Engine version is null.** `engine_version` is `None` and
   `engine_version_source` is `"not_available"` for every observation (E-7). The
   upstream report has no field carrying it, and v0.1 refuses to infer one from
   `PDFVersion` / `Producer` / `Creator` (INV-2). Consequence: two runs cannot be
   proven to have been produced by the same engine build. A verdict change or a
   content change may be an engine upgrade. The ledger cannot distinguish that
   from a change in the document.
5. **Crash durability is untested.** The durability model is designed —
   append-only, `flush()` + `fsync()` per batch, and a torn *final* line is
   skipped with a `ledger_line_unreadable` diagnostic while mid-file corruption
   raises `LedgerCorruptionError`. The torn-tail and mid-file paths are tested by
   writing damaged files. **An actual crash during a write has never been
   induced.** The gap between "we write the right bytes in the right order" and
   "the filesystem honours that order under interruption" is not closed here.

Further assumptions recorded by the contract rather than resolved:

- **E-8** — `file_hash` is *assumed* to be sha256 of the file bytes (64 hex chars
  is consistent). No PDF was downloaded, so it is unverified against actual bytes.
- **E-6** — `Exempt` is passed through verbatim with a warning. It derives from a
  hardcoded 2018-09-23 cutoff (Luxembourg's national deadline) applied to a
  Pennsylvania college library; it has no demonstrated legal meaning for this
  site and is never presented as legally verified. `scope_basis` is always `null`
  (E-5): the ledger never implies a legal rationale.
- **`pages_crawled: 0`** — no page denominator exists for the evidence run, so
  document-per-page coverage cannot be computed.

---

## Tests

```bash
python3 -m pip install pytest
python3 -m pytest
```

148 tests. Fixtures are committed; the real-dataset digests are asserted, so the
evidence base cannot drift silently. Four synthetic runs cover what the real data
cannot reach: R6, missing hashes, duplicate content hashes, same-URL-changed-
content, the four-run absence sequence (`ACTIVE` → `MISSING_ONCE` →
`DISAPPEARED` → `RETURNED`), and branch-tamper detection.

---

## Out of scope for v0.1

No crawling, fetching, or PDF parsing. No network access anywhere in the package.
No database — the ledger is a file. No `--fail-on` flag: the gate rule is fixed.
No multi-site routing. No schema migration: a `0.1` reader rejects anything that
is not `0.1`, loudly.
