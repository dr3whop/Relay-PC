"""The nozzle advisor only returns local baseline recommendations."""
from unittest import TestCase

from nozzle_advisor import recommend_slicer_settings


class NozzleAdvisorTests(TestCase):
    def test_shore_95a_names_use_the_existing_tpu_baseline(self):
        baseline = recommend_slicer_settings("TPU")
        for name in ("95A TPU", "TPU 95A", "Shore 95 A TPU", "TPU Shore 95A"):
            with self.subTest(name=name):
                self.assertEqual(recommend_slicer_settings(name), baseline)

    def test_other_grades_and_specialty_blends_remain_explicit(self):
        for name in ("TPU 85A", "TPU 95A HF", "95A"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Use PLA"):
                recommend_slicer_settings(name)
