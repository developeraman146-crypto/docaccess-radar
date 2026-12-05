"""pdf-ledger v0.1 — cross-run comparison (diff).

Compares two runs' observations (previous vs current) and reports, per document:

* **Presence** — ACTIVE / MISSING_ONCE / DISAPPEARED / RETURNED, keyed by
  ``document_id`` (same URL = same document across runs).
* **Content** — CHANGED / UNCHANGED / UNKNOWN, with INV-6 enforced: a ``None``
  hash on either side yields UNKNOWN and can never yield UNCHANGED.
* **Verdict transition** — ``previous -> current``, recorded orthogonally to
  content so ``FAIL->FAIL`` with a changed hash is CHANGED *and* a transition.
* **Collisions** — two distinct URLs sharing one content hash remain two
  documents, cross-linked via ``content_hash_collision``.

Deliberately not the CLI.  ``diff.py`` is a pure library over Observations.

Design note on MISSING_ONCE / DISAPPEARED
-----------------------------------------
A pure two-run diff cannot distinguish "absent once" from "absent twice" — that
needs a third data point.  ``DiffEngine`` therefore carries a small amount of
run history (the set of ``document_id`` values seen in earlier runs).  When no
history is supplied it degrades honestly to MISSING_ONCE rather than guessing
DISAPPEARED, because under-reporting an absence is safer than inventing one.

Stdlib only.  No network.  No PDF access.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Mapping, Sequence

from .model import ContentHash, Observation, ResultState

#: Number of consecutive missed runs before a document is DISAPPEARED.
ABSENCE_THRESHOLD = 2


class Presence(str, Enum):
    ACTIVE = "ACTIVE"                # present in current run
    MISSING_ONCE = "MISSING_ONCE"    # absent this run, present previously
    DISAPPEARED = "DISAPPEARED"      # absent for >= ABSENCE_THRESHOLD runs
    RETURNED = "RETURNED"            # was missing, present again now
    NEW = "NEW"                      # never seen before this run


class ContentChange(str, Enum):
    CHANGED = "CHANGED"
    UNCHANGED = "UNCHANGED"
    UNKNOWN = "UNKNOWN"              # either side's hash is None (INV-6)


@dataclass(frozen=True)
class DocumentDelta:
    """Everything we know about one document across the compared runs."""

    document_id: str
    source_url: str | None

    presence: Presence
    content: ContentChange | None        # None when the document is absent now
    previous_state: ResultState | None
    current_state: ResultState | None
    verdict_transition: str | None       # e.g. "FAIL->PASS"

    previous_hash: str | None
    current_hash: str | None

    content_hash_collision: bool = False
    collision_with: tuple[str, ...] = ()
    absence_count: int = 0               # consecutive missed runs

    @property
    def is_regression(self) -> bool:
        """A document that got worse.

        A regression is: content changed, or the verdict worsened by severity
        rank.  ``RETURNED`` is **not** by itself a regression — a document that
        vanished and came back byte-identical with an unchanged verdict is a
        clean return, and counting it as a regression would inflate the
        regression count in exactly the monitoring scenario this exists for.
        A returning document only counts when its content changed or its verdict
        worsened.
        """
        if self.content is ContentChange.CHANGED:
            return True
        if self.previous_state is not None and self.current_state is not None:
            return _severity_rank(self.current_state) > _severity_rank(
                self.previous_state
            )
        return False


@dataclass(frozen=True)
class DiffReport:
    entries: tuple[DocumentDelta, ...]
    previous_run_id: str | None
    current_run_id: str | None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    # -- convenience views ------------------------------------------------

    def by_presence(self, presence: Presence) -> tuple[DocumentDelta, ...]:
        return tuple(e for e in self.entries if e.presence is presence)

    def by_content(self, content: ContentChange) -> tuple[DocumentDelta, ...]:
        return tuple(e for e in self.entries if e.content is content)

    def verdict_transitions(self) -> tuple[DocumentDelta, ...]:
        return tuple(e for e in self.entries if e.verdict_transition is not None)

    def regressions(self) -> tuple[DocumentDelta, ...]:
        return tuple(e for e in self.entries if e.is_regression)

    def collisions(self) -> tuple[DocumentDelta, ...]:
        return tuple(e for e in self.entries if e.content_hash_collision)

    def counts(self) -> dict[str, int]:
        return {
            "total": len(self.entries),
            **{p.value: len(self.by_presence(p)) for p in Presence},
            **{c.value: len(self.by_content(c)) for c in ContentChange},
            "regressions": len(self.regressions()),
            "collisions": len(self.collisions()),
        }

    def to_dict(self) -> dict:
        """JSON-ready form (no CLI wiring yet)."""
        return {
            "previous_run_id": self.previous_run_id,
            "current_run_id": self.current_run_id,
            "counts": self.counts(),
            "warnings": list(self.warnings),
            "documents": [
                {
                    "document_id": e.document_id,
                    "source_url": e.source_url,
                    "presence": e.presence.value,
                    "content": e.content.value if e.content else None,
                    "previous_state": e.previous_state.value if e.previous_state else None,
                    "current_state": e.current_state.value if e.current_state else None,
                    "verdict_transition": e.verdict_transition,
                    "previous_hash": e.previous_hash,
                    "current_hash": e.current_hash,
                    "content_hash_collision": e.content_hash_collision,
                    "collision_with": list(e.collision_with),
                    "absence_count": e.absence_count,
                    "is_regression": e.is_regression,
                }
                for e in self.entries
            ],
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SEVERITY = {
    ResultState.PASS: 0,
    ResultState.UNVERIFIED: 1,
    ResultState.FAIL: 2,
    ResultState.ERROR: 3,
}


def _severity_rank(state: ResultState) -> int:
    """Higher is worse.  ERROR is worse than FAIL: we know less, and the file is broken."""
    return _SEVERITY[state]


def compare_content(
    previous: ContentHash | None, current: ContentHash | None
) -> ContentChange:
    """INV-6: a None hash on either side is UNKNOWN, never UNCHANGED."""
    if previous is None or current is None:
        return ContentChange.UNKNOWN
    if previous.value != current.value:
        return ContentChange.CHANGED
    return ContentChange.UNCHANGED


def _index_by_document(observations: Iterable[Observation]) -> dict[str, Observation]:
    """Key by a URL-derived id so the diff does not need the Document objects."""
    out: dict[str, Observation] = {}
    for obs in observations:
        # Observations carry the canonical identity indirectly; callers normally
        # pass observations that already share document_id semantics via
        # diff_runs(), which has access to Documents.
        out.setdefault(_identity_of(obs), obs)
    return out


def _identity_of(obs: Observation) -> str:
    """Fallback identity when only Observations are available.

    Mirrors E-3 at the observation level: documents are identified by URL, not
    by content.  ``diff_runs`` prefers real ``document_id`` values when given.
    """
    from .model import canonicalize_url, document_id_for

    canonical, _ = canonicalize_url(obs.source_url)
    return document_id_for("", canonical)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class DiffEngine:
    """Stateful across runs so MISSING_ONCE can escalate to DISAPPEARED.

    Feed successive runs with ``update()``.  Each call compares the new run
    against the previously seen run and the accumulated absence counters.
    """

    def __init__(self) -> None:
        self._previous: Mapping[str, Observation] | None = None
        self._seen_before: set[str] = set()
        self._absences: dict[str, int] = {}
        self._last_run_id: str | None = None
        # D-1: a document absent from BOTH compared runs would otherwise have no
        # URL at all, leaving only an opaque document_id in the report.
        self._last_seen_url: dict[str, str] = {}
        # Baseline for documents that skipped a run: a RETURNED document must be
        # compared against the last time we actually saw it, or its content and
        # verdict cannot be evaluated (D-2 depends on this).
        self._last_seen_obs: dict[str, Observation] = {}

    # -- public -----------------------------------------------------------

    def update(
        self,
        observations: Sequence[Observation],
        *,
        run_id: str | None = None,
        document_ids: Mapping[str, str] | None = None,
    ) -> DiffReport:
        """Compare ``observations`` against the previously supplied run.

        ``document_ids`` optionally maps ``source_url -> document_id`` so the
        diff can use the real E-3 identities rather than the URL fallback.
        """
        current = self._index(observations, document_ids)
        previous_run_id = self._last_run_id      # capture before rolling forward
        report = self._diff(
            current, run_id=run_id, previous_run_id=previous_run_id
        )

        # roll state forward
        for doc_id, obs in current.items():
            self._last_seen_url[doc_id] = obs.source_url
            self._last_seen_obs[doc_id] = obs
        self._seen_before |= set(current)
        for doc_id in current:
            self._absences[doc_id] = 0
        # L-1: increment for EVERY document we already know about, not just the
        # ones in the immediately previous run.  Iterating only _previous meant a
        # counter froze after one miss (the doc had already left _previous), so a
        # third consecutive absence still reported absence_count=2 while the
        # ledger replay counted it correctly.
        for doc_id in set(self._absences) | set(self._seen_before):
            if doc_id not in current:
                self._absences[doc_id] = self._absences.get(doc_id, 0) + 1
        self._previous = current
        self._last_run_id = run_id
        return report

    # -- state accessors (used by ledger.py to persist/restore) -----------

    @property
    def seen_before(self) -> set[str]:
        return set(self._seen_before)

    @property
    def absences(self) -> dict[str, int]:
        return dict(self._absences)

    @property
    def last_seen_url(self) -> dict[str, str]:
        return dict(self._last_seen_url)

    @property
    def previous_observations(self) -> Mapping[str, Observation] | None:
        return self._previous

    @property
    def last_run_id(self) -> str | None:
        return self._last_run_id

    def restore(
        self,
        *,
        seen_before: Iterable[str] = (),
        absences: Mapping[str, int] | None = None,
        last_seen_url: Mapping[str, str] | None = None,
        last_seen_observations: Mapping[str, Observation] | None = None,
        previous_observations: Sequence[Observation] | None = None,
        last_run_id: str | None = None,
        document_ids: Mapping[str, str] | None = None,
    ) -> None:
        """Restore engine state, typically from a persisted ledger.

        L-2: ``last_seen_observations`` is the *per-document* last observation
        across the whole ledger, not just the last run.  Rebuilding the D-2
        baseline from ``previous_observations`` alone loses every document that
        was absent from the final run, so a return after a restart could not be
        compared against anything.
        """
        self._seen_before = set(seen_before)
        self._absences = dict(absences or {})
        self._last_seen_url = dict(last_seen_url or {})

        if last_seen_observations:
            self._last_seen_obs.update(last_seen_observations)

        if previous_observations is not None:
            for obs in previous_observations:
                key = (
                    document_ids[obs.source_url]
                    if document_ids and obs.source_url in document_ids
                    else _identity_of(obs)
                )
                self._last_seen_obs[key] = obs
        self._last_run_id = last_run_id
        self._previous = (
            self._index(previous_observations, document_ids)
            if previous_observations is not None
            else None
        )

    # -- internals --------------------------------------------------------

    @staticmethod
    def _index(
        observations: Sequence[Observation],
        document_ids: Mapping[str, str] | None,
    ) -> dict[str, Observation]:
        out: dict[str, Observation] = {}
        for obs in observations:
            if document_ids and obs.source_url in document_ids:
                key = document_ids[obs.source_url]
            else:
                key = _identity_of(obs)
            out.setdefault(key, obs)
        return out

    def _diff(
        self,
        current: Mapping[str, Observation],
        *,
        run_id: str | None,
        previous_run_id: str | None = None,
    ) -> DiffReport:
        previous = self._previous
        warnings: list[str] = []
        deltas: list[DocumentDelta] = []

        # Documents with an outstanding absence counter must remain in the
        # universe even once they have dropped out of both runs, otherwise a
        # second consecutive miss silently stops being reported.
        all_ids = set(current) | set(previous or {}) | set(self._absences)

        for doc_id in sorted(all_ids):
            cur = current.get(doc_id)
            prev = (previous or {}).get(doc_id)

            # ---- presence ----------------------------------------------
            if cur is not None and prev is not None:
                presence = Presence.ACTIVE
                absence_count = 0
            elif cur is not None and prev is None:
                if doc_id in self._seen_before or self._absences.get(doc_id, 0) > 0:
                    presence = Presence.RETURNED
                else:
                    presence = Presence.NEW
                absence_count = 0
            else:  # absent now
                misses = self._absences.get(doc_id, 0) + 1
                absence_count = misses
                presence = (
                    Presence.DISAPPEARED
                    if misses >= ABSENCE_THRESHOLD
                    else Presence.MISSING_ONCE
                )

            # ---- baseline for comparison -------------------------------
            # Prefer the previous run; fall back to the last run in which we
            # actually saw this document (covers RETURNED after one or more
            # misses, and lets D-2 judge a return on its merits).
            baseline = prev if prev is not None else self._last_seen_obs.get(doc_id)

            # ---- content ----------------------------------------------
            content: ContentChange | None
            if cur is None:
                content = None
                prev_hash = cur_hash = None
            else:
                prev_hash = (
                    baseline.reported_file_hash.value
                    if baseline and baseline.reported_file_hash
                    else None
                )
                cur_hash = (
                    cur.reported_file_hash.value
                    if cur.reported_file_hash
                    else None
                )
                if baseline is None:
                    content = None  # genuinely new, nothing to compare against
                else:
                    content = compare_content(
                        baseline.reported_file_hash, cur.reported_file_hash
                    )

            # ---- verdict transition ------------------------------------
            prev_state = baseline.result_state if baseline else None
            cur_state = cur.result_state if cur else None
            transition = (
                f"{prev_state.value.upper()}->{cur_state.value.upper()}"
                if prev_state is not None and cur_state is not None
                else None
            )

            deltas.append(
                DocumentDelta(
                    document_id=doc_id,
                    source_url=_resolve_url(cur, prev, doc_id, self._last_seen_url),
                    presence=presence,
                    content=content,
                    previous_state=prev_state,
                    current_state=cur_state,
                    verdict_transition=transition,
                    previous_hash=prev_hash,
                    current_hash=cur_hash,
                    absence_count=absence_count,
                )
            )

        # ---- content-hash collisions (TC-21) ---------------------------
        if current:
            deltas = _annotate_collisions(deltas, current, warnings)
            if any(d.content_hash_collision for d in deltas):
                warnings.append(
                    "Two or more distinct documents share one content hash. Both are "
                    "retained and cross-linked (content_hash_collision); nothing was "
                    "silently merged at ingest."
                )

        # ---- honest limitation note -----------------------------------
        # Fire when there is genuinely no history, including diff_runs([], obs)
        # where an empty "previous" run was supplied rather than None.
        if previous is None or (not previous and not self._seen_before):
            warnings.append(
                "No previous run supplied: every present document is NEW (or ACTIVE "
                "if it was seen in an earlier update) and no content comparison is possible."
            )

        return DiffReport(
            entries=tuple(deltas),
            previous_run_id=previous_run_id,
            current_run_id=run_id,
            warnings=tuple(warnings),
        )


def _resolve_url(
    cur: Observation | None,
    prev: Observation | None,
    doc_id: str,
    last_seen: Mapping[str, str],
) -> str | None:
    """D-1: fall back to the last URL we ever saw for this document.

    Order of preference: current run -> previous run -> last seen anywhere.
    Without the third step a DISAPPEARED document carries only an opaque id.
    """
    if cur is not None:
        return cur.source_url
    if prev is not None:
        return prev.source_url
    return last_seen.get(doc_id)


def _annotate_collisions(
    deltas: list[DocumentDelta],
    current: Mapping[str, Observation],
    warnings: list[str],
) -> list[DocumentDelta]:
    """Flag documents sharing a content hash.  Never merges them."""
    by_hash: dict[str, list[str]] = {}
    for doc_id, obs in current.items():
        if obs.reported_file_hash is not None:
            by_hash.setdefault(obs.reported_file_hash.value, []).append(doc_id)

    colliding: dict[str, tuple[str, ...]] = {}
    for _hash, ids in by_hash.items():
        if len(ids) > 1:
            for doc_id in ids:
                colliding[doc_id] = tuple(sorted(i for i in ids if i != doc_id))

    if not colliding:
        return deltas

    out: list[DocumentDelta] = []
    for delta in deltas:
        partners = colliding.get(delta.document_id)
        if not partners:
            out.append(delta)
            continue
        out.append(
            DocumentDelta(
                document_id=delta.document_id,
                source_url=delta.source_url,
                presence=delta.presence,
                content=delta.content,
                previous_state=delta.previous_state,
                current_state=delta.current_state,
                verdict_transition=delta.verdict_transition,
                previous_hash=delta.previous_hash,
                current_hash=delta.current_hash,
                content_hash_collision=True,
                collision_with=partners,
                absence_count=delta.absence_count,
            )
        )
    return out


# ---------------------------------------------------------------------------
# One-shot convenience
# ---------------------------------------------------------------------------

def diff_runs(
    previous: Sequence[Observation],
    current: Sequence[Observation],
    *,
    previous_run_id: str | None = None,
    current_run_id: str | None = None,
    previous_absences: Mapping[str, int] | None = None,
    seen_before: Iterable[str] | None = None,
    document_ids: Mapping[str, str] | None = None,
) -> DiffReport:
    """Stateless two-run diff, with optional carried history.

    ``previous_absences`` lets a caller that persists state correctly escalate a
    second consecutive miss to DISAPPEARED.  Without it, a two-run diff honestly
    reports MISSING_ONCE.
    """
    engine = DiffEngine()
    engine.update(previous, run_id=previous_run_id, document_ids=document_ids)
    if seen_before:
        engine._seen_before |= set(seen_before)
    if previous_absences:
        engine._absences.update(previous_absences)
    return engine.update(current, run_id=current_run_id, document_ids=document_ids)


def diff_ingests(
    previous_ingest,
    current_ingest,
    *,
    previous_absences: Mapping[str, int] | None = None,
    seen_before: Iterable[str] | None = None,
) -> DiffReport:
    """Convenience wrapper over two IngestResults, using real document_ids."""
    def id_map(ingest):
        return {d.source_url_first_seen: d.document_id for d in ingest.documents}

    return diff_runs(
        previous_ingest.observations,
        current_ingest.observations,
        previous_run_id=previous_ingest.meta.get("run_id"),
        current_run_id=current_ingest.meta.get("run_id"),
        previous_absences=previous_absences,
        seen_before=seen_before,
        # current-run ids take precedence over previous-run ids
        document_ids=id_map(previous_ingest) | id_map(current_ingest),
    )
