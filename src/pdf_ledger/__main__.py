"""Enable ``python3 -m pdf_ledger`` (equivalent to ``python3 -m pdf_ledger.cli``)."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
