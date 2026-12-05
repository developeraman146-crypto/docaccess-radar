"""pdf-ledger v0.1 — command line interface.

Two commands, stdlib ``argparse`` only:

    pdf-ledger ingest <report.json> --ledger <file.jsonl> [--now ISO8601]
    pdf-ledger diff --ledger <file.jsonl> [--run <run-id>]

Design notes
------------
* **Idempotent ingest.** Re-ingesting a report whose ``run_id`` is already in the
  ledger is a no-op: it is reported as ``already ingested``, not appended again.
  Rationale: the ledger is an audit record. Duplicating a run inflates every
  count downstream and would make absence counters meaningless.  ``--force``
  appends anyway, and says so.  (Documented in the contract; tested in
  ``tests/test_cli.py``.)
* **No network, no PDF access.** Reads report JSON, writes JSONL.
* **Exit codes.** ``0`` success, ``1`` usage/data error, and for ``diff``:
  ``2`` when the comparison found **regressions OR any DISAPPEARED document**,
  ``0`` otherwise (so it can gate CI).
* **Why DISAPPEARED exits 2 but MISSING_ONCE does not.** ``is_regression`` is
  deliberately *not* widened: it stays "content CHANGED, or verdict worsened"
  (D-2).  The exit code is a separate, explicitly-conservative gate:
  ``DISAPPEARED`` means two or more consecutive misses — already confirmed by
  ``ABSENCE_THRESHOLD`` — which in a monitoring tool is the outcome most worth
  failing on.  ``MISSING_ONCE`` is one miss, which is routinely a crawl hiccup,
  so it stays exit 0.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .adapters.mgifford import ingest_file
from .diff import ABSENCE_THRESHOLD, ContentChange, DiffEngine, Presence
from .ledger import Ledger, LedgerState
from .model import Observation, ResultState, coverage_report

PROG = "pdf-ledger"


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _rule(title: str, width: int = 66) -> str:
    return f"{title}\n" + "-" * width


def _fmt_counts(counts: dict[str, int], order: Sequence[str]) -> str:
    parts = [f"{key}={counts[key]}" for key in order if key in counts]
    return "  ".join(parts)


STATE_ORDER = (ResultState.PASS, ResultState.FAIL, ResultState.ERROR, ResultState.UNVERIFIED)
PRESENCE_ORDER = (
    Presence.ACTIVE, Presence.NEW, Presence.MISSING_ONCE,
    Presence.DISAPPEARED, Presence.RETURNED,
)
CONTENT_ORDER = (ContentChange.CHANGED, ContentChange.UNCHANGED, ContentChange.UNKNOWN)


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------

def cmd_ingest(args: argparse.Namespace) -> int:
    report_path = Path(args.report)
    if not report_path.is_file():
        print(f"error: no such report: {report_path}", file=sys.stderr)
        return 1

    ledger = Ledger(args.ledger)
    existing = ledger.load()
    existing_runs = {e.observation.run_id for e in existing.entries}

    now = args.now or datetime.now(timezone.utc).isoformat()

    try:
        result = ingest_file(report_path, ingested_at=now)
    except Exception as exc:  # adapter failures are user-facing
        print(f"error: {exc}", file=sys.stderr)
        return 1

    run_id = result.meta.get("run_id") or ""

    print(_rule("pdf-ledger ingest"))
    print(f"report   : {report_path}")
    print(f"run_id   : {run_id}")
    print(f"ledger   : {ledger.path}")

    if run_id in existing_runs and not args.force:
        print("status   : ALREADY INGESTED - no entries appended")
        print()
        print("  This run_id is already present in the ledger. Re-ingesting would")
        print("  duplicate every document and corrupt absence counters. Use --force")
        print("  to append anyway.")
        return 0

    entries = result.entries()
    written = ledger.append_many(entries)

    counts = {state.value: 0 for state in ResultState}
    for obs in result.observations:
        counts[obs.result_state.value] += 1

    print(f"entries  : {written} appended")
    print(f"state    : {_fmt_counts(counts, [s.value for s in STATE_ORDER])}")

    # Coverage honesty (TC-23) travels with every ingest.
    cover = coverage_report(result.observations)
    if cover.warnings:
        print()
        print(_rule("coverage warnings", 66))
        for warning in cover.warnings:
            print(f"  ! {warning}")

    diag = [d for d in result.diagnostics if d.level in ("warning", "error")]
    if diag:
        print()
        print(_rule("ingest warnings", 66))
        seen: set[str] = set()
        for d in diag:
            if d.code in seen:
                continue
            seen.add(d.code)
            print(f"  ! [{d.code}] {d.message}")

    return 0


# ---------------------------------------------------------------------------
# diff
# ---------------------------------------------------------------------------

def _run_order(state: LedgerState) -> list[str]:
    order: list[str] = []
    for entry in state.entries:
        rid = entry.observation.run_id
        if rid not in order:
            order.append(rid)
    return order


def _observations_for(state: LedgerState, run_id: str):
    return [e.observation for e in state.entries if e.observation.run_id == run_id]


def _document_ids(state: LedgerState) -> dict[str, str]:
    return {e.observation.source_url: e.document.document_id for e in state.entries}


def cmd_diff(args: argparse.Namespace) -> int:
    ledger = Ledger(args.ledger)
    if not ledger.path.is_file():
        print(f"error: no such ledger: {ledger.path}", file=sys.stderr)
        return 1

    state = ledger.load()
    runs = _run_order(state)

    if not runs:
        print("error: ledger contains no runs", file=sys.stderr)
        return 1

    if args.run:
        if args.run not in runs:
            print(f"error: run {args.run!r} not found in ledger", file=sys.stderr)
            print(f"       available: {', '.join(runs)}", file=sys.stderr)
            return 1
        current_run = args.run
        idx = runs.index(current_run)
    else:
        current_run = runs[-1]
        idx = len(runs) - 1

    if idx == 0:
        previous_run = None
    else:
        previous_run = runs[idx - 1]

    # Reconstruct engine state as it stood BEFORE the current run.  Restoring
    # state that already includes the current run makes every document look
    # previously seen (everything becomes RETURNED/UNCHANGED), which is exactly
    # the false signal this tool exists to avoid.
    # C-1: prior state is built from runs STRICTLY BEFORE the current run.
    # Using "everything except the current run" pulled in runs from the future,
    # which (a) let a later run reset an absence counter so a document absent in
    # both preceding runs vanished from the report entirely, and (b) gave a
    # document first seen in the current run a baseline from a later run, so it
    # reported RETURNED instead of NEW.
    prior_run_ids = set(runs[:idx])
    prior_entries = [e for e in state.entries if e.observation.run_id in prior_run_ids]
    prior_runs = runs[:idx]

    prior_ids: set[str] = {e.document.document_id for e in prior_entries}
    prior_last_seen: dict[str, Observation] = {}
    prior_urls: dict[str, str] = {}
    for entry in prior_entries:
        doc_id = entry.document.document_id
        prior_last_seen[doc_id] = entry.observation
        prior_urls[doc_id] = entry.observation.source_url

    from .ledger import _compute_absences
    prior_absences = _compute_absences(prior_entries, prior_runs)

    engine = DiffEngine()
    engine.restore(
        seen_before=prior_ids,
        absences=prior_absences,
        last_seen_url=prior_urls,
        last_seen_observations=prior_last_seen,
        previous_observations=(
            _observations_for(state, previous_run) if previous_run else None
        ),
        last_run_id=previous_run,
        document_ids=_document_ids(state),
    )
    report = engine.update(
        _observations_for(state, current_run),
        run_id=current_run,
        document_ids=_document_ids(state),
    )

    counts = report.counts()

    print(_rule("pdf-ledger diff"))
    print(f"ledger   : {ledger.path}")
    print(f"previous : {previous_run or '(none)'}")
    print(f"current  : {current_run}")
    print()

    print(_rule("presence"))
    for presence in PRESENCE_ORDER:
        print(f"  {presence.value:<14} {counts[presence.value]}")
    print()

    print(_rule("content"))
    for content in CONTENT_ORDER:
        print(f"  {content.value:<14} {counts[content.value]}")
    print()

    # Counts alone are not actionable: a document that vanished must be
    # nameable.  D-1 exists so the URL survives even when the document is absent
    # from both compared runs; this section is where that pays off.
    changed_presence = [
        d for d in report.entries
        if d.presence in (Presence.MISSING_ONCE, Presence.DISAPPEARED, Presence.RETURNED)
    ]
    print(_rule("presence changes"))
    if changed_presence:
        for delta in changed_presence:
            print(f"  {delta.presence.value:<13} {delta.source_url or delta.document_id}")
    else:
        print("  (none)")
    print()

    transitions = report.verdict_transitions()
    print(_rule("verdict transitions"))
    if transitions:
        tally: dict[str, int] = {}
        for delta in transitions:
            tally[delta.verdict_transition] = tally.get(delta.verdict_transition, 0) + 1
        for transition, n in sorted(tally.items()):
            print(f"  {transition:<16} {n}")
    else:
        print("  (none)")
    print()

    print(_rule("regressions"))
    regressions = report.regressions()
    if regressions:
        for delta in regressions[:10]:
            print(f"  {delta.presence.value:<12} {delta.content.value if delta.content else '-':<10} "
                  f"{delta.verdict_transition or '-':<14} {delta.source_url or delta.document_id}")
        if len(regressions) > 10:
            print(f"  ... and {len(regressions) - 10} more")
    else:
        print("  (none)")
    print()

    collisions = report.collisions()
    print(_rule("content-hash collisions"))
    if collisions:
        for delta in collisions:
            print(f"  {delta.source_url}")
            print(f"      shares content hash with {len(delta.collision_with)} other document(s)")
    else:
        print("  (none)")
    print()

    if report.warnings:
        print(_rule("warnings"))
        for warning in report.warnings:
            print(f"  ! {warning}")
        print()

    # Exit-code rule (v0.1).  Regressions alone are the narrow definition from
    # is_regression; DISAPPEARED is escalated here rather than by redefining
    # that predicate, so the two notions stay separable and auditable.
    disappeared = report.by_presence(Presence.DISAPPEARED)
    failing = bool(regressions) or bool(disappeared)

    if failing:
        print(_rule("exit status"))
        reasons = []
        if regressions:
            reasons.append(f"{len(regressions)} regression(s)")
        if disappeared:
            reasons.append(
                f"{len(disappeared)} DISAPPEARED document(s) "
                f"(>= {ABSENCE_THRESHOLD} consecutive misses)"
            )
        print(f"  exit 2: " + " and ".join(reasons))
        print()

    return 2 if failing else 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Discover, monitor and diff PDF accessibility findings.",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} 0.1.0")

    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest", help="ingest a report.json into a ledger")
    p_ingest.add_argument("report", help="path to report.json")
    p_ingest.add_argument("--ledger", required=True, help="path to ledger JSONL")
    p_ingest.add_argument("--now", default=None,
                          help="ISO8601 timestamp for ingested_at (deterministic runs)")
    p_ingest.add_argument("--force", action="store_true",
                          help="append even if this run_id is already in the ledger")
    p_ingest.set_defaults(func=cmd_ingest)

    p_diff = sub.add_parser("diff", help="diff the two most recent runs in a ledger")
    p_diff.add_argument("--ledger", required=True, help="path to ledger JSONL")
    p_diff.add_argument("--run", default=None,
                        help="compare this run against its predecessor")
    p_diff.set_defaults(func=cmd_diff)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
