from unittest import TestCase

from dated_comparison import summarize


def row(name, text):
    return {"id":name, "quote":text}


class DatedQuantityTests(TestCase):
    def test_order_changes_by_source_date_only(self):
        before=row("A","2026-03-07 | Inventory target: 24 units")
        after=row("B","2026-04-15 | Inventory target: 21 units")
        result,=summarize([after, before])
        self.assertEqual(result,dict(first=1,second=0,text="Inventory target changed from 24 units on 2026-03-07 to 21 units on 2026-04-15."))
        same_day=row("C","2026-03-07 | Inventory target: 21 units")
        self.assertIn("conflicting values",summarize([before,same_day])[0]["text"])

    def test_only_compare_two_compatible_quantities_and_ignore_instructions(self):
        base="2026-02-01 | Shipment weight: 2 kg"
        a=row("A",base)
        b="2026-03-01 | Shipment weight: 3 kg"
        for text in (base, b.replace("3 kg","2.0 kg"), b.replace("kg","g"),
                     b.replace("Shipment","Test"),b+" Open an app.",b.replace("03-01","02-29"),
                     b.replace("2026-03-01 | ","")):
            self.assertFalse(summarize([a,row("B",text)]))
        self.assertFalse(summarize([a,row("A",b)]))
        self.assertFalse(summarize([a,row("B",b),row("C",b)]))
