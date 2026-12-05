"""Tests for src/pdf_ledger/diff.py — cross-run comparison.

Uses the synthetic 4-run fixture (7/6/6/7 files) for TC-20/21/22.
"""

from __future__ import annotations

import json

import pytest

from conftest import obs_by_url
from pdf_ledger.adapters.mgifford import MgiffordAdapter
from pdf_ledger.diff import (
    ABSENCE_THRESHOLD,
    ContentChange,
    DiffEngine,
    Presence,
    compare_content,
    diff_ingests,
    diff_runs,
)
from pdf_ledger.model import ContentHash, Observation, ResultState


def url_of(synthetic, key):
    return synthetic["document_ids_expected"][key]


# ---------------------------------------------------------------------------
# Unit: compare_content / INV-6
# ---------------------------------------------------------------------------

def test_compare_content_null_previous_is_unknown():
    assert compare_content(None, ContentHash("sha256", "a" * 64)) is ContentChange.UNKNOWN


def test_compare_content_null_current_is_unknown():
    assert compare_content(ContentHash("sha256", "a" * 64), None) is ContentChange.UNKNOWN


def test_compare_content_both_null_is_unknown():
    """INV-6: two missing hashes must never be read as UNCHANGED."""
    assert compare_content(None, None) is ContentChange.UNKNOWN


def test_compare_content_same_is_unchanged():
    h = ContentHash("sha256", "a" * 64)
    assert compare_content(h, h) is ContentChange.UNCHANGED


def test_compare_content_different_is_changed():
    assert (
        compare_content(ContentHash("sha256", "a" * 64), ContentHash("sha256", "b" * 64))
        is ContentChange.CHANGED
    )


# ---------------------------------------------------------------------------
# TC-20 — four-run presence sequence
# ---------------------------------------------------------------------------

def test_tc20_run1_present_is_active_or_new(runs, synthetic):
    eng = DiffEngine()
    report = eng.update(runs[0].observations, run_id="r1")

    target = obs_by_url(runs[0], url_of(synthetic, "sequence"))
    delta = next(d for d in report.entries if d.source_url == target.source_url)

    # No history yet, so its first appearance is NEW (ACTIVE arrives on run 2).
    assert delta.presence in (Presence.NEW, Presence.ACTIVE)


def test_tc20_full_four_run_sequence(runs, synthetic):
    """ACTIVE -> MISSING_ONCE -> DISAPPEARED -> RETURNED, same document_id."""
    url = url_of(synthetic, "sequence")
    eng = DiffEngine()

    # Run 1 — present
    r1 = eng.update(runs[0].observations, run_id="r1")
    d1 = next(d for d in r1.entries if d.source_url == url)
    doc_id = d1.document_id

    # Run 2 — ABSENT for the first time, so MISSING_ONCE (not ACTIVE)
    r2 = eng.update(runs[1].observations, run_id="r2")
    d2 = next(d for d in r2.entries if d.document_id == doc_id)
    assert d2.presence is Presence.MISSING_ONCE      # absent once
    assert d2.absence_count == 1

    # Run 3 — absent twice -> DISAPPEARED
    r3 = eng.update(runs[2].observations, run_id="r3")
    d3 = next(d for d in r3.entries if d.document_id == doc_id)
    assert d3.presence is Presence.DISAPPEARED
    assert d3.absence_count == ABSENCE_THRESHOLD

    # Run 4 — present again -> RETURNED, identity preserved
    r4 = eng.update(runs[3].observations, run_id="r4")
    d4 = next(d for d in r4.entries if d.document_id == doc_id)
    assert d4.presence is Presence.RETURNED
    assert d4.document_id == doc_id


def test_tc20_active_when_present_in_consecutive_runs(runs, synthetic):
    url = url_of(synthetic, "normal")
    eng = DiffEngine()
    eng.update(runs[0].observations, run_id="r1")
    r2 = eng.update(runs[1].observations, run_id="r2")
    delta = next(d for d in r2.entries if d.source_url == url)
    assert delta.presence is Presence.ACTIVE


def test_tc20_two_run_diff_degrades_to_missing_once(runs):
    """Without carried history, a stateless diff must not invent DISAPPEARED."""
    report = diff_runs(runs[0].observations, runs[1].observations,
                       previous_run_id="r1", current_run_id="r2")
    absent = [d for d in report.entries if d.presence is Presence.MISSING_ONCE]
    assert absent, "expected at least one MISSING_ONCE"
    assert not [d for d in report.entries if d.presence is Presence.DISAPPEARED]


def test_tc20_escalation_with_carried_absences(runs, synthetic):
    """A caller that persists absences can escalate correctly."""
    url = url_of(synthetic, "sequence")
    # Pretend sequence.pdf was already missing once before run 2.
    first = diff_runs(runs[0].observations, runs[1].observations,
                      document_ids={d.source_url_first_seen: d.document_id
                                    for d in list(runs[0].documents) + list(runs[1].documents)})
    seq_id = next(d.document_id for d in first.entries if d.source_url == url)

    second = diff_runs(
        runs[1].observations,
        runs[2].observations,
        previous_absences={seq_id: 1},
        seen_before=[seq_id],
        document_ids={d.source_url_first_seen: d.document_id
                      for d in list(runs[1].documents) + list(runs[2].documents)},
    )
    delta = next(d for d in second.entries if d.document_id == seq_id)
    assert delta.presence is Presence.DISAPPEARED


# ---------------------------------------------------------------------------
# TC-22 — same URL, changed content; verdict transitions
# ---------------------------------------------------------------------------

def test_tc22_changed_hash_is_changed(runs, synthetic):
    url = url_of(synthetic, "changing")
    report = diff_runs(runs[0].observations, runs[1].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in list(runs[0].documents) + list(runs[1].documents)})
    delta = next(d for d in report.entries if d.source_url == url)
    assert delta.content is ContentChange.CHANGED
    assert delta.previous_hash != delta.current_hash


def test_tc22_same_hash_is_unchanged(runs, synthetic):
    url = url_of(synthetic, "changing")
    report = diff_runs(runs[1].observations, runs[2].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in list(runs[1].documents) + list(runs[2].documents)})
    delta = next(d for d in report.entries if d.source_url == url)
    assert delta.content is ContentChange.UNCHANGED


def test_tc22_fail_to_fail_with_changed_hash_is_changed_not_unchanged(runs, synthetic):
    """The exact case called out in the brief."""
    url = url_of(synthetic, "changing")
    report = diff_runs(runs[0].observations, runs[1].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in list(runs[0].documents) + list(runs[1].documents)})
    delta = next(d for d in report.entries if d.source_url == url)

    assert delta.previous_state is ResultState.FAIL
    assert delta.current_state is ResultState.FAIL
    assert delta.verdict_transition == "FAIL->FAIL"
    assert delta.content is ContentChange.CHANGED
    assert delta.content is not ContentChange.UNCHANGED
    assert delta.is_regression is True


def test_verdict_transition_recorded_on_unchanged_content(runs, synthetic):
    """Same hash, FAIL -> PASS: content UNCHANGED but transition still recorded."""
    from pdf_ledger.model import StateRule

    base = obs_by_url(runs[1], url_of(synthetic, "changing"))
    improved = Observation(
        observation_id=base.observation_id + "-improved",
        run_id=base.run_id,
        source_url=base.source_url,
        observed_at=base.observed_at,
        document_host=base.document_host,
        reported_file_hash=base.reported_file_hash,   # identical hash
        reported_file_hash_legacy=base.reported_file_hash_legacy,
        verified_content_hash=None,
        result_state=ResultState.PASS,                # verdict improved
        state_rule=StateRule.R5_ACCESSIBLE_TRUE,
        scope_exempt=base.scope_exempt,
        scope_basis=None,
        scope_source=base.scope_source,
        findings=base.findings,
        hard_failures=(),
        unverified_findings=base.unverified_findings,
        errors_raw=base.errors_raw,
        parser_notes=base.parser_notes,
        engine_name=base.engine_name,
        engine_version=None,
        engine_version_source="not_available",
    )

    report = diff_runs(runs[1].observations, [improved],
                       document_ids={base.source_url: "doc_fixed"})
    delta = next(d for d in report.entries if d.document_id == "doc_fixed")

    assert delta.content is ContentChange.UNCHANGED
    assert delta.verdict_transition == "FAIL->PASS"
    assert delta.is_regression is False


def test_unchanged_content_and_same_verdict_is_not_regression(runs, synthetic):
    """FAIL->FAIL with an identical hash is not a regression."""
    url = url_of(synthetic, "normal")
    report = diff_runs(runs[0].observations, runs[1].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in list(runs[0].documents) + list(runs[1].documents)})
    delta = next(d for d in report.entries if d.source_url == url)
    assert delta.verdict_transition == "FAIL->FAIL"
    assert delta.content is ContentChange.UNCHANGED
    assert delta.is_regression is False   # unchanged and same verdict


# ---------------------------------------------------------------------------
# TC-12 — null hash through the diff (INV-6 end to end)
# ---------------------------------------------------------------------------

def test_null_hash_one_side_only_is_unknown(runs, synthetic):
    url = url_of(synthetic, "missing_hash")
    report = diff_runs(runs[0].observations, runs[1].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in list(runs[0].documents) + list(runs[1].documents)})
    delta = next(d for d in report.entries if d.source_url == url)

    assert delta.previous_hash is None
    assert delta.current_hash is None
    assert delta.content is ContentChange.UNKNOWN
    assert delta.content is not ContentChange.UNCHANGED


def test_null_hash_never_unchanged_across_four_runs(runs, synthetic):
    url = url_of(synthetic, "missing_hash")
    eng = DiffEngine()
    ids = {d.source_url_first_seen: d.document_id
           for r in runs for d in r.documents}

    for i, run in enumerate(runs):
        report = eng.update(run.observations, run_id=f"r{i}", document_ids=ids)
        delta = next(d for d in report.entries if d.source_url == url)
        if i > 0:
            assert delta.content is ContentChange.UNKNOWN
            assert delta.content is not ContentChange.UNCHANGED


# ---------------------------------------------------------------------------
# TC-21 — duplicate content hash
# ---------------------------------------------------------------------------

def test_tc21_duplicate_hash_keeps_two_documents_cross_linked(runs, synthetic):
    a = url_of(synthetic, "dup_a")
    b = url_of(synthetic, "dup_b")

    report = diff_runs(runs[0].observations, runs[0].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in runs[0].documents})

    da = next(d for d in report.entries if d.source_url == a)
    db = next(d for d in report.entries if d.source_url == b)

    # Two distinct documents retained.
    assert da.document_id != db.document_id
    # Cross-linked, not merged.
    assert da.content_hash_collision is True
    assert db.content_hash_collision is True
    assert db.document_id in da.collision_with
    assert da.document_id in db.collision_with
    assert len(report.collisions()) == 2


def test_tc21_collision_emits_warning(runs):
    report = diff_runs(runs[0].observations, runs[0].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in runs[0].documents})
    joined = " ".join(report.warnings)
    assert "share one content hash" in joined
    assert "silently merged" in joined


def test_dup_a_is_flagged_as_colliding(runs, synthetic):
    """dup-a shares its hash with dup-b, so it must be flagged."""
    a = url_of(synthetic, "dup_a")
    report = diff_runs(runs[0].observations, runs[0].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in runs[0].documents})
    delta = next(d for d in report.entries if d.source_url == a)
    assert delta.content_hash_collision is True


def test_unique_hash_document_is_not_flagged_as_colliding(runs, synthetic):
    """A document with a unique hash must carry no collision marker."""
    normal = url_of(synthetic, "normal")
    report = diff_runs(runs[0].observations, runs[0].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in runs[0].documents})
    delta = next(d for d in report.entries if d.source_url == normal)
    assert delta.content_hash_collision is False
    assert delta.collision_with == ()


def test_accessible_null_document_is_not_flagged_as_colliding(runs, synthetic):
    """Second independent non-collision case: unique hash, no partners."""
    url = url_of(synthetic, "accessible_null")
    report = diff_runs(runs[0].observations, runs[0].observations,
                       document_ids={d.source_url_first_seen: d.document_id
                                     for d in runs[0].documents})
    delta = next(d for d in report.entries if d.source_url == url)
    assert delta.content_hash_collision is False


# ---------------------------------------------------------------------------
# Report shape / diff_ingests / JSON
# ---------------------------------------------------------------------------

def test_diff_ingests_uses_real_document_ids(runs):
    report = diff_ingests(runs[0], runs[1])
    assert report.previous_run_id == runs[0].meta["run_id"]
    assert report.current_run_id == runs[1].meta["run_id"]
    # Real E-3 ids are 64-hex prefixed doc_
    assert all(d.document_id.startswith("doc_") for d in report.entries)


def test_report_counts_sum_to_universe(runs):
    report = diff_ingests(runs[0], runs[1])
    counts = report.counts()
    presence_total = sum(counts[p.value] for p in Presence)
    assert presence_total == counts["total"]


def test_report_to_dict_is_json_serialisable(runs):
    report = diff_ingests(runs[0], runs[1])
    payload = report.to_dict()
    text = json.dumps(payload)          # must not raise
    assert "documents" in payload
    assert json.loads(text)["previous_run_id"] == runs[0].meta["run_id"]


def test_first_run_emits_no_history_warning(runs):
    report = diff_runs([], runs[0].observations, current_run_id="r1")
    joined = " ".join(report.warnings)
    assert "No previous run supplied" in joined


def test_severity_ordering_error_worse_than_fail():
    from pdf_ledger.diff import _severity_rank

    assert _severity_rank(ResultState.ERROR) > _severity_rank(ResultState.FAIL)
    assert _severity_rank(ResultState.FAIL) > _severity_rank(ResultState.UNVERIFIED)
    assert _severity_rank(ResultState.UNVERIFIED) > _severity_rank(ResultState.PASS)


# ---------------------------------------------------------------------------
# D-1 — DISAPPEARED documents must keep their URL
# ---------------------------------------------------------------------------

def test_d1_disappeared_delta_carries_source_url(runs, synthetic):
    """In the 4-run sequence the run-3 DISAPPEARED delta must have a URL."""
    url = url_of(synthetic, "sequence")
    eng = DiffEngine()

    eng.update(runs[0].observations, run_id="r1")
    eng.update(runs[1].observations, run_id="r2")
    r3 = eng.update(runs[2].observations, run_id="r3")   # absent twice

    delta = next(d for d in r3.entries if d.presence is Presence.DISAPPEARED)
    assert delta.source_url == url
    assert delta.source_url is not None


def test_d1_disappeared_url_survives_multiple_misses(runs, synthetic):
    """The URL must persist even on a third consecutive miss."""
    url = url_of(synthetic, "sequence")
    eng = DiffEngine()
    eng.update(runs[0].observations, run_id="r1")
    eng.update(runs[1].observations, run_id="r2")
    eng.update(runs[2].observations, run_id="r3")
    r4 = eng.update(runs[2].observations, run_id="r4")   # still absent

    delta = next(d for d in r4.entries
                 if d.presence is Presence.DISAPPEARED and d.source_url == url)
    assert delta.source_url == url


def test_d1_last_seen_url_recorded_for_every_document(runs, synthetic):
    eng = DiffEngine()
    eng.update(runs[0].observations, run_id="r1")
    recorded = eng.last_seen_url
    assert len(recorded) == len(runs[0].observations)
    assert url_of(synthetic, "sequence") in recorded.values()


# ---------------------------------------------------------------------------
# D-2 — RETURNED is not by itself a regression
# ---------------------------------------------------------------------------

def test_d2_clean_return_is_not_a_regression(runs, synthetic):
    """sequence.pdf returns byte-identical with the same verdict."""
    url = url_of(synthetic, "sequence")
    eng = DiffEngine()
    eng.update(runs[0].observations, run_id="r1")
    eng.update(runs[1].observations, run_id="r2")
    eng.update(runs[2].observations, run_id="r3")
    r4 = eng.update(runs[3].observations, run_id="r4")

    delta = next(d for d in r4.entries if d.source_url == url)
    assert delta.presence is Presence.RETURNED
    assert delta.content is ContentChange.UNCHANGED
    assert delta.is_regression is False


def test_d2_returned_with_changed_content_is_a_regression(runs, synthetic):
    """A returning document whose content changed IS a regression."""
    from pdf_ledger.model import ContentHash, Observation, ResultState, StateRule

    base = obs_by_url(runs[3], url_of(synthetic, "sequence"))
    altered = Observation(
        observation_id=base.observation_id + "-changed",
        run_id=base.run_id,
        source_url=base.source_url,
        observed_at=base.observed_at,
        document_host=base.document_host,
        reported_file_hash=ContentHash("sha256", "9" * 64),  # new content
        reported_file_hash_legacy=base.reported_file_hash_legacy,
        verified_content_hash=None,
        result_state=base.result_state,
        state_rule=StateRule.R4_ACCESSIBLE_FALSE,
        scope_exempt=base.scope_exempt,
        scope_basis=None,
        scope_source=base.scope_source,
        findings=base.findings,
        hard_failures=base.hard_failures,
        unverified_findings=base.unverified_findings,
        errors_raw=base.errors_raw,
        parser_notes=base.parser_notes,
        engine_name=base.engine_name,
        engine_version=None,
        engine_version_source="not_available",
    )
    ids = {d.source_url_first_seen: d.document_id for d in runs[3].documents}

    eng = DiffEngine()
    eng.update(runs[0].observations, run_id="r1", document_ids=ids)
    eng.update(runs[1].observations, run_id="r2", document_ids=ids)
    eng.update(runs[2].observations, run_id="r3", document_ids=ids)
    r4 = eng.update([altered], run_id="r4", document_ids=ids)

    delta = next(d for d in r4.entries
                 if d.document_id == ids[base.source_url])
    assert delta.presence is Presence.RETURNED
    assert delta.content is ContentChange.CHANGED
    assert delta.is_regression is True


def test_d2_returned_with_worsened_verdict_is_a_regression(runs, synthetic):
    """A returning document whose verdict got worse IS a regression."""
    from pdf_ledger.model import Observation, ResultState, StateRule

    base = obs_by_url(runs[3], url_of(synthetic, "sequence"))
    worse = Observation(
        observation_id=base.observation_id + "-worse",
        run_id=base.run_id,
        source_url=base.source_url,
        observed_at=base.observed_at,
        document_host=base.document_host,
        reported_file_hash=base.reported_file_hash,   # same content
        reported_file_hash_legacy=base.reported_file_hash_legacy,
        verified_content_hash=None,
        result_state=ResultState.ERROR,               # verdict worsened
        state_rule=StateRule.R3_BROKEN_FILE,
        scope_exempt=base.scope_exempt,
        scope_basis=None,
        scope_source=base.scope_source,
        findings=base.findings,
        hard_failures=base.hard_failures,
        unverified_findings=base.unverified_findings,
        errors_raw=base.errors_raw,
        parser_notes=base.parser_notes,
        engine_name=base.engine_name,
        engine_version=None,
        engine_version_source="not_available",
    )
    ids = {d.source_url_first_seen: d.document_id for d in runs[3].documents}

    eng = DiffEngine()
    eng.update(runs[0].observations, run_id="r1", document_ids=ids)
    eng.update(runs[1].observations, run_id="r2", document_ids=ids)
    eng.update(runs[2].observations, run_id="r3", document_ids=ids)
    r4 = eng.update([worse], run_id="r4", document_ids=ids)

    delta = next(d for d in r4.entries
                 if d.document_id == ids[base.source_url])
    assert delta.presence is Presence.RETURNED
    assert delta.content is ContentChange.UNCHANGED
    assert delta.is_regression is True
