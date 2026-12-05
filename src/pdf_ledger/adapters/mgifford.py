"""pdf-ledger v0.1 — mgifford/pdf-crawler report.json adapter.

Reads the ``report.json`` produced by mgifford/pdf-crawler and emits
``Document`` + ``Observation`` records per schema 0.1.

Approved rulings applied
------------------------
E-1  Reads TOP-LEVEL fields (the bloom mirror).  At ingest the top-level
     ``report`` is asserted equal to ``analyses.bloom.report``.  Any mismatch
     raises ``BranchMismatchError`` — the adapter never silently picks a branch.
E-5  ``scope_basis`` is always None.
E-6  ``Exempt`` is passed through verbatim, with a loud warning that the
     2018-09-23 cutoff is a reporter-side rule with no demonstrated legal
     meaning for the crawled site.
E-7  ``engine_version`` is always None, source "not_available".
E-8  ``file_hash`` populates ``reported_file_hash`` only.

Stdlib only.  Performs no network access and opens no PDFs.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from ..model import (
    ContentHash,
    Diagnostic,
    Document,
    LedgerEntry,
    Observation,
    ResultState,
    StateRule,
    canonicalize_url,
    derive_hard_failures,
    derive_unverified_findings,
    document_id_for,
    resolve_result_state,
)

ADAPTER_NAME = "mgifford/pdf-crawler@report.json"
ADAPTER_VERSION = "0.1"

#: Tests we lift out of ``report`` into ``Observation.findings``.
KNOWN_TEST_FIELDS: tuple[str, ...] = (
    "TaggedTest",
    "EmptyTextTest",
    "ProtectedTest",
    "TitleTest",
    "LanguageTest",
    "BookmarksTest",
    "TaggedContentTest",
    "TaggedAnnotationsTest",
    "FiguresAltTextTest",
    "NestedAltTextTest",
    "HeadingsTest",
    "ListsTest",
    "TablesTest",
    "FormsTest",
    "TaggedFormFieldsTest",
    "HidesAnnotationTest",
)


class BranchMismatchError(RuntimeError):
    """Raised when top-level ``report`` diverges from ``analyses.bloom.report``.

    Ruling E-1: fail loudly, never silently pick a branch.
    """


@dataclass(frozen=True)
class IngestResult:
    documents: tuple[Document, ...]
    observations: tuple[Observation, ...]
    diagnostics: tuple[Diagnostic, ...]
    meta: Mapping[str, Any]

    def entries(self) -> tuple[LedgerEntry, ...]:
        """Pair documents and observations into ledger entries.

        F-1: every entry is self-contained and pinnable to its source file from a
        bare JSONL line — source_file, source_file_sha256, summary_snapshot and
        ingested_at are carried in provenance.
        """
        by_url = {d.source_url_first_seen: d for d in self.documents}
        source_file = self.meta.get("source_file")
        source_sha = self.meta.get("source_file_sha256")
        summary_snapshot = self.meta.get("summary_snapshot") or {}
        ingested_at = self.meta.get("ingested_at")

        out: list[LedgerEntry] = []
        for obs in self.observations:
            doc = by_url[obs.source_url]
            out.append(
                LedgerEntry(
                    ledger_schema="0.1",
                    entry_id=_h("ent", doc.document_id, obs.observation_id),
                    document=doc,
                    observation=obs,
                    provenance={
                        "adapter": ADAPTER_NAME,
                        "adapter_version": ADAPTER_VERSION,
                        "run_id": obs.run_id,
                        "source_file": source_file,
                        "source_file_sha256": source_sha,
                        "summary_snapshot": dict(summary_snapshot),
                        "ingested_at": ingested_at,
                    },
                )
            )
        return tuple(out)


def _h(prefix: str, *parts: str) -> str:
    payload = "\x1f".join(parts).encode("utf-8")
    return f"{prefix}_{hashlib.sha256(payload).hexdigest()[:32]}"


def _as_hash(algorithm: str, value: object) -> ContentHash | None:
    """Wrap a reported hash.  Empty/absent values stay None (never invented)."""
    if not isinstance(value, str) or not value.strip():
        return None
    return ContentHash(algorithm=algorithm, value=value.strip())  # type: ignore[arg-type]


class MgiffordAdapter:
    """``ReportAdapter`` implementation for mgifford/pdf-crawler."""

    name = ADAPTER_NAME
    version = ADAPTER_VERSION

    # -- entry points -----------------------------------------------------

    def read(
        self,
        payload: Mapping[str, Any],
        *,
        source_file: str | None = None,
        source_file_sha256: str | None = None,
        ingested_at: str | None = None,
    ) -> IngestResult:
        diagnostics: list[Diagnostic] = []
        files = payload.get("files")
        if not isinstance(files, list):
            raise ValueError("report.json has no 'files' list")

        summary = payload.get("summary") or {}
        run_id = str(summary.get("generated_at") or "")
        if not run_id:
            diagnostics.append(
                Diagnostic(
                    level="warning",
                    code="missing_run_id",
                    message="summary.generated_at absent; run_id is empty.",
                )
            )

        # -- E-6: scope warning, always emitted when the field is present ---
        if any(
            isinstance(f.get("report"), dict) and "Exempt" in f["report"]
            for f in files
        ):
            diagnostics.append(
                Diagnostic(
                    level="warning",
                    code="scope_exempt_reporter_side",
                    message=(
                        "Exempt is a reporter-side flag derived from a hardcoded "
                        "2018-09-23 cutoff (Luxembourg). It has no demonstrated legal "
                        "meaning for the crawled site. Passed through verbatim; never "
                        "present this as legally verified."
                    ),
                )
            )

        # -- coverage denominator (observed absent in the real fixture) -----
        if summary.get("pages_crawled") == 0:
            diagnostics.append(
                Diagnostic(
                    level="warning",
                    code="pages_crawled_absent",
                    message=(
                        "summary.pages_crawled == 0: no page denominator is available, so "
                        "document-per-page coverage cannot be computed for this run."
                    ),
                )
            )

        documents: list[Document] = []
        observations: list[Observation] = []

        for index, record in enumerate(files):
            doc, obs, record_diags = self._read_record(
                record, index=index, run_id=run_id
            )
            documents.append(doc)
            observations.append(obs)
            diagnostics.extend(record_diags)

        # INV-8
        total = summary.get("total_files")
        if isinstance(total, int) and total != len(observations):
            raise ValueError(
                f"INV-8 violated: summary.total_files={total} but "
                f"{len(observations)} observations were read"
            )

        return IngestResult(
            documents=tuple(documents),
            observations=tuple(observations),
            diagnostics=tuple(diagnostics),
            meta={
                "run_id": run_id,
                "summary": summary,
                "file_count": len(files),
                # F-1 provenance — makes every LedgerEntry self-contained.
                "source_file": source_file,
                "source_file_sha256": source_file_sha256,
                "summary_snapshot": _summary_snapshot(summary),
                "ingested_at": ingested_at,
            },
        )

    # -- ReportAdapter contract ------------------------------------------

    def read_documents(
        self, payload: Mapping[str, Any], **kwargs: Any
    ) -> Sequence[Document]:
        return self.read(payload, **kwargs).documents

    def read_observations(
        self, payload: Mapping[str, Any], **kwargs: Any
    ) -> Sequence[Observation]:
        return self.read(payload, **kwargs).observations

    # -- internals --------------------------------------------------------

    def _read_record(
        self, record: Mapping[str, Any], *, index: int, run_id: str
    ) -> tuple[Document, Observation, list[Diagnostic]]:
        diags: list[Diagnostic] = []

        source_url = record.get("url")
        if not isinstance(source_url, str) or not source_url.strip():
            raise ValueError(f"record {index} has no url")

        status = record.get("status")
        report = record.get("report")
        if report is not None and not isinstance(report, Mapping):
            raise ValueError(f"record {index} has a non-object report")

        # ---- E-1 guard: top-level report must equal analyses.bloom.report --
        analyses = record.get("analyses")
        if isinstance(analyses, Mapping):
            bloom = analyses.get("bloom")
            if isinstance(bloom, Mapping):
                bloom_report = bloom.get("report")
                if bloom_report != report:
                    raise BranchMismatchError(
                        f"record {index} ({source_url}): top-level report differs from "
                        "analyses.bloom.report. Refusing to pick a branch."
                    )
                bloom_status = bloom.get("status")
                if bloom_status is not None and bloom_status != status:
                    raise BranchMismatchError(
                        f"record {index} ({source_url}): top-level status {status!r} "
                        f"differs from analyses.bloom.status {bloom_status!r}."
                    )

        # ---- identity -----------------------------------------------------
        site_origin = str(record.get("site") or "")
        canonical_url, canon = canonicalize_url(source_url)
        document_id = document_id_for(site_origin, canonical_url)
        document_host = (urlsplit(source_url).hostname or "").lower()

        # ---- observation timestamp (bloom branch, then crawled_at) --------
        observed_at = ""
        if isinstance(analyses, Mapping):
            bloom = analyses.get("bloom")
            if isinstance(bloom, Mapping):
                observed_at = str(bloom.get("analysed_at") or "")
        if not observed_at:
            observed_at = str(record.get("crawled_at") or "")
        if not observed_at:
            diags.append(
                Diagnostic(
                    level="warning",
                    code="missing_observed_at",
                    message=f"record {index} ({source_url}) has no timestamp.",
                    context={"index": index, "url": source_url},
                )
            )

        # ---- verdict ------------------------------------------------------
        state, rule = resolve_result_state(status=status, report=report)

        # -- the integrity case this schema exists to prevent --------------
        if (
            state is ResultState.ERROR
            and rule is StateRule.R3_BROKEN_FILE
            and status == "analysed"
        ):
            diags.append(
                Diagnostic(
                    level="warning",
                    code="analysed_but_broken",
                    message=(
                        f"record {index} ({source_url}) reports status='analysed' but "
                        "BrokenFile=true; classified ERROR, not analysed."
                    ),
                    context={"index": index, "url": source_url},
                )
            )

        # ---- findings -----------------------------------------------------
        findings: dict[str, str | None] = {}
        if isinstance(report, Mapping):
            for name in KNOWN_TEST_FIELDS:
                if name in report:
                    findings[name] = report.get(name)  # type: ignore[assignment]

        # ---- scope (orthogonal to result_state) --------------------------
        if isinstance(report, Mapping):
            raw_exempt = report.get("Exempt")
            scope_exempt = raw_exempt if isinstance(raw_exempt, bool) else None
            scope_source = "reporter_field"
        else:
            scope_exempt = None
            scope_source = "not_available"

        doc = Document(
            document_id=document_id,
            site_origin=site_origin,
            document_host=document_host,
            canonical_url=canonical_url,
            source_url_first_seen=source_url,
            canonicalization=canon,
            first_observed_at=observed_at,
        )

        obs = Observation(
            observation_id=_h("obs", run_id, source_url, observed_at),
            run_id=run_id,
            source_url=source_url,
            observed_at=observed_at,
            document_host=document_host,
            reported_file_hash=_as_hash("sha256", record.get("file_hash")),
            reported_file_hash_legacy=_as_hash("md5", record.get("md5")),
            verified_content_hash=None,  # INV-1 / E-8
            result_state=state,
            state_rule=rule,
            scope_exempt=scope_exempt,
            scope_basis=None,  # E-5
            scope_source=scope_source,  # type: ignore[arg-type]
            findings=findings,
            hard_failures=derive_hard_failures(findings),
            unverified_findings=derive_unverified_findings(findings),
            errors_raw=tuple(str(e) for e in (record.get("errors") or [])),
            parser_notes=tuple(d.message for d in diags),
            engine_name=str(record.get("engine") or ""),
            engine_version=None,  # E-7 / INV-2
            engine_version_source="not_available",
        )

        if obs.reported_file_hash is None:
            diags.append(
                Diagnostic(
                    level="warning",
                    code="hash_unavailable",
                    message=(
                        f"record {index} ({source_url}) has no reported file hash; "
                        "change detection must return UNKNOWN, never UNCHANGED."
                    ),
                    context={"index": index, "url": source_url},
                )
            )

        return doc, obs, diags


#: Summary counters carried into every entry's provenance (F-1).
SUMMARY_SNAPSHOT_KEYS: tuple[str, ...] = (
    "generated_at",
    "total_files",
    "analysed",
    "pending",
    "errored",
    "accessible",
    "issues_found",
    "totally_inaccessible",
    "broken",
    "exempt",
    "pages_crawled",
)


def _summary_snapshot(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Copy the run's counters so an entry can be reconciled from a bare line."""
    return {key: summary.get(key) for key in SUMMARY_SNAPSHOT_KEYS}


def load_report(path: str | Path) -> Mapping[str, Any]:
    """Load a report.json from disk.  No network, no PDF access."""
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def file_sha256(path: str | Path) -> str:
    """sha256 of the source file, used to pin entries to their provenance."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ingest_file(
    path: str | Path, *, ingested_at: str | None = None
) -> IngestResult:
    """Ingest a report.json, pinning every entry to the source file (F-1).

    ``ingested_at`` is injected for deterministic tests; when omitted it defaults
    to the current UTC time.
    """
    resolved = Path(path)
    payload = load_report(resolved)
    if ingested_at is None:
        ingested_at = (
            __import__("datetime")
            .datetime.now(__import__("datetime").timezone.utc)
            .isoformat()
        )
    return MgiffordAdapter().read(
        payload,
        source_file=str(resolved),
        source_file_sha256=file_sha256(resolved),
        ingested_at=ingested_at,
    )
