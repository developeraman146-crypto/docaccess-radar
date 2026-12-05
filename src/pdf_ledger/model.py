"""pdf-ledger v0.1 — data contract models.

Schema 0.1.  Canonicalisation rules are FROZEN under this schema: any change to
``canonicalize_url`` requires a schema version bump.

Invariants asserted by the test suite
-------------------------------------
INV-1  verified_content_hash is None for 100% of v0.1 observations
INV-2  engine_version is never synthesised from PDFVersion / Producer / Creator
INV-3  result_state is never derived from errors_raw
INV-4  scope_exempt never influences result_state
INV-5  source_url is byte-identical to the reporter's ``url`` field
INV-6  a null hash never yields a change-detection result of UNCHANGED
INV-7  every Observation carries a state_rule
INV-8  len(observations) == summary.total_files for a well-formed report

Approved rulings applied here
-----------------------------
E-2  canonicalisation ladder: strip fragment -> lowercase scheme+host only ->
     RETAIN query -> RETAIN percent-encoding -> port stripping OFF by default.
E-3  document_id = sha256(site_origin + canonical_url)
E-4  Warn is NEVER a hard failure.  TitleTest Fail is SOFT.
E-5  scope_basis stays None; the ledger must not imply a legal rationale.
E-7  engine_version stays None with engine_version_source "not_available".
E-8  file_hash is REPORTED only; verified_content_hash stays None.

Stdlib only.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Literal, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

LEDGER_SCHEMA = "0.1"


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class ResultState(str, Enum):
    """Closed set.  v0.1 has exactly four members."""

    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"
    UNVERIFIED = "unverified"


class StateRule(str, Enum):
    """Which precedence rule produced the state.  Persisted for audit."""

    R1_STATUS_ERROR = "R1_status_error"
    R2_REPORT_NULL = "R2_report_null"
    R3_BROKEN_FILE = "R3_broken_file"
    R4_ACCESSIBLE_FALSE = "R4_accessible_false"
    R5_ACCESSIBLE_TRUE = "R5_accessible_true"
    R6_OTHERWISE = "R6_otherwise"


class Severity(str, Enum):
    HARD = "hard"
    SOFT = "soft"


# ---------------------------------------------------------------------------
# Test severity vocabulary (ruling E-4)
# ---------------------------------------------------------------------------
#
# Every *Test field present in the Issue #305 fixture, with severity and a
# one-line rationale.  HARD = content is unreadable, unopenable, or a
# structural blocker.  SOFT = a quality defect that does not by itself prevent
# a screen reader from using the document.
#
# "Warn" is NEVER a hard failure regardless of which test emits it.

TEST_SEVERITY: Mapping[str, Severity] = {
    # -- explicitly HARD (ruling E-4) -------------------------------------
    "TaggedTest": Severity.HARD,
    "EmptyTextTest": Severity.HARD,
    "ProtectedTest": Severity.HARD,
    # -- explicitly SOFT (ruling E-4) -------------------------------------
    "TitleTest": Severity.SOFT,
    "LanguageTest": Severity.SOFT,
    "BookmarksTest": Severity.SOFT,
    # -- all remaining tests default to HARD (ruling E-4) ----------------
    "TaggedContentTest": Severity.HARD,
    "TaggedAnnotationsTest": Severity.HARD,
    "FiguresAltTextTest": Severity.HARD,
    "NestedAltTextTest": Severity.HARD,
    "HeadingsTest": Severity.HARD,
    "ListsTest": Severity.HARD,
    "TablesTest": Severity.HARD,
    "FormsTest": Severity.HARD,
    "TaggedFormFieldsTest": Severity.HARD,
    "HidesAnnotationTest": Severity.HARD,
}

TEST_RATIONALE: Mapping[str, str] = {
    "TaggedTest": "No structure tree means assistive technology cannot navigate the document at all.",
    "EmptyTextTest": "Image-only content; nothing for a screen reader to read without OCR.",
    "ProtectedTest": "Security settings block assistive-technology access to the text.",
    "TitleTest": "A missing title is a WCAG 2.4.2 defect but the document remains readable.",
    "LanguageTest": "Missing/incorrect language causes mispronunciation but not unreadability.",
    "BookmarksTest": "Navigation aid for long documents; absence is a usability, not a blocker.",
    "TaggedContentTest": "Real content exists outside the structure tree; it will be skipped.",
    "TaggedAnnotationsTest": "Annotations absent from the structure tree are unreachable.",
    "FiguresAltTextTest": "Figures without alternate text are silent to assistive technology.",
    "NestedAltTextTest": "Nested elements with broken alternate text lose their semantics.",
    "HeadingsTest": "Broken heading hierarchy destroys navigation landmarks.",
    "ListsTest": "List semantics lost; content still reads but structure is gone.",
    "TablesTest": "Data tables without header associations cannot be navigated.",
    "FormsTest": "Form controls without labels cannot be operated.",
    "TaggedFormFieldsTest": "Form fields absent from the structure tree are unreachable.",
    "HidesAnnotationTest": "Hidden annotations that are not artefacts leak into the reading order.",
}

ALL_TEST_FIELDS: tuple[str, ...] = tuple(TEST_SEVERITY.keys())


def severity_of(test_name: str) -> Severity:
    """Unknown tests default to HARD, per ruling E-4."""
    return TEST_SEVERITY.get(test_name, Severity.HARD)


def derive_hard_failures(findings: Mapping[str, str | None]) -> tuple[str, ...]:
    """Tests that FAILED *and* are HARD.  ``Warn`` and ``NotApplicable`` never count."""
    return tuple(
        sorted(
            name
            for name, value in findings.items()
            if value == "Fail" and severity_of(name) is Severity.HARD
        )
    )


def derive_unverified_findings(findings: Mapping[str, str | None]) -> tuple[str, ...]:
    """Known tests that were present in the report but produced no verdict."""
    return tuple(sorted(name for name, value in findings.items() if value is None))


# ---------------------------------------------------------------------------
# UUID-free deterministic ids
# ---------------------------------------------------------------------------

def document_id_for(site_origin: str, canonical_url: str) -> str:
    """Ruling E-3: sha256(site_origin + canonical_url).

    Note: plain concatenation is used exactly as approved.  ``site_origin`` is a
    hostname and ``canonical_url`` always begins with a scheme, so the
    concatenation is unambiguous in practice (see doc E-3b).
    """
    digest = hashlib.sha256(f"{site_origin}{canonical_url}".encode("utf-8")).hexdigest()
    return f"doc_{digest}"


def _stable_id(prefix: str, *parts: str) -> str:
    payload = "\x1f".join(parts).encode("utf-8")
    return f"{prefix}_{hashlib.sha256(payload).hexdigest()[:32]}"


# ---------------------------------------------------------------------------
# Canonicalisation (ruling E-2) — FROZEN under schema 0.1
# ---------------------------------------------------------------------------

def canonicalize_url(url: str) -> tuple[str, "Canonicalization"]:
    """Apply the approved ladder.  Conservative by policy.

    1. strip fragment                      -> "strip_fragment"
    2. lowercase scheme and host only      -> "lowercase_scheme" / "lowercase_host"
    3. RETAIN query string                 (never stripped)
    4. RETAIN percent-encoding             (never decoded)
    5. port stripping OFF by default       (port retained verbatim)

    Over-merging is unrecoverable; under-merging is merely untidy.  All 35 URLs
    in the Issue #305 fixture remain distinct under this function.
    """
    applied: list[str] = []
    parts = urlsplit(url)

    if parts.fragment:
        applied.append("strip_fragment")

    # F-2: urlsplit() already lowercases the scheme, so comparing parts.scheme
    # against its own lowercase can never detect the change. Read the scheme's
    # ORIGINAL case from the raw string instead. Canonical output is unchanged;
    # only the audit record is corrected.
    raw_scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.\-]*):", url)
    raw_scheme = raw_scheme_match.group(1) if raw_scheme_match else ""
    if raw_scheme and raw_scheme != raw_scheme.lower():
        applied.append("lowercase_scheme")

    scheme = parts.scheme.lower()

    # urlsplit().hostname is already lowercased, so split the netloc manually
    # in order to detect whether the original was mixed-case.
    netloc = parts.netloc
    userinfo = ""
    if "@" in netloc:
        userinfo, _, hostport = netloc.rpartition("@")
        userinfo += "@"
    else:
        hostport = netloc

    if hostport.startswith("["):  # IPv6 literal
        close = hostport.find("]")
        if close != -1:
            host_raw = hostport[: close + 1]
            port_part = hostport[close + 1 :]
        else:
            host_raw, port_part = hostport, ""
    else:
        host_raw, sep, port_raw = hostport.partition(":")
        port_part = f":{port_raw}" if sep else ""

    if host_raw != host_raw.lower():
        applied.append("lowercase_host")
    netloc = f"{userinfo}{host_raw.lower()}{port_part}"

    # Query is retained verbatim; percent-encoding is never decoded.
    canonical = urlunsplit((scheme, netloc, parts.path, parts.query, ""))

    canon = Canonicalization(
        applied=tuple(applied),
        query_present=bool(parts.query),
        # v0.1 performs no query classification; always "unknown" (see doc E-2b).
        query_classification="unknown",
    )
    return canonical, canon


# ---------------------------------------------------------------------------
# Frozen dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContentHash:
    """A hash as reported by a tool.  Possession of a hash is NOT proof of content."""

    algorithm: Literal["sha256", "md5"]
    value: str


@dataclass(frozen=True)
class Canonicalization:
    """Explicit record of what was done to source_url."""

    applied: tuple[str, ...]
    query_present: bool
    query_classification: Literal["opaque", "meaningful", "unknown"]


@dataclass(frozen=True)
class Document:
    """Identity.  Stable across scans.  Contains no verdicts."""

    document_id: str
    site_origin: str
    document_host: str
    canonical_url: str
    source_url_first_seen: str
    canonicalization: Canonicalization
    first_observed_at: str


@dataclass(frozen=True)
class Observation:
    """One scan's view of one document.  Immutable."""

    observation_id: str
    run_id: str
    source_url: str
    observed_at: str
    document_host: str

    reported_file_hash: ContentHash | None
    reported_file_hash_legacy: ContentHash | None
    verified_content_hash: ContentHash | None  # INV-1: always None in v0.1

    result_state: ResultState
    state_rule: StateRule  # INV-7

    scope_exempt: bool | None
    scope_basis: str | None
    scope_source: Literal["reporter_field", "not_available"]

    findings: Mapping[str, str | None]
    hard_failures: tuple[str, ...]
    unverified_findings: tuple[str, ...]

    errors_raw: tuple[str, ...]  # INV-3: never parsed for state
    parser_notes: tuple[str, ...]

    engine_name: str
    engine_version: str | None  # INV-2: never synthesised
    engine_version_source: Literal["not_available", "reported", "pinned_at_ingest"]


@dataclass(frozen=True)
class LedgerEntry:
    """The persisted JSONL line.  Self-contained."""

    ledger_schema: Literal["0.1"]
    entry_id: str
    document: Document
    observation: Observation
    provenance: Mapping[str, object]


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Diagnostic:
    """A loud, structured warning.  Never silently discarded."""

    level: Literal["info", "warning", "error"]
    code: str
    message: str
    context: Mapping[str, object] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# The precedence ladder
# ---------------------------------------------------------------------------

def resolve_result_state(
    *,
    status: str | None,
    report: Mapping[str, object] | None,
) -> tuple[ResultState, StateRule]:
    """Apply the six-rule precedence ladder.  First match wins.

    R1 status == "error"                  -> ERROR,      R1
    R2 report is None                     -> ERROR,      R2
    R3 report.BrokenFile is True          -> ERROR,      R3
    R4 report.Accessible is False         -> FAIL,       R4
    R5 report.Accessible is True          -> PASS,       R5
    R6 otherwise                          -> UNVERIFIED, R6

    R3/R4/R5 use STRICT identity checks.  This is required, not stylistic:
    ``BrokenFile`` is ``null`` in the ``bloom`` branch but ``false`` in the
    ``original`` branch for the same document.  ``null`` must never coerce to
    False, and a missing value must never be read as a pass.
    """
    # R1
    if status == "error":
        return ResultState.ERROR, StateRule.R1_STATUS_ERROR

    # R2
    if report is None:
        return ResultState.ERROR, StateRule.R2_REPORT_NULL

    # R3 — strict
    if report.get("BrokenFile") is True:
        return ResultState.ERROR, StateRule.R3_BROKEN_FILE

    accessible = report.get("Accessible")

    # R4 — strict
    if accessible is False:
        return ResultState.FAIL, StateRule.R4_ACCESSIBLE_FALSE

    # R5 — strict
    if accessible is True:
        return ResultState.PASS, StateRule.R5_ACCESSIBLE_TRUE

    # R6
    return ResultState.UNVERIFIED, StateRule.R6_OTHERWISE


# ---------------------------------------------------------------------------
# Coverage reporting (feeds TC-23)
# ---------------------------------------------------------------------------

_RULE_ORDER = (
    StateRule.R1_STATUS_ERROR,
    StateRule.R2_REPORT_NULL,
    StateRule.R3_BROKEN_FILE,
    StateRule.R4_ACCESSIBLE_FALSE,
    StateRule.R5_ACCESSIBLE_TRUE,
    StateRule.R6_OTHERWISE,
)


def rule_distribution(observations: Iterable[Observation]) -> dict[str, int]:
    """Count how often each precedence rule fired, including the zeroes."""
    counts = {rule.value: 0 for rule in _RULE_ORDER}
    for obs in observations:
        counts[obs.state_rule.value] += 1
    return counts


def state_distribution(observations: Iterable[Observation]) -> dict[str, int]:
    counts = {state.value: 0 for state in ResultState}
    for obs in observations:
        counts[obs.result_state.value] += 1
    return counts


@dataclass(frozen=True)
class CoverageReport:
    """Honest statement of what a dataset does and does not exercise."""

    total_observations: int
    rules_exercised: tuple[str, ...]
    rules_unexercised: tuple[str, ...]
    missing_hashes: int
    duplicate_urls: int
    duplicate_content_hashes: int
    warnings: tuple[str, ...]


def coverage_report(observations: Sequence[Observation]) -> CoverageReport:
    """Compute TC-23 coverage.  Never claims completeness it cannot demonstrate."""
    dist = rule_distribution(observations)
    exercised = tuple(r for r, n in dist.items() if n > 0)
    unexercised = tuple(r for r, n in dist.items() if n == 0)

    missing_hashes = sum(1 for o in observations if o.reported_file_hash is None)

    url_counts: dict[str, int] = {}
    hash_counts: dict[str, int] = {}
    for o in observations:
        url_counts[o.source_url] = url_counts.get(o.source_url, 0) + 1
        if o.reported_file_hash is not None:
            key = o.reported_file_hash.value
            hash_counts[key] = hash_counts.get(key, 0) + 1

    dup_urls = sum(1 for n in url_counts.values() if n > 1)
    dup_hashes = sum(1 for n in hash_counts.values() if n > 1)

    warnings: list[str] = []
    if unexercised:
        warnings.append(
            f"Only {len(exercised)} of {len(dist)} precedence rules are exercised by this "
            f"dataset; {', '.join(unexercised)} require synthetic fixtures."
        )
    if missing_hashes == 0:
        warnings.append(
            "No observation has a missing hash: INV-6 (null hash never UNCHANGED) is "
            "not exercised by this dataset."
        )
    if dup_urls == 0 and dup_hashes == 0:
        warnings.append(
            "No duplicate URLs or content hashes: identity-collision handling is not "
            "exercised by this dataset."
        )

    return CoverageReport(
        total_observations=len(observations),
        rules_exercised=exercised,
        rules_unexercised=unexercised,
        missing_hashes=missing_hashes,
        duplicate_urls=dup_urls,
        duplicate_content_hashes=dup_hashes,
        warnings=tuple(warnings),
    )
