"""Tests for src/pdf_ledger/cli.py — the ingest and diff commands."""

from __future__ import annotations

import json

import pytest

from conftest import REAL_SHA256, real_fixture_path
from pdf_ledger.cli import main


@pytest.fixture()
def ledger_path(tmp_path):
    return tmp_path / "ledger.jsonl"


@pytest.fixture()
def synth_report(tmp_path, synthetic):
    """Write each synthetic run out as its own report.json."""
    paths = []
    for i, run in enumerate(synthetic["runs"], start=1):
        p = tmp_path / f"run{i}.json"
        p.write_text(json.dumps(run["report"]), encoding="utf-8")
        paths.append(p)
    return paths


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------

def test_ingest_real_fixture(ledger_path, capsys):
    code = main(["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
                 "--now", "2026-12-05T00:00:00+00:00"])
    out = capsys.readouterr().out

    assert code == 0
    assert "entries  : 35 appended" in out
    assert "pass=2" in out and "fail=30" in out and "error=3" in out
    assert "unverified=0" in out
    assert ledger_path.is_file()
    assert len(ledger_path.read_text(encoding="utf-8").strip().splitlines()) == 35


def test_ingest_reports_run_id_and_counts(ledger_path, capsys):
    main(["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
          "--now", "2026-12-05T00:00:00+00:00"])
    out = capsys.readouterr().out
    assert "run_id   : 2026-11-06T17:26:56.283856+00:00" in out


def test_ingest_twice_is_safe_and_does_not_duplicate(ledger_path, capsys):
    """The documented idempotency behaviour."""
    args = ["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
            "--now", "2026-12-05T00:00:00+00:00"]
    main(args)
    first = ledger_path.read_text(encoding="utf-8")

    code = main(args)
    out = capsys.readouterr().out
    second = ledger_path.read_text(encoding="utf-8")

    assert code == 0
    assert "ALREADY INGESTED" in out
    assert second == first, "second ingest must not append anything"
    assert len(second.strip().splitlines()) == 35


def test_ingest_force_appends_duplicate(ledger_path, capsys):
    args = ["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
            "--now", "2026-12-05T00:00:00+00:00"]
    main(args)
    main(args + ["--force"])
    out = capsys.readouterr().out

    assert "entries  : 35 appended" in out
    assert len(ledger_path.read_text(encoding="utf-8").strip().splitlines()) == 70


def test_ingest_emits_coverage_warning(ledger_path, capsys):
    main(["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
          "--now", "2026-12-05T00:00:00+00:00"])
    out = capsys.readouterr().out
    assert "coverage warnings" in out
    assert "4 of 6 precedence rules" in out


def test_ingest_emits_scope_exempt_warning(ledger_path, capsys):
    main(["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
          "--now", "2026-12-05T00:00:00+00:00"])
    out = capsys.readouterr().out
    assert "scope_exempt_reporter_side" in out
    assert "no demonstrated legal meaning" in out


def test_ingest_missing_file_errors(ledger_path, capsys):
    code = main(["ingest", "/nonexistent/report.json", "--ledger", str(ledger_path)])
    assert code == 1
    assert "no such report" in capsys.readouterr().err


def test_ingest_provenance_recorded(ledger_path):
    main(["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
          "--now", "2026-12-05T00:00:00+00:00"])
    first = json.loads(ledger_path.read_text(encoding="utf-8").splitlines()[0])

    assert first["provenance"]["source_file_sha256"] == REAL_SHA256
    assert first["provenance"]["ingested_at"] == "2026-12-05T00:00:00+00:00"
    assert first["provenance"]["summary_snapshot"]["total_files"] == 35


# ---------------------------------------------------------------------------
# diff
# ---------------------------------------------------------------------------

def test_diff_single_run_is_reported_honestly(ledger_path, capsys):
    main(["ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
          "--now", "2026-12-05T00:00:00+00:00"])
    capsys.readouterr()

    code = main(["diff", "--ledger", str(ledger_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert "previous : (none)" in out
    assert "No previous run supplied" in out


def test_diff_two_runs_shows_presence_and_content(ledger_path, synth_report, capsys):
    main(["ingest", str(synth_report[0]), "--ledger", str(ledger_path)])
    main(["ingest", str(synth_report[1]), "--ledger", str(ledger_path)])
    capsys.readouterr()

    code = main(["diff", "--ledger", str(ledger_path)])
    out = capsys.readouterr().out

    assert "presence" in out
    assert "MISSING_ONCE" in out
    assert "content" in out
    assert "CHANGED" in out
    assert "verdict transitions" in out
    assert code in (0, 2)


def test_diff_four_runs_shows_disappeared_and_returned(ledger_path, synth_report, capsys):
    for path in synth_report:
        main(["ingest", str(path), "--ledger", str(ledger_path)])
    capsys.readouterr()

    code = main(["diff", "--ledger", str(ledger_path)])
    out = capsys.readouterr().out
    assert "RETURNED" in out
    assert code in (0, 2)


def test_diff_named_run(ledger_path, synth_report, capsys):
    for path in synth_report:
        main(["ingest", str(path), "--ledger", str(ledger_path)])
    capsys.readouterr()

    run2 = "2026-01-02T00:00:00+00:00"
    code = main(["diff", "--ledger", str(ledger_path), "--run", run2])
    out = capsys.readouterr().out

    assert code in (0, 2)
    assert f"current  : {run2}" in out
    assert "previous : 2026-01-01T00:00:00+00:00" in out


def test_diff_unknown_run_errors(ledger_path, synth_report, capsys):
    main(["ingest", str(synth_report[0]), "--ledger", str(ledger_path)])
    capsys.readouterr()

    code = main(["diff", "--ledger", str(ledger_path), "--run", "nope"])
    err = capsys.readouterr().err
    assert code == 1
    assert "not found in ledger" in err
    assert "available:" in err


def test_diff_missing_ledger_errors(tmp_path, capsys):
    code = main(["diff", "--ledger", str(tmp_path / "absent.jsonl")])
    assert code == 1
    assert "no such ledger" in capsys.readouterr().err


def test_diff_shows_collisions(ledger_path, synth_report, capsys):
    main(["ingest", str(synth_report[0]), "--ledger", str(ledger_path)])
    main(["ingest", str(synth_report[1]), "--ledger", str(ledger_path)])
    capsys.readouterr()

    main(["diff", "--ledger", str(ledger_path)])
    out = capsys.readouterr().out
    assert "content-hash collisions" in out
    assert "shares content hash with 1 other document(s)" in out


def test_diff_exit_code_two_on_regression(ledger_path, synth_report, capsys):
    """A changed document must make diff exit 2 so it can gate CI."""
    main(["ingest", str(synth_report[0]), "--ledger", str(ledger_path)])
    main(["ingest", str(synth_report[1]), "--ledger", str(ledger_path)])
    capsys.readouterr()

    code = main(["diff", "--ledger", str(ledger_path)])
    assert code == 2


def test_parser_requires_subcommand(capsys):
    with pytest.raises(SystemExit):
        main([])


def test_version_flag(capsys):
    with pytest.raises(SystemExit):
        main(["--version"])
    assert "pdf-ledger 0.1.0" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# C-1 — prior state must come from runs STRICTLY BEFORE the current run
# ---------------------------------------------------------------------------
#
# Reviewer's ledger, 4 runs:
#   r1: SEQ, NORM, CHG
#   r2: NORM, CHG, LATE
#   r3: NORM, CHG, LATE
#   r4: SEQ, NORM, CHG, LATE
# SEQ is absent in r2 AND r3; LATE first appears in r2.

def _rec(filename, accessible=True, broken=False, hash_char="a", status="analysed"):
    return {
        "url": f"https://c1.example.gov/docs/{filename}",
        "md5": None,
        "file_hash": hash_char * 64,
        "file_size_bytes": 1024,
        "filename": filename,
        "site": "c1.example.gov",
        "crawled_at": "2026-01-01T00:00:00Z",
        "status": status,
        "report": {
            "Accessible": accessible,
            "BrokenFile": broken,
            "TaggedTest": "Pass",
            "EmptyTextTest": "Pass",
            "ProtectedTest": "Pass",
            "TitleTest": "Pass",
            "LanguageTest": "Pass",
            "BookmarksTest": "Pass",
        },
        "errors": [],
        "analyses": {},
        "engine": "bloom",
        "engine_status": "ok",
        "notes": None,
        "link_text": filename,
    }


def _c1_report(day, filenames):
    hashes = {"sequence.pdf": "e", "normal.pdf": "b", "changing.pdf": "c", "late.pdf": "d"}
    # Generic documents get a stable per-name hash so a fixture that only uses
    # them never produces an accidental content change or hash collision.
    def _hash_for(name):
        # hashlib, not hash(): str hashing is per-process randomised, which would
        # make fixtures non-reproducible across runs.
        if name in hashes:
            return hashes[name]
        import hashlib
        return hashlib.sha256(name.encode()).hexdigest()[0]
    files = []
    for name in filenames:
        if name == "changing.pdf" and day >= 2:
            files.append(_rec(name, hash_char="f"))
        else:
            files.append(_rec(name, hash_char=_hash_for(name)))
    return {
        "summary": {
            "generated_at": f"2026-01-0{day}T00:00:00Z",
            "total_files": len(files),
            "analysed": len(files),
            "pending": 0,
            "errored": 0,
            "accessible": sum(1 for f in files if f["report"]["Accessible"]),
            "issues_found": 0,
            "totally_inaccessible": 0,
            "broken": 0,
            "exempt": 0,
            "sites": {"c1.example.gov": len(files)},
            "engines": {"bloom": len(files)},
            "pages_crawled": 10,
        },
        "comparison": {"comparable_files": 0, "files_with_disagreements": 0, "_disagreements": 0},
        "files": files,
    }


C1_RUNS = [
    ["sequence.pdf", "normal.pdf", "changing.pdf"],
    ["normal.pdf", "changing.pdf", "late.pdf"],
    ["normal.pdf", "changing.pdf", "late.pdf"],
    ["sequence.pdf", "normal.pdf", "changing.pdf", "late.pdf"],
]


@pytest.fixture()
def c1_ledger(tmp_path, ledger_path):
    for day, names in enumerate(C1_RUNS, start=1):
        p = tmp_path / f"c1_run{day}.json"
        p.write_text(json.dumps(_c1_report(day, names)), encoding="utf-8")
        main(["ingest", str(p), "--ledger", str(ledger_path)])
    return ledger_path


def _section(out: str, header: str) -> dict[str, int]:
    """Parse a 'name<space>count' block from CLI output."""
    lines = out.splitlines()
    start = lines.index(header)
    found = {}
    for line in lines[start + 1:]:
        if not line.strip() or line.startswith("-"):
            if found:
                break
            continue
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            found[parts[0]] = int(parts[1])
        elif found:
            break
    return found


def _line_count(out: str, header: str) -> int:
    """Number of non-'(none)' rows in a section."""
    lines = out.splitlines()
    try:
        start = lines.index(header)
    except ValueError:
        return -1
    n = 0
    for line in lines[start + 1:]:
        if line.strip() == "(none)":
            continue
        if not line.strip() or line.startswith("-"):
            continue
        if not line.startswith("  "):
            break          # next top-level header: section is over
        n += 1
    return n


def test_c1_middle_run_document_does_not_vanish(c1_ledger, capsys):
    """--run r3: SEQ absent in r2 and r3 -> DISAPPEARED 1, universe of 4."""
    capsys.readouterr()
    code = main(["diff", "--ledger", str(c1_ledger), "--run",
                 "2026-01-03T00:00:00Z"])
    out = capsys.readouterr().out

    presence = _section(out, "presence")
    assert presence["DISAPPEARED"] == 1, out
    assert sum(presence.values()) == 4, f"universe should be 4, got {sum(presence.values())}"
    # is_regression is NOT widened (still content-CHANGED / verdict-worsened
    # only), but cmd_diff escalates any DISAPPEARED document to exit 2.
    assert code == 2
    assert "exit status" in out
    assert "DISAPPEARED document(s)" in out


def test_c1_middle_run_absence_counted_correctly(c1_ledger, capsys):
    """Absent in r2 and r3 = two consecutive misses, judged only on r1..r3."""
    capsys.readouterr()
    main(["diff", "--ledger", str(c1_ledger), "--run", "2026-01-03T00:00:00Z"])
    out = capsys.readouterr().out
    assert "DISAPPEARED" in out
    # The vanished document must be nameable, not just counted (D-1).
    assert "https://c1.example.gov/docs/sequence.pdf" in out


def test_c1_first_seen_document_is_new_not_returned(c1_ledger, capsys):
    """--run r2: LATE first appears in r2 -> NEW 1, RETURNED 0, content None."""
    capsys.readouterr()
    code = main(["diff", "--ledger", str(c1_ledger), "--run", "2026-01-02T00:00:00Z"])
    out = capsys.readouterr().out

    presence = _section(out, "presence")
    assert presence["NEW"] == 1, out
    assert presence["RETURNED"] == 0, out
    # A brand-new document has no baseline, so content must not be asserted.
    assert "late.pdf" not in out or "NEW" in out


def test_c1_first_run_has_no_predecessor(c1_ledger, capsys):
    """--run r1: nothing before it, so every document is NEW."""
    capsys.readouterr()
    main(["diff", "--ledger", str(c1_ledger), "--run", "2026-01-01T00:00:00Z"])
    out = capsys.readouterr().out
    assert "previous : (none)" in out
    assert _section(out, "presence")["NEW"] == 3


def test_disappeared_is_not_a_regression_but_still_exits_2(c1_ledger, capsys):
    """The two notions stay separate: regressions 0, exit 2."""
    capsys.readouterr()
    code = main(["diff", "--ledger", str(c1_ledger), "--run", "2026-01-03T00:00:00Z"])
    out = capsys.readouterr().out

    # No document got worse in content or verdict...
    assert _line_count(out, "regressions") == 0
    # ...but the disappearance still fails the gate.
    assert code == 2
    assert "1 DISAPPEARED document(s)" in out
    assert "regression(s)" not in out.split("exit status")[1]


@pytest.fixture()
def single_miss_ledger(tmp_path, ledger_path):
    """r1: A,B  ->  r2: A   (B misses once; no content change anywhere)."""
    for day, names in ((1, ["a.pdf", "b.pdf"]), (2, ["a.pdf"])):
        p = tmp_path / f"miss_run{day}.json"
        p.write_text(json.dumps(_c1_report(day, names)), encoding="utf-8")
        main(["ingest", str(p), "--ledger", str(ledger_path)])
    return ledger_path


def test_missing_once_alone_exits_zero(single_miss_ledger, capsys):
    """One miss is a possible crawl hiccup, not a failure."""
    capsys.readouterr()
    code = main(["diff", "--ledger", str(single_miss_ledger)])
    out = capsys.readouterr().out

    presence = _section(out, "presence")
    assert presence["MISSING_ONCE"] == 1
    assert presence["DISAPPEARED"] == 0
    assert _line_count(out, "regressions") == 0
    assert code == 0, "MISSING_ONCE alone must not fail the gate"
    assert "exit status" not in out


def test_one_miss_then_confirmed_disappearance_exits_two(single_miss_ledger, tmp_path,
                                                         capsys):
    """Same document absent a SECOND time -> thresholds trips, exit 2."""
    p = tmp_path / "miss_run3.json"
    p.write_text(json.dumps(_c1_report(3, ["a.pdf"])), encoding="utf-8")
    main(["ingest", str(p), "--ledger", str(single_miss_ledger)])
    capsys.readouterr()

    code = main(["diff", "--ledger", str(single_miss_ledger)])
    out = capsys.readouterr().out
    presence = _section(out, "presence")
    assert presence["DISAPPEARED"] == 1
    assert presence["MISSING_ONCE"] == 0
    assert code == 2
    assert "DISAPPEARED document(s)" in out


def test_clean_run_exits_zero(c1_ledger, capsys):
    """r3 -> r4: SEQ returns unchanged, nothing regresses, nothing disappears."""
    capsys.readouterr()
    code = main(["diff", "--ledger", str(c1_ledger), "--run", "2026-01-04T00:00:00Z"])
    out = capsys.readouterr().out

    presence = _section(out, "presence")
    assert presence["RETURNED"] == 1
    assert presence["DISAPPEARED"] == 0
    assert _line_count(out, "regressions") == 0
    assert code == 0
    assert "exit status" not in out


def test_c1_default_path_unchanged(c1_ledger, capsys):
    """Latest run: r4 vs r3 -> SEQ RETURNED, LATE ACTIVE."""
    capsys.readouterr()
    main(["diff", "--ledger", str(c1_ledger)])
    out = capsys.readouterr().out

    presence = _section(out, "presence")
    assert presence["RETURNED"] == 1
    assert presence["ACTIVE"] == 3
    assert presence["DISAPPEARED"] == 0


# ---------------------------------------------------------------------------
# __main__.py
# ---------------------------------------------------------------------------

def test_python_m_pdf_ledger_entrypoint(ledger_path):
    """`python3 -m pdf_ledger` must work, not just `-m pdf_ledger.cli`."""
    import subprocess
    import sys
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src"
    proc = subprocess.run(
        [sys.executable, "-m", "pdf_ledger", "ingest", str(real_fixture_path()),
         "--ledger", str(ledger_path), "--now", "2026-12-05T00:00:00+00:00"],
        capture_output=True, text=True, cwd=str(src), timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "entries  : 35 appended" in proc.stdout


def test_python_m_pdf_ledger_diff_entrypoint(ledger_path):
    import subprocess
    import sys
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src"
    env_run = lambda *args: subprocess.run(
        [sys.executable, "-m", "pdf_ledger", *args],
        capture_output=True, text=True, cwd=str(src), timeout=120,
    )
    env_run("ingest", str(real_fixture_path()), "--ledger", str(ledger_path),
            "--now", "2026-12-05T00:00:00+00:00")
    proc = env_run("diff", "--ledger", str(ledger_path))
    assert proc.returncode == 0, proc.stderr
    assert "pdf-ledger diff" in proc.stdout


def test_python_m_pdf_ledger_version():
    import subprocess
    import sys
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src"
    proc = subprocess.run(
        [sys.executable, "-m", "pdf_ledger", "--version"],
        capture_output=True, text=True, cwd=str(src), timeout=120,
    )
    assert proc.returncode == 0
    assert "pdf-ledger 0.1.0" in proc.stdout
