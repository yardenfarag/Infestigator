"""Write the JSON Schema files of all messages, or check that they are up to date.

Usage::

    uv run python scripts/export_schemas.py           # rewrite packages/contracts/schemas/
    uv run python scripts/export_schemas.py --check   # exit 1 if the files are out of date
"""

import argparse
import sys
from pathlib import Path

from infestigator_common import Boundary, BoundaryError
from infestigator_contracts.schema_export import find_drift, write_schemas

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "packages" / "contracts" / "schemas"


def main() -> int:
    """Run the export or the check and return the process exit code.

    Raises:
        BoundaryError: If the schema files cannot be read or written.
    """
    try:
        return _run()
    except OSError as exc:
        raise BoundaryError(Boundary.SCRIPT, "export_schemas.main", exc) from exc


def _run() -> int:
    """Parse the arguments and do the export or the check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only check, do not write")
    args = parser.parse_args()

    if args.check:
        problems = find_drift(SCHEMA_DIR)
        for problem in problems:
            print(problem)
        if problems:
            print("Schemas are out of date. Run: uv run python scripts/export_schemas.py")
            return 1
        print("Schemas are up to date.")
        return 0

    for path in write_schemas(SCHEMA_DIR):
        print(f"wrote {path.relative_to(SCHEMA_DIR.parents[2])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
