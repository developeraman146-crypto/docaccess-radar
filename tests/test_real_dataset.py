"""TC-01 .. TC-11 and TC-14 .. TC-19 against the real Issue #305 fixture.

The fixture is the 35-record report for lib.hoover.mcdaniel.edu,
sha256 5fb53ac4…f1bc8.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from conftest import REAL_SHA256, real_fixture_path
from pdf_ledger.model import (
    ResultState,
    Severity,
    StateRule,
    TEST_SEVERITY,
    canonicalize_url,
    coverage_report,
    derive_hard_failures,
    rule_distribution,
    severity_of,
    state_distribution,
)

# Indices established during the data audit.
IDX_CORRUPT_A = 1     # Accessible null, BrokenFile true
IDX_ACCESSIBLE_ERRORS = 7   # Accessible true, non-empty errors
IDX_MISSING_REPORT = 11     # report null, status error
IDX_CORRUPT_B = 17    # Accessible null, BrokenFile true
IDX_EXEMPT_AND_PASS = 29    # Accessible true AND Exempt true


# ---------------------------------------------------------------------------
# Fixture integrity
# ---------------------------------------------------------------------------

def test_fixture_sha256_unchanged():
    """The dataset must be byte-identical to the audited file."""
    digest = hashlib.sha256(real_fixture_path().read_bytes()).hexdigest()
    assert digest == REAL_SHA256


# ---------------------------------------------------------------------------
# TC-01 .. TC-06
# ---------------------------------------------------------------------------

def test_tc01_full_dataset_ingest(real_payload, real_ingest):
    assert len(real_payload["files"]) == 35
    assert len(real_ingest.observations) == 35
    assert len(real_ingest.documents) == 35
    # INV-8
    assert len(real_ingest.observations) == real_payload["summary"]["total_files"]
    assert len({d.document_id for d in real_ingest.documents}) == 35


def test_tc02_summary_reconciliation(real_payload, real_ingest):
    summary = real_payload["summary"]
    obs = real_ingest.observations

    assert summary["accessible"] == sum(
        1 for o in obs if o.result_state is ResultState.PASS
    )
    assert summary["exempt"] == sum(1 for o in obs if o.scope_exempt is True)
    assert summary["errored"] == sum(
        1 for o in obs if o.result_state is ResultState.ERROR
    ) - 2  # two corrupt-but-analysed are ERROR in our model, 'errored' upstream
    assert summary["total_files"] == len(obs)


def test_tc03_state_rule_distribution(real_ingest):
    """Finding 1: R2 and R6 are unreachable on this dataset."""
    dist = rule_distribution(real_ingest.observations)
    assert dist[StateRule.R1_STATUS_ERROR.value] == 1
    assert dist[StateRule.R2_REPORT_NULL.value] == 0
    assert dist[StateRule.R3_BROKEN_FILE.value] == 2
    assert dist[StateRule.R4_ACCESSIBLE_FALSE.value] == 30
    assert dist[StateRule.R5_ACCESSIBLE_TRUE.value] == 2
    assert dist[StateRule.R6_OTHERWISE.value] == 0
    assert sum(dist.values()) == 35


def test_tc03b_state_distribution(real_ingest):
    assert state_distribution(real_ingest.observations) == {
        "pass": 2,
        "fail": 30,
        "error": 3,
        "unverified": 0,
    }


def test_tc04_verified_content_hash_invariant(real_ingest):
    """INV-1 / ruling E-8."""
    assert all(o.verified_content_hash is None for o in real_ingest.observations)


def test_tc05_engine_version_invariant(real_payload, real_ingest):
    """INV-2 / ruling E-7. Version must never be synthesised."""
    assert all(o.engine_version is None for o in real_ingest.observations)
    assert all(
        o.engine_version_source == "not_available" for o in real_ingest.observations
    )
    # No version key anywhere in the source payload.
    blob = json.dumps(real_payload).lower()
    assert '"engine_version"' not in blob
    # PDFVersion is present but must not be used as engine version.
    assert "pdfversion" in blob
    assert {o.engine_version for o in real_ingest.observations} == {None}


def test_tc06_source_url_byte_identity(real_payload, real_ingest):
    """INV-5."""
    expected = [f["url"] for f in real_payload["files"]]
    actual = [o.source_url for o in real_ingest.observations]
    assert actual == expected


# ---------------------------------------------------------------------------
# TC-07 .. TC-11
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("index", [IDX_CORRUPT_A, IDX_CORRUPT_B])
def test_tc07_corrupt_but_analysed_is_error_not_fail(real_payload, real_ingest, index):
    """The integrity case this schema exists to prevent."""
    record = real_payload["files"][index]
    assert record["status"] == "analysed"          # upstream claims analysed
    assert record["report"]["BrokenFile"] is True  # but the file is corrupt
    assert record["report"]["Accessible"] is None

    obs = real_ingest.observations[index]
    assert obs.result_state is ResultState.ERROR
    assert obs.state_rule is StateRule.R3_BROKEN_FILE
    # Must not be mistaken for a fail or a pass.
    assert obs.result_state is not ResultState.FAIL
    assert obs.result_state is not ResultState.PASS


def test_tc07b_analysed_but_broken_emits_warning(real_ingest):
    codes = [d.code for d in real_ingest.diagnostics]
    assert codes.count("analysed_but_broken") == 2


def test_tc08_missing_report_fires_r1_not_r2(real_payload, real_ingest):
    obs = real_ingest.observations[IDX_MISSING_REPORT]
    assert real_payload["files"][IDX_MISSING_REPORT]["report"] is None
    assert obs.result_state is ResultState.ERROR
    # R1 shadows R2: status=='error' matches first.
    assert obs.state_rule is StateRule.R1_STATUS_ERROR
    assert obs.scope_exempt is None
    assert obs.scope_source == "not_available"


@pytest.mark.parametrize("index", [IDX_ACCESSIBLE_ERRORS, IDX_EXEMPT_AND_PASS])
def test_tc09_accessible_true_with_nonempty_errors_is_pass(real_payload, real_ingest, index):
    """INV-3: errors_raw must have zero influence on the verdict."""
    record = real_payload["files"][index]
    assert record["errors"], "fixture record should have non-empty errors"
    assert record["report"]["Accessible"] is True

    obs = real_ingest.observations[index]
    assert obs.result_state is ResultState.PASS
    assert obs.errors_raw  # preserved verbatim …
    assert obs.errors_raw[0] == record["errors"][0]


def test_tc10_exempt_and_pass_coexist(real_ingest):
    """Requirement 4: scope is orthogonal to state."""
    obs = real_ingest.observations[IDX_EXEMPT_AND_PASS]
    assert obs.result_state is ResultState.PASS
    assert obs.scope_exempt is True
    assert obs.scope_basis is None  # E-5


def test_tc11_exempt_orthogonality_matrix(real_ingest):
    matrix: dict[tuple[str, object], int] = {}
    for o in real_ingest.observations:
        key = (o.result_state.value, o.scope_exempt)
        matrix[key] = matrix.get(key, 0) + 1

    assert matrix[("fail", True)] == 16
    assert matrix[("fail", False)] == 14
    assert matrix[("pass", True)] == 1
    assert matrix[("pass", False)] == 1
    assert matrix[("error", False)] == 2
    assert matrix[("error", None)] == 1
    assert sum(matrix.values()) == 35


def test_tc11b_scope_basis_always_null(real_ingest):
    """E-5: never imply a legal rationale."""
    assert all(o.scope_basis is None for o in real_ingest.observations)


def test_tc11c_scope_exempt_warning_emitted(real_ingest):
    """E-6: loud warning that the cutoff is reporter-side."""
    scope_diags = [
        d for d in real_ingest.diagnostics if d.code == "scope_exempt_reporter_side"
    ]
    assert len(scope_diags) == 1
    assert "2018-09-23" in scope_diags[0].message
    assert "no demonstrated legal meaning" in scope_diags[0].message


# ---------------------------------------------------------------------------
# TC-14 .. TC-19  (identity and URL handling)
# ---------------------------------------------------------------------------

IDX_MEANINGFUL_QUERY = 26   # ...constitution-en.pdf?ua=1
IDX_OPAQUE_QUERY = 13       # ...?pYhLHZ6Ya_...
PERCENT_ENCODED = (6, 15, 17, 18, 21, 33)
HTTP_URLS = (12, 15, 25)
PORT_URL = 29
EXTENSIONLESS = (0, 23)


def test_tc14_meaningful_query_preserved(real_ingest):
    obs = real_ingest.observations[IDX_MEANINGFUL_QUERY]
    doc = real_ingest.documents[IDX_MEANINGFUL_QUERY]
    assert "?ua=1" in obs.source_url
    assert "?ua=1" in doc.canonical_url
    assert doc.canonicalization.query_present is True
    assert doc.canonicalization.query_classification == "unknown"


def test_tc14b_query_does_not_merge_distinct_documents(real_ingest):
    a, _ = canonicalize_url("https://example.org/doc.pdf?ua=1")
    b, _ = canonicalize_url("https://example.org/doc.pdf?ua=2")
    assert a != b


def test_tc15_opaque_query_preserved(real_ingest):
    doc = real_ingest.documents[IDX_OPAQUE_QUERY]
    assert "?pYhLHZ6Ya_" in doc.canonical_url
    assert doc.canonicalization.query_classification == "unknown"
    assert doc.canonicalization.query_present is True


def test_tc16_percent_encoding_not_decoded(real_ingest):
    for index in PERCENT_ENCODED:
        doc = real_ingest.documents[index]
        assert "%20" in doc.source_url_first_seen
        assert "%20" in doc.canonical_url
        assert " " not in doc.canonical_url


def test_tc17_extensionless_urls_ingested(real_ingest):
    for index in EXTENSIONLESS:
        obs = real_ingest.observations[index]
        assert not obs.source_url.endswith(".pdf")
        assert obs.result_state in (ResultState.FAIL, ResultState.PASS, ResultState.ERROR)
    assert len(real_ingest.observations) == 35  # nothing filtered out


def test_tc18_port_and_http_scheme_retained(real_ingest):
    port_doc = real_ingest.documents[PORT_URL]
    assert ":443" in port_doc.source_url_first_seen
    # Port stripping is OFF by default (ruling E-2).
    assert ":443" in port_doc.canonical_url

    for index in HTTP_URLS:
        doc = real_ingest.documents[index]
        assert doc.source_url_first_seen.startswith("http://")
        # http is NOT silently upgraded to https.
        assert doc.canonical_url.startswith("http://")


def test_tc19_site_origin_differs_from_document_host(real_ingest):
    assert len({d.site_origin for d in real_ingest.documents}) == 1
    assert len({d.document_host for d in real_ingest.observations}) == 27


def test_tc19b_all_urls_remain_distinct(real_ingest):
    """Ruling E-2: canonicalisation must introduce no collisions."""
    canonical = [d.canonical_url for d in real_ingest.documents]
    assert len(set(canonical)) == 35


# ---------------------------------------------------------------------------
# Test-severity vocabulary (ruling E-4)
# ---------------------------------------------------------------------------

def test_e4_severity_vocabulary_complete():
    """Every *Test field in the fixture must be assigned a severity."""
    required = {
        "TaggedTest", "EmptyTextTest", "ProtectedTest",           # hard
        "TitleTest", "LanguageTest", "BookmarksTest",             # soft
        "TaggedContentTest", "TaggedAnnotationsTest",
        "FiguresAltTextTest", "NestedAltTextTest", "HeadingsTest",
        "ListsTest", "TablesTest", "FormsTest",
        "TaggedFormFieldsTest", "HidesAnnotationTest",
    }
    assert required <= set(TEST_SEVERITY)
    for name in required:
        assert TEST_SEVERITY[name] in (Severity.HARD, Severity.SOFT)


def test_e4_explicit_severities():
    assert severity_of("TaggedTest") is Severity.HARD
    assert severity_of("EmptyTextTest") is Severity.HARD
    assert severity_of("ProtectedTest") is Severity.HARD
    assert severity_of("TitleTest") is Severity.SOFT
    assert severity_of("LanguageTest") is Severity.SOFT
    assert severity_of("BookmarksTest") is Severity.SOFT
    # unknown defaults to hard
    assert severity_of("SomeFutureTest") is Severity.HARD


def test_e4_warn_is_never_hard():
    findings = {"HeadingsTest": "Warn", "TablesTest": "Warn", "ListsTest": "Warn"}
    assert derive_hard_failures(findings) == ()


def test_e4_title_fail_is_soft():
    findings = {"TitleTest": "Fail"}
    assert derive_hard_failures(findings) == ()
    assert derive_hard_failures({"TaggedTest": "Fail"}) == ("TaggedTest",)


def test_e4_notapplicable_not_hard():
    assert derive_hard_failures({"FormsTest": "NotApplicable"}) == ()


# ---------------------------------------------------------------------------
# TC-23 — coverage honesty
# ---------------------------------------------------------------------------

def test_tc23_coverage_warning_emitted(real_ingest, capsys=None):
    report = coverage_report(real_ingest.observations)

    assert report.total_observations == 35
    assert len(report.rules_exercised) == 4
    assert len(report.rules_unexercised) == 2
    assert "R2_report_null" in report.rules_unexercised
    assert "R6_otherwise" in report.rules_unexercised
    assert report.missing_hashes == 0
    assert report.duplicate_urls == 0
    assert report.duplicate_content_hashes == 0

    joined = " ".join(report.warnings)
    assert "4 of 6 precedence rules" in joined
    assert "INV-6" in joined
    assert "duplicate" in joined.lower()

    # Emit so the warning is visible in the test run output.
    print("\n=== TC-23 COVERAGE WARNING ===")
    for warning in report.warnings:
        print("  WARNING:", warning)
