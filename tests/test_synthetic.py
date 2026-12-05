"""TC-12, TC-13, TC-20, TC-21, TC-22 against the synthetic fixture.

These paths do not occur in the real Issue #305 dataset (which has 35/35 hashes
present, zero duplicates, and exercises only 4 of 6 precedence rules).
"""

from __future__ import annotations

import pytest

from conftest import obs_by_url
from pdf_ledger.adapters.mgifford import MgiffordAdapter
from pdf_ledger.model import ResultState, StateRule

# Minimal change-detection helper.  diff.py is explicitly out of scope for this
# phase; this reproduces only what the tests need, and encodes INV-6 directly.


class ChangeState:
    NEW = "NEW"
    UNCHANGED = "UNCHANGED"
    CHANGED = "CHANGED"
    UNKNOWN = "UNKNOWN"


def compare(prev, curr) -> str:
    """Compare two observations of the same document.

    INV-6: a null hash on either side must yield UNKNOWN, never UNCHANGED.
    """
    if prev is None:
        return ChangeState.NEW
    if prev.reported_file_hash is None or curr.reported_file_hash is None:
        return ChangeState.UNKNOWN
    if prev.reported_file_hash.value != curr.reported_file_hash.value:
        return ChangeState.CHANGED
    return ChangeState.UNCHANGED


def url_of(synthetic, key):
    return synthetic["document_ids_expected"][key]


# ---------------------------------------------------------------------------
# TC-12 — missing hash
# ---------------------------------------------------------------------------

def test_tc12_missing_hash_does_not_alter_result_state(synthetic, synthetic_ingests):
    ingest = synthetic_ingests[0]
    obs = obs_by_url(ingest, url_of(synthetic, "missing_hash"))

    assert obs.reported_file_hash is None
    assert obs.reported_file_hash_legacy is None
    # Verdict is still derived normally.
    assert obs.result_state is ResultState.FAIL
    assert obs.state_rule is StateRule.R4_ACCESSIBLE_FALSE


def test_tc12_missing_hash_emits_warning(synthetic, synthetic_ingests):
    ingest = synthetic_ingests[0]
    codes = [d.code for d in ingest.diagnostics]
    assert codes.count("hash_unavailable") == 1


def test_tc12_null_hash_never_unchanged(synthetic, synthetic_ingests):
    """INV-6: the most dangerous misclassification."""
    a, b = synthetic_ingests[0], synthetic_ingests[3]
    prev = obs_by_url(a, url_of(synthetic, "missing_hash"))
    curr = obs_by_url(b, url_of(synthetic, "missing_hash"))

    assert compare(prev, curr) == ChangeState.UNKNOWN
    assert compare(prev, curr) != ChangeState.UNCHANGED
    # And in the reverse direction too.
    assert compare(curr, prev) == ChangeState.UNKNOWN


# ---------------------------------------------------------------------------
# TC-13 — Accessible null without BrokenFile -> R6
# ---------------------------------------------------------------------------

def test_tc13_accessible_null_without_broken_is_unverified(synthetic, synthetic_ingests):
    """The only path that reaches R6."""
    ingest = synthetic_ingests[0]
    obs = obs_by_url(ingest, url_of(synthetic, "accessible_null"))

    assert obs.result_state is ResultState.UNVERIFIED
    assert obs.state_rule is StateRule.R6_OTHERWISE
    # Misclassification guards.
    assert obs.result_state is not ResultState.PASS
    assert obs.result_state is not ResultState.FAIL


def test_tc13_unverified_not_counted_as_pass(synthetic, synthetic_ingests):
    ingest = synthetic_ingests[0]
    passes = [o for o in ingest.observations if o.result_state is ResultState.PASS]
    unverified = [
        o for o in ingest.observations if o.result_state is ResultState.UNVERIFIED
    ]
    assert len(unverified) == 1
    assert obs_by_url(ingest, url_of(synthetic, "accessible_null")) not in passes


# ---------------------------------------------------------------------------
# TC-20 — four-run sequence: present, absent, absent, present
# ---------------------------------------------------------------------------

def test_tc20_four_run_sequence(synthetic, synthetic_ingests):
    url = url_of(synthetic, "sequence")
    runs = synthetic_ingests
    assert len(runs) == 4, "TC-20 is a FOUR-run sequence"

    def present(ingest):
        return any(o.source_url == url for o in ingest.observations)

    def doc_id(ingest):
        for doc in ingest.documents:
            if doc.source_url_first_seen == url:
                return doc.document_id
        return None

    # Run 1 — present
    assert present(runs[0]) is True
    id_run1 = doc_id(runs[0])
    assert id_run1 is not None

    # Run 2 — absent once  -> MISSING_ONCE
    assert present(runs[1]) is False

    # Run 3 — absent twice -> DISAPPEARED
    assert present(runs[2]) is False

    # Run 4 — present again -> RETURNED, same identity
    assert present(runs[3]) is True
    id_run4 = doc_id(runs[3])
    assert id_run4 == id_run1, "reappearing document must keep its document_id"


def test_tc20_absence_ladder_states():
    """The absence state machine itself (2-consecutive-miss threshold)."""
    def ladder(presence):
        state = None
        misses = 0
        for is_present in presence:
            if is_present:
                state = "RETURNED" if state in ("MISSING_ONCE", "DISAPPEARED") else "ACTIVE"
                misses = 0
            else:
                misses += 1
                state = "MISSING_ONCE" if misses == 1 else "DISAPPEARED"
        return state

    assert ladder([True, False, False, True]) == "RETURNED"
    assert ladder([True, False]) == "MISSING_ONCE"
    assert ladder([True, False, False]) == "DISAPPEARED"
    assert ladder([True, True]) == "ACTIVE"


# ---------------------------------------------------------------------------
# TC-21 — duplicate content hash
# ---------------------------------------------------------------------------

def test_tc21_duplicate_hash_keeps_both_documents(synthetic, synthetic_ingests):
    ingest = synthetic_ingests[0]
    a = obs_by_url(ingest, url_of(synthetic, "dup_a"))
    b = obs_by_url(ingest, url_of(synthetic, "dup_b"))

    assert a.reported_file_hash.value == b.reported_file_hash.value

    docs = {d.source_url_first_seen: d for d in ingest.documents}
    doc_a, doc_b = docs[url_of(synthetic, "dup_a")], docs[url_of(synthetic, "dup_b")]

    # Two distinct identities, no silent dedupe.
    assert doc_a.document_id != doc_b.document_id
    # Same site_origin + different canonical_url -> different id (E-3).
    assert doc_a.site_origin == doc_b.site_origin
    assert doc_a.canonical_url != doc_b.canonical_url


def test_tc21_duplicate_hash_detectable(synthetic, synthetic_ingests):
    from pdf_ledger.model import coverage_report

    report = coverage_report(synthetic_ingests[0].observations)
    assert report.duplicate_content_hashes >= 1
    # The warning only fires when there are NO duplicates, so it must be absent.
    assert not any("No duplicate URLs" in w for w in report.warnings)


# ---------------------------------------------------------------------------
# TC-22 — same URL, changed content
# ---------------------------------------------------------------------------

def test_tc22_same_url_changed_hash(synthetic, synthetic_ingests):
    url = url_of(synthetic, "changing")
    first = obs_by_url(synthetic_ingests[0], url)
    second = obs_by_url(synthetic_ingests[1], url)

    assert first.source_url == second.source_url
    assert first.reported_file_hash.value != second.reported_file_hash.value
    assert compare(first, second) == ChangeState.CHANGED


def test_tc22_stable_identity_across_change(synthetic, synthetic_ingests):
    url = url_of(synthetic, "changing")

    def doc(ingest):
        return next(d for d in ingest.documents if d.source_url_first_seen == url)

    # E-3: document_id depends on site_origin + canonical_url, not content.
    assert doc(synthetic_ingests[0]).document_id == doc(synthetic_ingests[1]).document_id


def test_tc22_unchanged_hash_is_unchanged(synthetic, synthetic_ingests):
    url = url_of(synthetic, "changing")
    second = obs_by_url(synthetic_ingests[1], url)
    third = obs_by_url(synthetic_ingests[2], url)
    assert compare(second, third) == ChangeState.UNCHANGED


# ---------------------------------------------------------------------------
# E-1 branch guard
# ---------------------------------------------------------------------------

def test_e1_branch_mismatch_raises(synthetic):
    from pdf_ledger.adapters.mgifford import BranchMismatchError

    payload = synthetic["runs"][0]["report"]
    import copy

    tampered = copy.deepcopy(payload)
    tampered["files"][0]["analyses"]["bloom"]["report"]["Accessible"] = True
    if tampered["files"][0]["report"]["Accessible"] is True:
        tampered["files"][0]["analyses"]["bloom"]["report"]["Accessible"] = False

    with pytest.raises(BranchMismatchError):
        MgiffordAdapter().read(tampered)


def test_e1_real_data_branch_consistent(real_ingest):
    """On the real fixture top-level == bloom, so ingest succeeds."""
    assert len(real_ingest.observations) == 35
