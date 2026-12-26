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
        for name in ("TPU 85A", "TPU 95A HF", "95A", "Tough PLA CF", "Tough PETG"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Use PLA"):
                recommend_slicer_settings(name)

    def test_tough_pla_uses_the_pla_baseline_with_the_requested_nozzle(self):
        baseline = recommend_slicer_settings("PLA", 0.6)
        for name in ("tough PLA", "PLA Tough", "tough-PLA", "PLA_Tough"):
            with self.subTest(name=name):
                self.assertEqual(recommend_slicer_settings(name, 0.6), baseline)
        self.assertEqual(baseline.settings.layer_height_mm, 0.28)
