import tomllib
import unittest
from pathlib import Path

from expense_pipeline.rules import decide, main_category

POLICY = tomllib.loads((Path(__file__).parent.parent / "policy.toml").read_text(encoding="utf-8"))


def item(amount, category, **extra):
    return {"description": category, "amount": amount, "category": category,
            "is_alcohol": False, "is_personal": False, "nights": 0, **extra}


def facts(*items, **extra):
    return {"line_items": list(items), "total": sum(i["amount"] for i in items),
            "currency": "EUR", "transport_kind": "none", "with_client": False,
            "client_name": "", "purpose": "clear", "purpose_note": "Note.", **extra}


class RulesTest(unittest.TestCase):
    def check(self, expected, document, claimed=None, **kwargs):
        claimed = document["total"] if claimed is None else claimed
        decision, reason = decide(document, claimed, POLICY, **kwargs)
        self.assertEqual(decision, expected, reason)
        self.assertTrue(reason)

    def test_meal_limits(self):
        client = {"with_client": True, "client_name": "Beta"}
        self.check("APPROVED", facts(item(30, "meal")))
        self.check("REJECTED", facts(item(30.01, "meal")))
        self.check("APPROVED", facts(item(80, "meal"), **client))
        self.check("REJECTED", facts(item(80.01, "meal"), **client))
        self.check("MANUAL_REVIEW", facts(item(50, "meal"), with_client=True))

    def test_transport(self):
        self.check("APPROVED", facts(item(300, "transport"), transport_kind="public", purpose="unclear"))
        self.check("APPROVED", facts(item(14, "transport"), transport_kind="taxi"))
        self.check("MANUAL_REVIEW", facts(item(14, "transport"), transport_kind="taxi", purpose="unclear"))

    def test_accommodation_is_per_night(self):
        self.check("APPROVED", facts(item(240, "accommodation", nights=2)))
        self.check("REJECTED", facts(item(240.02, "accommodation", nights=2)))
        self.check("APPROVED", facts(item(110, "accommodation", nights=1), item(20, "meal"),
                                     item(10, "transport"), transport_kind="other_transport"))

    def test_purchase_limit_is_inclusive(self):
        self.check("APPROVED", facts(item(200, "equipment")))
        self.check("MANUAL_REVIEW", facts(item(200.01, "services")))

    def test_alcohol_and_personal(self):
        self.check("REJECTED", facts(item(10, "meal", is_alcohol=True)))
        self.check("MANUAL_REVIEW", facts(item(10, "meal"), item(4, "meal", is_alcohol=True)))
        self.check("REJECTED", facts(item(60, "equipment", is_personal=True)))

    def test_always_manual_review(self):
        self.check("MANUAL_REVIEW", facts(item(-20, "equipment")))
        self.check("MANUAL_REVIEW", facts(item(10, "meal")), duplicate_ids=["7"])
        self.check("MANUAL_REVIEW", facts(item(10, "meal")), claimed=30)
        self.check("MANUAL_REVIEW", facts(item(10, "meal"), currency="USD"))
        self.check("MANUAL_REVIEW", facts(item(10, "meal")), total_in_text=False)
        self.check("MANUAL_REVIEW", facts(item(10, "meal"), total=12))

    def test_main_category_has_largest_total(self):
        self.assertEqual("software", main_category(
            facts(item(50, "equipment"), item(30, "software"), item(30, "software"))))


if __name__ == "__main__":
    unittest.main()
