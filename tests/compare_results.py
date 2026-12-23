"""Compare results.csv with the expected answers: python tests/compare_results.py [results.csv]"""
import csv
import sys
from pathlib import Path


def load(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return {row["id"]: row for row in csv.DictReader(handle)}


expected = load(Path(__file__).parent / "expected.csv")
actual = load(sys.argv[1] if len(sys.argv) > 1 else "results.csv")
differences = [
    f"claim {cid} {field}: expected {row[field]}, got {actual.get(cid, {}).get(field)}"
    for cid, row in expected.items() for field in ("category", "amount_eur", "decision")
    if actual.get(cid, {}).get(field) != row[field]
]
print("\n".join(differences) or f"All {len(expected)} claims match.")
sys.exit(bool(differences))
