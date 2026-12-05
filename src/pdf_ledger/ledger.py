"""pdf-ledger v0.1 — append-only JSONL persistence.

Persists ``LedgerEntry`` records as one self-contained JSON object per line and
restores the state ``DiffEngine`` needs across process restarts.

What is persisted, and why
--------------------------
Each line carries the full ``LedgerEntry`` (document + observation + provenance),
so a single line is enough to pin a verdict to its source file (F-1).

``load()`` reconstructs:

* ``seen_before``           — every document_id ever observed
* ``absences``              — consecutive-miss counters, so MISSING_ONCE can
                              escalate to DISAPPEARED *across restarts*
* ``last_seen_url``         — supports D-1 (URL for documents absent from both runs)
* ``previous_observations`` — the most recent run, for the next diff
* ``last_run_id``           — for report continuity

Durability model
----------------
Append-only, no rewriting. Writes are flushed and fsynced per append batch so a
crash cannot leave a half-valid line silently accepted as complete. On load, a
truncated final line is reported as a diagnostic and skipped rather than
crashing the restore — a ledger that cannot be read is worse than a ledger with
one known-damaged tail.

Stdlib only.  No network.  No PDF access.  No CLI.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .diff import DiffEngine
from .model import (
    ContentHash,
    Diagnostic,
    Document,
    LedgerEntry,
    Observation,
    ResultState,
    StateRule,
)

LEDGER_SCHEMA = "0.1"


class LedgerCorruptionError(RuntimeError):
    """The ledger file is malformed somewhere other than a torn final line."""



# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------

def _hash_to_json(h: ContentHash | None) -> dict[str, str] | None:
    return None if h is None else {"algorithm": h.algorithm, "value": h.value}


def _hash_from_json(d: Mapping[str, Any] | None) -> ContentHash | None:
    if not d:
        return None
    return ContentHash(algorithm=d["algorithm"], value=d["value"])  # type: ignore[arg-type]


def document_to_dict(doc: Document) -> dict[str, Any]:
    return {
        "document_id": doc.document_id,
        "site_origin": doc.site_origin,
        "document_host": doc.document_host,
        "canonical_url": doc.canonical_url,
        "source_url_first_seen": doc.source_url_first_seen,
        "canonicalization": {
            "applied": list(doc.canonicalization.applied),
            "query_present": doc.canonicalization.query_present,
            "query_classification": doc.canonicalization.query_classification,
        },
        "first_observed_at": doc.first_observed_at,
    }


def document_from_dict(d: Mapping[str, Any]) -> Document:
    from .model import Canonicalization

    canon = d.get("canonicalization") or {}
    return Document(
        document_id=d["document_id"],
        site_origin=d["site_origin"],
        document_host=d["document_host"],
        canonical_url=d["canonical_url"],
        source_url_first_seen=d["source_url_first_seen"],
        canonicalization=Canonicalization(
            applied=tuple(canon.get("applied") or ()),
            query_present=bool(canon.get("query_present")),
            query_classification=canon.get("query_classification", "unknown"),
        ),
        first_observed_at=d.get("first_observed_at", ""),
    )


def observation_to_dict(obs: Observation) -> dict[str, Any]:
    return {
        "observation_id": obs.observation_id,
        "run_id": obs.run_id,
        "source_url": obs.source_url,
        "observed_at": obs.observed_at,
        "document_host": obs.document_host,
        "reported_file_hash": _hash_to_json(obs.reported_file_hash),
        "reported_file_hash_legacy": _hash_to_json(obs.reported_file_hash_legacy),
        "verified_content_hash": _hash_to_json(obs.verified_content_hash),
        "result_state": obs.result_state.value,
        "state_rule": obs.state_rule.value,
        "scope_exempt": obs.scope_exempt,
        "scope_basis": obs.scope_basis,
        "scope_source": obs.scope_source,
        "findings": dict(obs.findings),
        "hard_failures": list(obs.hard_failures),
        "unverified_findings": list(obs.unverified_findings),
        "errors_raw": list(obs.errors_raw),
        "parser_notes": list(obs.parser_notes),
        "engine_name": obs.engine_name,
        "engine_version": obs.engine_version,
        "engine_version_source": obs.engine_version_source,
    }


def observation_from_dict(d: Mapping[str, Any]) -> Observation:
    return Observation(
        observation_id=d["observation_id"],
        run_id=d["run_id"],
        source_url=d["source_url"],
        observed_at=d.get("observed_at", ""),
        document_host=d.get("document_host", ""),
        reported_file_hash=_hash_from_json(d.get("reported_file_hash")),
        reported_file_hash_legacy=_hash_from_json(
            d.get("reported_file_hash_legacy")
        ),
        verified_content_hash=_hash_from_json(d.get("verified_content_hash")),
        result_state=ResultState(d["result_state"]),
        state_rule=StateRule(d["state_rule"]),
        scope_exempt=d.get("scope_exempt"),
        scope_basis=d.get("scope_basis"),
        scope_source=d.get("scope_source", "not_available"),
        findings=dict(d.get("findings") or {}),
        hard_failures=tuple(d.get("hard_failures") or ()),
        unverified_findings=tuple(d.get("unverified_findings") or ()),
        errors_raw=tuple(d.get("errors_raw") or ()),
        parser_notes=tuple(d.get("parser_notes") or ()),
        engine_name=d.get("engine_name", ""),
        engine_version=d.get("engine_version"),
        engine_version_source=d.get("engine_version_source", "not_available"),
    )


def entry_to_dict(entry: LedgerEntry) -> dict[str, Any]:
    return {
        "ledger_schema": entry.ledger_schema,
        "entry_id": entry.entry_id,
        "document": document_to_dict(entry.document),
        "observation": observation_to_dict(entry.observation),
        "provenance": dict(entry.provenance),
    }


def entry_from_dict(d: Mapping[str, Any]) -> LedgerEntry:
    schema = d.get("ledger_schema")
    if schema != LEDGER_SCHEMA:
        raise ValueError(
            f"unsupported ledger_schema {schema!r}; this reader understands "
            f"{LEDGER_SCHEMA!r} only"
        )
    return LedgerEntry(
        ledger_schema=LEDGER_SCHEMA,  # type: ignore[arg-type]
        entry_id=d["entry_id"],
        document=document_from_dict(d["document"]),
        observation=observation_from_dict(d["observation"]),
        provenance=dict(d.get("provenance") or {}),
    )


# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------

@dataclass
class LedgerState:
    """Everything DiffEngine needs to resume, plus the loaded entries."""

    entries: tuple[LedgerEntry, ...]
    seen_before: set[str]
    absences: dict[str, int]
    last_seen_url: dict[str, str]
    last_seen_observations: dict[str, Observation]
    previous_observations: tuple[Observation, ...]
    last_run_id: str | None
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def document_count(self) -> int:
        return len(self.seen_before)

    @property
    def line_count(self) -> int:
        return len(self.entries)


class Ledger:
    """Append-only JSONL ledger.

    ``Ledger(path)`` opens (or creates) the file.  ``append``/``append_many``
    write; ``load`` restores state; ``restore_engine`` wires that state into a
    ``DiffEngine`` so absence counters survive a restart.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    # -- writing ----------------------------------------------------------

    def append(self, entry: LedgerEntry) -> None:
        self.append_many([entry])

    def append_many(self, entries: Iterable[LedgerEntry]) -> int:
        """Write entries as JSONL.  Returns the number of lines written.

        Flushed and fsynced so a crash cannot yield a silently-accepted partial
        line.  Append-only: existing content is never rewritten.
        """
        rows = [json.dumps(entry_to_dict(e), sort_keys=True, ensure_ascii=False)
                for e in entries]
        if not rows:
            return 0

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(row)
                fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        return len(rows)

    # -- reading ----------------------------------------------------------

    def load(self, *, last_run_only: bool = False) -> LedgerState:
        """Restore state from disk.

        A truncated or unparseable final line is reported as a diagnostic and
        skipped; it is never silently treated as valid.
        """
        diagnostics: list[Diagnostic] = []
        entries: list[LedgerEntry] = []

        if not self.path.is_file():
            diagnostics.append(
                Diagnostic(
                    level="info",
                    code="ledger_absent",
                    message=f"no ledger at {self.path}; starting empty.",
                )
            )
            return LedgerState(
                entries=(),
                seen_before=set(),
                absences={},
                last_seen_url={},
                last_seen_observations={},
                previous_observations=(),
                last_run_id=None,
                diagnostics=tuple(diagnostics),
            )

        with open(self.path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()

        # A torn write can only affect the FINAL line.  Corruption anywhere else
        # is real corruption: skipping it would silently drop a document from an
        # audit trail, so it raises instead.
        last_content_lineno = 0
        for lineno, raw in enumerate(lines, start=1):
            if raw.strip():
                last_content_lineno = lineno

        for lineno, raw in enumerate(lines, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                if lineno == last_content_lineno:
                    diagnostics.append(
                        Diagnostic(
                            level="warning",
                            code="ledger_line_unreadable",
                            message=f"truncated final line {lineno} skipped: {exc}",
                            context={"line": lineno},
                        )
                    )
                    break
                raise LedgerCorruptionError(
                    f"{self.path}: malformed JSON at line {lineno} (not the final "
                    f"line, so this is corruption rather than a torn write): {exc}"
                ) from exc

            # Schema mismatch is never tolerated, at any position: a v0.1 reader
            # silently dropping v0.2 fields is worse than failing.
            entries.append(entry_from_dict(payload))

        # ---- reconstruct engine state ----------------------------------
        seen_before: set[str] = set()
        last_seen_url: dict[str, str] = {}
        # L-2: the last observation of EVERY document across the whole ledger,
        # so a document absent from the final run still has a D-2 baseline.
        last_seen_observations: dict[str, Observation] = {}
        for entry in entries:
            doc_id = entry.document.document_id
            seen_before.add(doc_id)
            last_seen_url[doc_id] = entry.observation.source_url
            last_seen_observations[doc_id] = entry.observation

        last_run_id = entries[-1].observation.run_id if entries else None

        # Most recent run's observations, ordered by the run's own sequence.
        run_sequence: list[str] = []
        for entry in entries:
            rid = entry.observation.run_id
            if not run_sequence or run_sequence[-1] != rid:
                if rid not in run_sequence:
                    run_sequence.append(rid)
        previous_observations = tuple(
            entry.observation
            for entry in entries
            if last_run_id is not None and entry.observation.run_id == last_run_id
        )

        absences = _compute_absences(entries, run_sequence)
        if last_run_only:
            entries = [e for e in entries if e.observation.run_id == last_run_id]

        return LedgerState(
            entries=tuple(entries),
            seen_before=seen_before,
            absences=absences,
            last_seen_url=last_seen_url,
            last_seen_observations=last_seen_observations,
            previous_observations=previous_observations,
            last_run_id=last_run_id,
            diagnostics=tuple(diagnostics),
        )

    def restore_engine(self, engine: DiffEngine | None = None) -> DiffEngine:
        """Load from disk and restore a DiffEngine so counters survive restarts."""
        state = self.load()
        eng = engine or DiffEngine()
        eng.restore(
            seen_before=state.seen_before,
            absences=state.absences,
            last_seen_url=state.last_seen_url,
            last_seen_observations=state.last_seen_observations,
            previous_observations=state.previous_observations,
            last_run_id=state.last_run_id,
            document_ids={
                o.source_url: e.document.document_id
                for e in state.entries
                for o in [e.observation]
            },
        )
        return eng


def _compute_absences(
    entries: Sequence[LedgerEntry], run_sequence: Sequence[str]
) -> dict[str, int]:
    """Replay run order to recover consecutive-miss counters.

    A document's counter is the number of consecutive runs, ending at the most
    recent run, in which it was absent after having been seen at least once.
    """
    if not run_sequence:
        return {}

    present_in: dict[str, set[str]] = {}
    for entry in entries:
        present_in.setdefault(entry.observation.run_id, set()).add(
            entry.document.document_id
        )

    all_ids: set[str] = {doc for ids in present_in.values() for doc in ids}

    absences: dict[str, int] = {}
    for doc_id in all_ids:
        counter = 0
        seen_yet = False
        for run_id in run_sequence:
            if doc_id in present_in.get(run_id, set()):
                seen_yet = True
                counter = 0
            elif seen_yet:
                counter += 1
        if counter:
            absences[doc_id] = counter
    return absences


def load_ledger(path: str | Path) -> LedgerState:
    """Convenience wrapper."""
    return Ledger(path).load()
