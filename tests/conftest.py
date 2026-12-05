"""Shared fixtures and helpers for the pdf-ledger v0.1 test suite."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

FIXTURES = ROOT / "tests" / "fixtures"

#: The real Issue #305 dataset.  Deliberately looked up in several locations so
#: the suite runs whether the fixture lives in the repo or is staged externally.
REAL_CANDIDATES = (
    FIXTURES / "r305.json",
    FIXTURES / "20261106-172656-lib.hoover.mcdaniel.edu_report.json",
    Path("/tmp/r305.json"),
)

REAL_SHA256 = "5fb53ac47028f5f3bbe9bee2448cc77dd12f02d92fdb9ca7df511b61f68f1bc8"


def real_fixture_path() -> Path:
    for candidate in REAL_CANDIDATES:
        if candidate.is_file():
            return candidate
    pytest.skip(
        "real fixture r305.json not found (expected sha256 "
        f"{REAL_SHA256[:12]}…) in: "
        + ", ".join(str(c) for c in REAL_CANDIDATES)
    )


@pytest.fixture(scope="session")
def real_payload() -> dict:
    with open(real_fixture_path(), "r", encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="session")
def real_ingest(real_payload):
    from pdf_ledger.adapters.mgifford import MgiffordAdapter

    return MgiffordAdapter().read(real_payload)


@pytest.fixture(scope="session")
def synthetic() -> dict:
    with open(FIXTURES / "synthetic_identity_cases.json", "r", encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="session")
def synthetic_ingests(synthetic):
    from pdf_ledger.adapters.mgifford import MgiffordAdapter

    adapter = MgiffordAdapter()
    return [adapter.read(run["report"]) for run in synthetic["runs"]]


def obs_by_url(ingest, url):
    for obs in ingest.observations:
        if obs.source_url == url:
            return obs
    raise AssertionError(f"no observation for {url}")


@pytest.fixture(scope="session")
def runs(synthetic):
    """The four synthetic runs, ingested once for the whole session."""
    from pdf_ledger.adapters.mgifford import MgiffordAdapter

    adapter = MgiffordAdapter()
    return [adapter.read(run["report"]) for run in synthetic["runs"]]
