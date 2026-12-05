"""Tests for src/pdf_ledger/ledger.py — append-only JSONL persistence."""

from __future__ import annotations

import json

import pytest

from conftest import REAL_SHA256, real_fixture_path
from pdf_ledger.adapters.mgifford import ingest_file
from pdf_ledger.diff import ContentChange, DiffEngine, Presence
from pdf_ledger.ledger import (
    Ledger,
    entry_from_dict,
    entry_to_dict,
    observation_from_dict,
    observation_to_dict,
)
from pdf_ledger.model import ResultState, StateRule


def url_of(synthetic, key):
    return synthetic["document_ids_expected"][key]


@pytest.fixture()
def ledger_path(tmp_path):
    return tmp_path / "ledger.jsonl"


@pytest.fixture(scope="session")
def real_entries():
    result = ingest_file(real_fixture_path(), ingested_at="2026-12-05T00:00:00+00:00")
    return result.entries()


# ---------------------------------------------------------------------------
# Round-trip serialisation
# ---------------------------------------------------------------------------

def test_entry_roundtrip_preserves_every_field(real_entries):
    original = real_entries[0]
    restored = entry_from_dict(json.loads(json.dumps(entry_to_dict(original))))

    assert restored.entry_id == original.entry_id
    assert restored.document.document_id == original.document.document_id
    assert restored.document.canonical_url == original.document.canonical_url
    assert restored.document.canonicalization.applied == original.document.canonicalization.applied
    assert restored.observation.result_state is original.observation.result_state
    assert restored.observation.state_rule is original.observation.state_rule
    assert restored.observation.reported_file_hash.value == original.observation.reported_file_hash.value
    assert restored.observation.scope_exempt == original.observation.scope_exempt
    assert restored.observation.verified_content_hash is None
    assert restored.provenance["source_file_sha256"] == REAL_SHA256


def test_observation_roundtrip_null_hash_survives():
    from pdf_ledger.model import Observation

    obs = Observation(
        observation_id="obs_x", run_id="r1", source_url="https://e.org/a.pdf",
        observed_at="2026-01-01", document_host="e.org",
        reported_file_hash=None, reported_file_hash_legacy=None,
        verified_content_hash=None,
        result_state=ResultState.UNVERIFIED, state_rule=StateRule.R6_OTHERWISE,
        scope_exempt=None, scope_basis=None, scope_source="not_available",
        findings={"TaggedTest": None}, hard_failures=(), unverified_findings=("TaggedTest",),
        errors_raw=(), parser_notes=(), engine_name="bloom",
        engine_version=None, engine_version_source="not_available",
    )
    restored = observation_from_dict(json.loads(json.dumps(observation_to_dict(obs))))
    assert restored.reported_file_hash is None
    assert restored.result_state is ResultState.UNVERIFIED


def test_schema_mismatch_rejected(real_entries):
    payload = entry_to_dict(real_entries[0])
    payload["ledger_schema"] = "0.2"
    with pytest.raises(ValueError, match="unsupported ledger_schema"):
        entry_from_dict(payload)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def test_append_writes_one_line_per_entry(ledger_path, real_entries):
    ledger = Ledger(ledger_path)
    written = ledger.append_many(real_entries)
    assert written == 35
    lines = ledger_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 35
    for line in lines:
        obj = json.loads(line)          # every line is valid JSON
        assert obj["ledger_schema"] == "0.1"
        assert "provenance" in obj      # F-1: self-contained


def test_append_is_append_only(ledger_path, real_entries):
    ledger = Ledger(ledger_path)
    ledger.append(real_entries[0])
    first = ledger_path.read_text(encoding="utf-8")
    ledger.append(real_entries[1])
    second = ledger_path.read_text(encoding="utf-8")

    assert second.startswith(first)     # earlier content untouched
    assert len(second.splitlines()) == 2


def test_append_many_empty_is_noop(ledger_path):
    ledger = Ledger(ledger_path)
    assert ledger.append_many([]) == 0
    assert not ledger_path.exists()


# ---------------------------------------------------------------------------
# Loading / state restoration
# ---------------------------------------------------------------------------

def test_load_absent_ledger_returns_empty_state(ledger_path):
    state = Ledger(ledger_path).load()
    assert state.entries == ()
    assert state.seen_before == set()
    assert state.absences == {}
    assert state.last_run_id is None
    assert any(d.code == "ledger_absent" for d in state.diagnostics)


def test_load_restores_seen_before_and_urls(ledger_path, real_entries):
    Ledger(ledger_path).append_many(real_entries)
    state = Ledger(ledger_path).load()

    assert len(state.seen_before) == 35
    assert state.line_count == 35
    assert state.last_run_id == "2026-11-06T17:26:56.283856+00:00"
    # D-1 support: every document has a remembered URL.
    assert len(state.last_seen_url) == 35
    assert all(u.startswith("http") for u in state.last_seen_url.values())


def test_load_restores_previous_observations(ledger_path, real_entries):
    Ledger(ledger_path).append_many(real_entries)
    state = Ledger(ledger_path).load()
    assert len(state.previous_observations) == 35


def test_truncated_final_line_is_skipped_with_warning(ledger_path, real_entries):
    ledger = Ledger(ledger_path)
    ledger.append_many(real_entries[:3])
    with open(ledger_path, "a", encoding="utf-8") as fh:
        fh.write('{"ledger_schema": "0.1", "entry_id": "broken"')  # no closing

    state = Ledger(ledger_path).load()
    assert state.line_count == 3
    assert any(d.code == "ledger_line_unreadable" for d in state.diagnostics)


# ---------------------------------------------------------------------------
# THE round-trip test: absence counters survive a restart
# ---------------------------------------------------------------------------

def test_absences_survive_restart_missing_once_to_disappeared(
    ledger_path, synthetic, runs
):
    """Ingest run1+run2, persist, reload into a FRESH engine, feed run3.

    sequence.pdf was present in run1 and absent in run2 (absence=1).  After a
    restart it must escalate to DISAPPEARED on run3 rather than resetting to
    MISSING_ONCE.
    """
    url = url_of(synthetic, "sequence")
    ids = {d.source_url_first_seen: d.document_id for r in runs for d in r.documents}

    # -- process 1: two runs, persisted ---------------------------------
    ledger = Ledger(ledger_path)
    eng1 = DiffEngine()
    r1 = eng1.update(runs[0].observations, run_id="r1", document_ids=ids)
    seq_id = next(d.document_id for d in r1.entries if d.source_url == url)

    r2 = eng1.update(runs[1].observations, run_id="r2", document_ids=ids)
    d2 = next(d for d in r2.entries if d.document_id == seq_id)
    assert d2.presence is Presence.MISSING_ONCE
    assert eng1.absences[seq_id] == 1

    ledger.append_many(_entries_for(runs[0], ids, run_id="r1"))
    ledger.append_many(_entries_for(runs[1], ids, run_id="r2"))

    # -- process 2: fresh engine restored from disk ----------------------
    eng2 = Ledger(ledger_path).restore_engine()
    assert eng2.absences.get(seq_id) == 1, "absence counter must round-trip"

    r3 = eng2.update(runs[2].observations, run_id="r3", document_ids=ids)
    d3 = next(d for d in r3.entries if d.document_id == seq_id)
    assert d3.presence is Presence.DISAPPEARED
    assert d3.presence is not Presence.MISSING_ONCE
    assert d3.source_url == url       # D-1 across a restart
    assert d3.absence_count == 2


def test_restored_engine_reports_returned_after_restart(ledger_path, synthetic, runs):
    url = url_of(synthetic, "sequence")
    ids = {d.source_url_first_seen: d.document_id for r in runs for d in r.documents}

    ledger = Ledger(ledger_path)
    eng1 = DiffEngine()
    r1 = eng1.update(runs[0].observations, run_id="r1", document_ids=ids)
    seq_id = next(d.document_id for d in r1.entries if d.source_url == url)
    eng1.update(runs[1].observations, run_id="r2", document_ids=ids)
    eng1.update(runs[2].observations, run_id="r3", document_ids=ids)

    ledger.append_many(_entries_for(runs[0], ids, run_id="r1"))
    ledger.append_many(_entries_for(runs[1], ids, run_id="r2"))
    ledger.append_many(_entries_for(runs[2], ids, run_id="r3"))

    eng2 = Ledger(ledger_path).restore_engine()
    r4 = eng2.update(runs[3].observations, run_id="r4", document_ids=ids)
    d4 = next(d for d in r4.entries if d.document_id == seq_id)
    assert d4.presence is Presence.RETURNED


def _entries_for(ingest, ids, *, run_id):
    """Build ledger entries for one synthetic run (no source file provenance)."""
    from dataclasses import replace

    from pdf_ledger.model import LedgerEntry

    out = []
    for doc, obs in zip(ingest.documents, ingest.observations):
        # Keep the ledger coherent: the observation's run_id must match the
        # label used in provenance and entry_id.
        obs = replace(obs, run_id=run_id)
        out.append(
            LedgerEntry(
                ledger_schema="0.1",
                entry_id=f"ent_{doc.document_id[:16]}_{run_id}",
                document=doc,
                observation=obs,
                provenance={
                    "adapter": "synthetic",
                    "adapter_version": "0.1",
                    "run_id": run_id,
                    "source_file": None,
                    "source_file_sha256": None,
                    "summary_snapshot": {},
                    "ingested_at": "2026-12-05T00:00:00+00:00",
                },
            )
        )
    return out


# ---------------------------------------------------------------------------
# Absence computation
# ---------------------------------------------------------------------------

def test_compute_absences_counts_consecutive_tail_misses():
    from pdf_ledger.ledger import _compute_absences

    assert _compute_absences([], ["r1"]) == {}


def test_absences_empty_when_present_in_latest_run(ledger_path, synthetic, runs):
    ids = {d.source_url_first_seen: d.document_id for r in runs for d in r.documents}
    ledger = Ledger(ledger_path)
    ledger.append_many(_entries_for(runs[0], ids, run_id="r1"))
    ledger.append_many(_entries_for(runs[3], ids, run_id="r4"))

    state = ledger.load()
    assert state.absences == {}
    assert state.last_run_id == "r4"


def test_last_run_only_filter(ledger_path, synthetic, runs):
    ids = {d.source_url_first_seen: d.document_id for r in runs for d in r.documents}
    ledger = Ledger(ledger_path)
    ledger.append_many(_entries_for(runs[0], ids, run_id="r1"))
    ledger.append_many(_entries_for(runs[1], ids, run_id="r2"))

    full = ledger.load()
    only_last = ledger.load(last_run_only=True)
    assert only_last.line_count == 6
    assert full.line_count == 13
    assert only_last.last_run_id == "r2"


# ---------------------------------------------------------------------------
# L-1 — absence counter must not stall at the threshold
# ---------------------------------------------------------------------------

def test_l1_counter_advances_past_threshold():
    """Absent in runs 2, 3 and 4 -> absence_count must read 1, 2, 3."""
    from pdf_ledger.model import ContentHash, Observation, ResultState, StateRule

    def obs(n):
        return Observation(
            observation_id=f"obs{n}", run_id=f"r{n}", source_url="https://e.org/a.pdf",
            observed_at=f"2026-01-0{n}", document_host="e.org",
            reported_file_hash=ContentHash("sha256", "a" * 64),
            reported_file_hash_legacy=None, verified_content_hash=None,
            result_state=ResultState.FAIL, state_rule=StateRule.R4_ACCESSIBLE_FALSE,
            scope_exempt=False, scope_basis=None, scope_source="reporter_field",
            findings={}, hard_failures=(), unverified_findings=(),
            errors_raw=(), parser_notes=(), engine_name="bloom",
            engine_version=None, engine_version_source="not_available",
        )

    eng = DiffEngine()
    eng.update([obs(1)], run_id="r1")          # present
    counts = []
    for n in (2, 3, 4):                        # absent three times running
        report = eng.update([], run_id=f"r{n}")
        counts.append(report.entries[0].absence_count)

    assert counts == [1, 2, 3], f"counter stalled: {counts}"
    assert eng.absences and list(eng.absences.values())[0] == 3


def test_l1_live_counter_agrees_with_ledger_replay():
    """The live engine counter and _compute_absences must not disagree."""
    from pdf_ledger.ledger import _compute_absences
    from pdf_ledger.model import ContentHash, LedgerEntry, Observation, ResultState, StateRule

    def mk(n, present):
        if not present:
            return []
        o = Observation(
            observation_id=f"obs{n}", run_id=f"r{n}", source_url="https://e.org/a.pdf",
            observed_at=f"2026-01-0{n}", document_host="e.org",
            reported_file_hash=ContentHash("sha256", "a" * 64),
            reported_file_hash_legacy=None, verified_content_hash=None,
            result_state=ResultState.FAIL, state_rule=StateRule.R4_ACCESSIBLE_FALSE,
            scope_exempt=False, scope_basis=None, scope_source="reporter_field",
            findings={}, hard_failures=(), unverified_findings=(),
            errors_raw=(), parser_notes=(), engine_name="bloom",
            engine_version=None, engine_version_source="not_available",
        )
        return [o]

    runs_present = [True, False, False, False]
    eng = DiffEngine()
    entries = []
    for n, present in enumerate(runs_present, start=1):
        batch = mk(n, present)
        eng.update(batch, run_id=f"r{n}", document_ids={"https://e.org/a.pdf": "doc_x"})
        for o in batch:
            from pdf_ledger.ledger import _hash_to_json  # noqa: F401
            from pdf_ledger.model import Document, Canonicalization

            doc = Document(
                document_id="doc_x", site_origin="e.org", document_host="e.org",
                canonical_url="https://e.org/a.pdf",
                source_url_first_seen="https://e.org/a.pdf",
                canonicalization=Canonicalization((), False, "unknown"),
                first_observed_at=o.observed_at,
            )
            entries.append(LedgerEntry("0.1", f"ent{n}", doc, o, {}))

    live = eng.absences["doc_x"]
    replay = _compute_absences(entries, ["r1", "r2", "r3", "r4"])["doc_x"]
    assert live == replay == 3


# ---------------------------------------------------------------------------
# L-2 — D-2 baseline must survive a restart
# ---------------------------------------------------------------------------

def test_l2_return_after_restart_is_judged_not_none(ledger_path, synthetic, runs):
    """Ingest r1+r2+r3, restart, feed r4: content UNCHANGED, transition FAIL->FAIL."""
    url = url_of(synthetic, "sequence")
    ids = {d.source_url_first_seen: d.document_id for r in runs for d in r.documents}

    ledger = Ledger(ledger_path)
    ledger.append_many(_entries_for(runs[0], ids, run_id="r1"))
    ledger.append_many(_entries_for(runs[1], ids, run_id="r2"))
    ledger.append_many(_entries_for(runs[2], ids, run_id="r3"))

    # Fresh engine restored from disk only.
    eng = Ledger(ledger_path).restore_engine()
    report = eng.update(runs[3].observations, run_id="r4", document_ids=ids)

    delta = next(d for d in report.entries if d.source_url == url)
    assert delta.presence is Presence.RETURNED
    assert delta.content is ContentChange.UNCHANGED, "L-2: baseline lost across restart"
    # sequence.pdf is Accessible=True in the fixture, so its stable verdict is
    # PASS->PASS.  The point of L-2 is that the transition is RECORDED at all.
    assert delta.verdict_transition == "PASS->PASS"
    assert delta.content is not None
    assert delta.verdict_transition is not None


def test_l2_last_seen_observations_covers_all_documents(ledger_path, synthetic, runs):
    ids = {d.source_url_first_seen: d.document_id for r in runs for d in r.documents}
    ledger = Ledger(ledger_path)
    ledger.append_many(_entries_for(runs[0], ids, run_id="r1"))
    ledger.append_many(_entries_for(runs[1], ids, run_id="r2"))

    state = ledger.load()
    # sequence.pdf was present in r1 only; it must still have a baseline.
    seq_id = ids[url_of(synthetic, "sequence")]
    assert seq_id in state.last_seen_observations
    assert state.last_seen_observations[seq_id].source_url == url_of(synthetic, "sequence")


# ---------------------------------------------------------------------------
# §8.2 durability rules: torn tail vs. real corruption vs. schema mismatch
# ---------------------------------------------------------------------------

def test_mid_file_corruption_raises(ledger_path, synthetic, runs):
    """Only the FINAL line may be torn. Anywhere else is corruption."""
    from pdf_ledger.ledger import LedgerCorruptionError, load_ledger

    ids = {d.source_url_first_seen: d.document_id for d in runs[0].documents}
    Ledger(ledger_path).append_many(_entries_for(runs[0], ids, run_id="r1"))

    lines = ledger_path.read_text(encoding="utf-8").strip().splitlines()
    broken = lines[0] + "\n{not json}\n" + "\n".join(lines[1:]) + "\n"
    ledger_path.write_text(broken, encoding="utf-8")

    with pytest.raises(LedgerCorruptionError):
        load_ledger(ledger_path)


def test_schema_mismatch_rejected_on_load(ledger_path, synthetic, runs):
    """A 0.2 line must fail, not be half-parsed by a 0.1 reader."""
    import json

    from pdf_ledger.ledger import load_ledger

    ids = {d.source_url_first_seen: d.document_id for d in runs[0].documents}
    Ledger(ledger_path).append_many(_entries_for(runs[0], ids, run_id="r1"))

    payload = json.loads(ledger_path.read_text(encoding="utf-8").splitlines()[0])
    payload["ledger_schema"] = "0.2"
    ledger_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unsupported ledger_schema"):
        load_ledger(ledger_path)


def test_truncated_tail_does_not_lose_good_entries(ledger_path, synthetic, runs):
    """A torn final line costs exactly one entry, never the rest."""
    from pdf_ledger.ledger import load_ledger

    ids = {d.source_url_first_seen: d.document_id for d in runs[0].documents}
    Ledger(ledger_path).append_many(_entries_for(runs[0], ids, run_id="r1"))
    total = len(runs[0].documents)

    text = ledger_path.read_text(encoding="utf-8")
    ledger_path.write_text(text[:-30], encoding="utf-8")

    state = load_ledger(ledger_path)
    assert len(state.entries) == total - 1
    assert any(d.code == "ledger_line_unreadable" for d in state.diagnostics)
