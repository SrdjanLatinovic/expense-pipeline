# Expense pipeline

Reads employee expense claims and their PDF documents, and writes a category, the amount in EUR,
a decision (`APPROVED`, `REJECTED` or `MANUAL_REVIEW`) and a short explanation to `results.csv`.

## How to run

Requires Python 3.11 or newer.

```
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

Set the API key: copy `.env.example` to `.env` and put your key from
[Google AI Studio](https://aistudio.google.com/api-keys) after `GEMINI_API_KEY=`. `.env` is
git-ignored. A `GEMINI_API_KEY` environment variable works too.

```
python -m expense_pipeline
```

A full run takes 3 to 4 minutes because of the rate limit. Model answers are cached in `.cache/`,
so an interrupted run continues where it stopped; `--no-cache` asks the model again. `--help` lists
the options. `GEMINI_MODEL` and `GEMINI_RPM` override the model and the requests per minute.

Tests (no API key needed): `python -m unittest discover -s tests -t .`

## Model

Google Gemini Flash-Lite (`gemini-flash-lite-latest`). It reads PDFs directly, including their
layout, returns JSON that follows a given schema, and its free tier is enough for 40 documents.
The task for the model is narrow (reading and classifying), so a larger model is not necessary.

## How it arrives at its results

**The model extracts facts, and code makes the decision.** Limits and comparisons are then exact,
repeatable, testable and easy to explain.

1. **Read (AI, `extract.py`).** One request per claim, with the PDF and the claim description. The
   model returns the line items (amount, category, alcohol, personal, nights), total, currency, type
   of transport, client name, and whether the business purpose is clear, unclear or contradicted by
   the document. It never sees the claimed amount and is not asked for a decision.
2. **Check (code).** Line items must add up to the total, and the total must appear in the PDF's
   text. If not, the claim goes to manual review.
3. **Find duplicates (code).** Same file contents, or same vendor, document number and total.
4. **Decide (code, `rules.py`).** The category is the one with the largest total. The policy is
   applied using the limits in `policy.toml`, and the explanation comes from the rule that matched.

**Rate limits and errors (`gemini.py`).** Requests are spaced to 12 per minute, below the limit of
about 15. HTTP 429, 5xx, network errors and malformed answers are retried with increasing delays,
respecting the delay the server asks for. If a document still fails, its claim goes to manual review
and the run continues. A rejected key stops the run with a clear message.

### Where the policy leaves room for interpretation

A clear violation is rejected. When a person could resolve an open question, the claim goes to
manual review.

| Situation | Decision |
|---|---|
| Claimed amount differs from the document | Manual review; the document's amount is reported |
| Purpose is vague, or the document contradicts it | Manual review |
| Duplicate | Manual review for every copy, since we cannot know which is valid |
| Only alcohol or only personal items | Rejected |
| Some alcohol or personal items | Manual review, with the remaining amount stated |
| Hotel bill with dinner or parking | Only the room counts towards the nightly limit |
| Equipment, software and services on one document | Added together for the 200 EUR limit |
| Not in EUR, or no rule covers it (e.g. flights) | Manual review |

Several rules can apply at once. The order is: duplicates and credit notes, unreliable readings,
clear violations, open questions, approval.

## Protecting against regressions

The basis for this is in the repository. `tests/expected.csv` holds the expected category, amount and
decision for all 40 claims, and this compares a run with it:

```
python -m expense_pipeline --no-cache
python tests/compare_results.py
```

The expected answers are our interpretation of the policy, not an official solution. They were
written during development on the same documents, so a match shows that nothing changed, not how
accurate the pipeline is on new documents.

For production I would add:

- a CI job that runs the unit tests on every change, and the comparison whenever the prompt, schema
  or model changes, blocking the merge on any difference;
- several runs per change, to tell a real regression from normal model variation;
- a separate set of documents never used for tuning the prompt, extended with each case that a
  reviewer corrects;
- special attention to wrong approvals, which cost more than an unnecessary manual review;
- a pinned model version instead of `-latest`, so the model changes only when we decide.

## What I would improve with more time

- Test on scans, photos, other currencies and handwritten receipts; all 40 documents here are clean,
  digital and in EUR.
- Convert currencies using the exchange rate on the document's date.
- Detect near-duplicates, such as a photo and a PDF of the same receipt.
- Compare document dates with submission dates, and check an employee's claims together (for example,
  one purchase split to stay under the limit).
- A simple screen where reviewers see the document next to the explanation and record their decision.
