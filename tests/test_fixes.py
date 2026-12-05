"""Regression tests for review fixes F-1 and F-2."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import pytest

from conftest import REAL_SHA256, real_fixture_path
from pdf_ledger.adapters.mgifford import (
    SUMMARY_SNAPSHOT_KEYS,
    MgiffordAdapter,
    file_sha256,
    ingest_file,
    load_report,
)
from pdf_ledger.model import canonicalize_url

# ---------------------------------------------------------------------------
# F-2 — lowercase_scheme must actually be recorded
# ---------------------------------------------------------------------------

def test_f2_uppercase_scheme_records_lowercase_scheme():
    """Regression: urlsplit() lowercases the scheme, so the old check was dead."""
    canonical, canon = canonicalize_url("HTTP://Example.ORG/Path/Doc.pdf#frag")

    assert "lowercase_scheme" in canon.applied
    # Canonical output must be unchanged by the fix.
    assert canonical == "http://example.org/Path/Doc.pdf"


@pytest.mark.parametrize(
    "url, expect_scheme, expect_host",
    [
        ("HTTP://Example.ORG/a.pdf", True, True),
        ("Https://example.org/a.pdf", True, False),
        ("https://Example.ORG/a.pdf", False, True),
        ("https://example.org/a.pdf", False, False),
        ("HTTP://X.ORG:443/a#f", True, True),
    ],
)
def test_f2_scheme_and_host_case_detected_independently(url, expect_scheme, expect_host):
    _, canon = canonicalize_url(url)
    assert ("lowercase_scheme" in canon.applied) is expect_scheme
    assert ("lowercase_host" in canon.applied) is expect_host


def test_f2_scheme_case_does_not_affect_canonical_output():
    """Audit record only — canonical_url must be identical either way."""
    a, _ = canonicalize_url("HTTPS://example.org/x.pdf")
    b, _ = canonicalize_url("https://example.org/x.pdf")
    assert a == b


def test_f2_mixed_case_scheme_still_distinct_from_other_steps():
    _, canon = canonicalize_url("HTTPS://Example.org/a.pdf")
    assert canon.applied == ("lowercase_scheme", "lowercase_host")


def test_f2_no_false_positive_on_clean_url():
    _, canon = canonicalize_url("https://example.org/plain.pdf")
    assert canon.applied == ()


def test_f2_real_fixture_has_no_uppercase_schemes(real_ingest):
    """The real 35 URLs are all lowercase-scheme, so applied should never list it."""
    for doc in real_ingest.documents:
        assert "lowercase_scheme" not in doc.canonicalization.applied


# ---------------------------------------------------------------------------
# F-1 — entry provenance
# ---------------------------------------------------------------------------

REQUIRED_PROVENANCE = (
    "adapter",
    "adapter_version",
    "run_id",
    "source_file",
    "source_file_sha256",
    "summary_snapshot",
    "ingested_at",
)


def test_f1_entries_carry_full_provenance(real_ingest):
    entries = real_ingest.entries()
    assert len(entries) == 35
    for entry in entries:
        for key in REQUIRED_PROVENANCE:
            assert key in entry.provenance, f"missing provenance key {key}"


def test_f1_ingest_file_pins_source_file_and_sha256():
    result = ingest_file(real_fixture_path(), ingested_at="2026-12-05T00:00:00+00:00")
    entry = result.entries()[0]

    assert entry.provenance["source_file"] == str(real_fixture_path())
    assert entry.provenance["source_file_sha256"] == REAL_SHA256
    assert entry.provenance["ingested_at"] == "2026-12-05T00:00:00+00:00"


def test_f1_source_sha256_matches_independent_hash():
    expected = hashlib.sha256(real_fixture_path().read_bytes()).hexdigest()
    assert file_sha256(real_fixture_path()) == expected == REAL_SHA256


def test_f1_summary_snapshot_complete(real_ingest):
    snapshot = real_ingest.entries()[0].provenance["summary_snapshot"]
    assert set(snapshot) == set(SUMMARY_SNAPSHOT_KEYS)
    assert snapshot["total_files"] == 35
    assert snapshot["accessible"] == 2
    assert snapshot["exempt"] == 17
    assert snapshot["pages_crawled"] == 0
    assert snapshot["generated_at"] == "2026-11-06T17:26:56.283856+00:00"


def test_f1_entry_is_self_contained_jsonl_roundtrip():
    """A bare line must be pinnable to its source without reading anything else."""
    result = ingest_file(real_fixture_path(), ingested_at="2026-12-05T00:00:00+00:00")
    entry = result.entries()[11]
    # Serialise the provenance alone and confirm it can be reconciled.
    line = json.dumps(entry.provenance, sort_keys=True)
    restored = json.loads(line)

    assert restored["source_file_sha256"] == REAL_SHA256
    assert restored["summary_snapshot"]["total_files"] == 35
    assert restored["run_id"] == "2026-11-06T17:26:56.283856+00:00"


def test_f1_verdicts_unchanged_by_fix(real_ingest):
    """F-1 must not alter any verdict, rule, or document_id."""
    from pdf_ledger.model import rule_distribution, state_distribution

    assert state_distribution(real_ingest.observations) == {
        "pass": 2,
        "fail": 30,
        "error": 3,
        "unverified": 0,
    }
    assert rule_distribution(real_ingest.observations) == {
        "R1_status_error": 1,
        "R2_report_null": 0,
        "R3_broken_file": 2,
        "R4_accessible_false": 30,
        "R5_accessible_true": 2,
        "R6_otherwise": 0,
    }
    assert len({d.document_id for d in real_ingest.documents}) == 35


def test_f1_read_without_provenance_leaves_none(real_payload):
    """Backwards compatible: provenance args are optional."""
    result = MgiffordAdapter().read(real_payload)
    prov = result.entries()[0].provenance
    assert prov["source_file"] is None
    assert prov["source_file_sha256"] is None
    assert prov["ingested_at"] is None
    assert prov["summary_snapshot"]["total_files"] == 35
