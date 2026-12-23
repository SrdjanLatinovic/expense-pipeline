"""Command line: python -m expense_pipeline"""
import argparse
import csv
import hashlib
import io
import os
import re
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

from pypdf import PdfReader

from .extract import extract
from .gemini import FatalApiError, GeminiClient, TemporaryApiError
from .rules import MANUAL_REVIEW, decide, main_category, money

COLUMNS = ["id", "category", "amount_eur", "decision", "reasoning"]


def load_env(path):
    """Read KEY=value lines; real environment variables take precedence."""
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.partition("=")
            if separator and not name.lstrip().startswith("#"):
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def total_in_text(pdf_bytes, total):
    """Check the model's total against the PDF text layer. Scans without text pass."""
    try:
        text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:
        return True
    numbers = {re.sub(r"\D", "", n) for n in re.findall(r"\d[\d.,]*[.,]\d{2}(?!\d)", text)}
    return not numbers or re.sub(r"\D", "", f"{abs(money(total)):.2f}") in numbers


def find_duplicates(claims, pdfs, facts):
    """Map claim id -> other claims with the same file or the same vendor and document number."""
    groups = defaultdict(set)
    for claim in claims:
        cid = claim["id"]
        if cid in pdfs:
            groups["file", hashlib.sha256(pdfs[cid]).hexdigest()].add(cid)
        if cid in facts and facts[cid]["document_number"].strip():
            f = facts[cid]
            groups["number", f["vendor"].strip().lower(),
                   f["document_number"].strip().lower(), money(f["total"])].add(cid)
    result = defaultdict(set)
    for ids in groups.values():
        for cid in ids:
            result[cid] |= ids - {cid}
    return {cid: sorted(others, key=lambda x: (len(x), x)) for cid, others in result.items()}


def main():
    parser = argparse.ArgumentParser(prog="expense_pipeline",
                                     description="Categorise and decide expense claims.")
    parser.add_argument("--claims", type=Path, default=Path("claims.csv"))
    parser.add_argument("--documents", type=Path, default=Path("documents"))
    parser.add_argument("--policy", type=Path, default=Path("policy.toml"))
    parser.add_argument("--output", type=Path, default=Path("results.csv"))
    parser.add_argument("--no-cache", action="store_true", help="ask the model again for every claim")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    load_env(Path(".env"))
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        sys.exit("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
    policy = tomllib.loads(args.policy.read_text(encoding="utf-8"))
    with args.claims.open(encoding="utf-8-sig", newline="") as handle:
        claims = list(csv.DictReader(handle))
    client = GeminiClient(api_key, os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest"),
                          rpm=float(os.environ.get("GEMINI_RPM", "12")))
    cache_dir = None if args.no_cache else Path(".cache")

    # Step 1: read every document with the model
    pdfs, facts, errors = {}, {}, {}
    for number, claim in enumerate(claims, 1):
        cid = claim["id"]
        print(f"[{number}/{len(claims)}] claim {cid}: {claim['document']}", flush=True)
        try:
            pdfs[cid] = (args.documents / claim["document"]).read_bytes()
            facts[cid] = extract(client, claim, pdfs[cid], policy["categories"], cache_dir)
        except FatalApiError as error:
            sys.exit(f"The Gemini API refused the request, check the key and model name.\n{error}")
        except OSError as error:
            errors[cid] = f"The document could not be opened ({type(error).__name__})"
        except TemporaryApiError as error:
            errors[cid] = f"The AI model could not read the document ({error})"

    # Step 2: apply the policy, now that all documents are known
    duplicates = find_duplicates(claims, pdfs, facts)
    rows = []
    for claim in claims:
        cid = claim["id"]
        if cid in errors:
            category, amount, decision = "other", money(claim["amount_eur"]), MANUAL_REVIEW
            reason = (f"{errors[cid]}, so the category and amount are not verified. "
                      "Check the whole claim by hand.")
        else:
            f = facts[cid]
            category = main_category(f)
            in_eur = f["currency"].strip().upper() in ("EUR", "€")
            amount = money(f["total"] if in_eur else claim["amount_eur"])
            decision, reason = decide(f, claim["amount_eur"], policy, duplicates.get(cid, ()),
                                      total_in_text(pdfs[cid], f["total"]))
        rows.append(dict(zip(COLUMNS, [cid, category, f"{amount:.2f}", decision, reason])))
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    counts = Counter(row["decision"] for row in rows)
    print(f"Saved {args.output}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if errors:
        print(f"Not processed by the model: claims {', '.join(errors)}. Run again to retry them.")


if __name__ == "__main__":
    main()
