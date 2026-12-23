"""Deterministic step: apply the expense policy to the extracted facts."""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

APPROVED, REJECTED, MANUAL_REVIEW = "APPROVED", "REJECTED", "MANUAL_REVIEW"
PURCHASES = ("equipment", "software", "services")


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def category_totals(facts):
    totals = defaultdict(Decimal)
    for item in facts["line_items"]:
        totals[item["category"]] += money(item["amount"])
    return totals


def main_category(facts):
    """The category with the largest total (by size, so credit notes work too)."""
    totals = category_totals(facts)
    return max(totals, key=lambda category: abs(totals[category]))


def _names(items):
    return ", ".join(item["description"] for item in items)


def decide(facts, claimed, policy, duplicate_ids=(), total_in_text=True):
    """Return (decision, reasoning). The first matching rule wins.

    Order: cases the policy always sends to a person, unreliable readings, clear violations,
    open questions, approval.
    """
    limits = {name: money(value) for name, value in policy["limits"].items()}
    tolerance = money(policy["matching"]["amount_tolerance_eur"])
    items, total, claimed = facts["line_items"], money(facts["total"]), money(claimed)
    category, totals = main_category(facts), category_totals(facts)
    note = facts["purpose_note"].strip().rstrip(".") + "."

    # Always for a person (rules 9 and 10)
    if duplicate_ids:
        ids = ", ".join(duplicate_ids)
        return MANUAL_REVIEW, (f"The same document is also attached to claim {ids}. "
                               "Check which claim is valid and that it is paid only once.")
    if total < 0:
        return MANUAL_REVIEW, (f"This is a credit note for {total} EUR. Check which original "
                               "expense it refers to and that the refund is settled.")

    # The reading cannot be trusted or is not in EUR
    if facts["currency"].strip().upper() not in ("EUR", "€"):
        return MANUAL_REVIEW, (f"The document is in {facts['currency']} ({total}), so the amount "
                               "shown is the claimed one. Check the exchange rate and EUR amount.")
    items_sum = sum(totals.values())
    if abs(items_sum - total) > tolerance or not total_in_text:
        return MANUAL_REVIEW, (f"The total was read as {total} EUR but could not be confirmed "
                               f"(line items add up to {items_sum} EUR). Check the amounts on "
                               "the document.")

    # Clear violations
    alcohol = [item for item in items if item["is_alcohol"]]
    personal = [item for item in items if item["is_personal"]]
    if len(alcohol) == len(items):
        return REJECTED, f"The receipt contains only alcohol ({_names(alcohol)}), which is not reimbursed."
    if len(personal) == len(items):
        return REJECTED, (f"The purchase is a personal expense ({_names(personal)}), "
                          "which is not reimbursed.")
    nights = sum(item["nights"] for item in items if item["category"] == "accommodation")
    if totals["accommodation"] and nights:
        per_night = money(totals["accommodation"] / nights)
        limit = limits["accommodation_per_night_eur"]
        if per_night > limit:
            return REJECTED, (f"Accommodation costs {per_night} EUR per night, over the limit of "
                              f"{limit} EUR per night.")
    client_name = facts["client_name"].strip() if facts["with_client"] else ""
    meal = totals["meal"]
    if facts["with_client"] and meal > limits["client_meal_eur"]:
        return REJECTED, (f"The client meal costs {meal} EUR, over the limit of "
                          f"{limits['client_meal_eur']} EUR.")
    if not facts["with_client"] and meal > limits["meal_eur"]:
        return REJECTED, (f"The meal costs {meal} EUR, over the limit of {limits['meal_eur']} EUR "
                          "for a meal without a client.")

    # Open questions
    if abs(claimed - total) > tolerance:
        return MANUAL_REVIEW, (f"The claim is for {claimed} EUR but the document shows {total} EUR. "
                               "Check with the employee whether the claim is wrong or a document "
                               "is missing.")
    if alcohol or personal:
        excluded = {id(item): item for item in alcohol + personal}.values()
        amount = sum(money(item["amount"]) for item in excluded)
        return MANUAL_REVIEW, (f"{amount} EUR is for items that are not reimbursed "
                               f"({_names(excluded)}). Check whether to reimburse the remaining "
                               f"{total - amount} EUR.")
    if facts["with_client"] and not client_name and meal > limits["meal_eur"]:
        return MANUAL_REVIEW, (f"The {meal} EUR meal is only allowed with a named client, and the "
                               "claim does not name one. Check who the client was.")
    if totals["accommodation"] and not nights:
        return MANUAL_REVIEW, ("The number of nights is not visible on the document. Check that the "
                               f"price is at most {limits['accommodation_per_night_eur']} EUR per night.")
    public = category == "transport" and facts["transport_kind"] == "public"
    if facts["purpose"] == "contradicted":
        return MANUAL_REVIEW, (f"The document does not fit the claim: {note} "
                               "Check with the employee what the expense was for.")
    if facts["purpose"] == "unclear" and not public:
        return MANUAL_REVIEW, (f"The business purpose is not clear: {note} "
                               "Check with the employee what was bought and why.")
    purchases = sum(totals[name] for name in PURCHASES)
    limit = limits["purchase_auto_approve_eur"]
    if purchases > limit:
        return MANUAL_REVIEW, (f"Equipment, software and services cost {purchases} EUR, over the "
                               f"{limit} EUR limit for automatic approval. Check that the purchase "
                               "was needed and agreed.")
    if category == "other" or (category == "transport"
                               and facts["transport_kind"] not in ("public", "taxi")):
        return MANUAL_REVIEW, (f"The policy has no specific rule for this expense ({_names(items)}). "
                               "Check whether it should be reimbursed.")

    # Everything passed
    if public:
        why = "Public transport is always approved"
    elif category == "transport":
        why = "The taxi ride was for business"
    elif category == "accommodation":
        why = (f"Accommodation costs {per_night} EUR per night, within the "
               f"{limits['accommodation_per_night_eur']} EUR limit")
    elif category == "meal" and client_name:
        why = (f"The meal with client {client_name} costs {meal} EUR, within the "
               f"{limits['client_meal_eur']} EUR limit")
    elif category == "meal":
        why = f"The meal costs {meal} EUR, within the {limits['meal_eur']} EUR limit"
    else:
        why = (f"The {category} purchase costs {total} EUR, within the {limit} EUR limit "
               "for automatic approval")
    return APPROVED, f"{why}, and the claimed amount matches the document."
