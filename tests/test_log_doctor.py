"""Synthetic Python errors with no commands or network activity."""
from unittest import TestCase

from log_doctor import diagnose_log


class LogDoctorTests(TestCase):
    def test_zero_divisor_has_an_actionable_summary(self):
        log = ('Traceback (most recent call last):\n'
               '  File "fixture.py", line 4, in main\n'
               '    return count / total\n'
               'ZeroDivisionError: division by zero')
        diagnosis = diagnose_log(log)
        self.assertEqual(diagnosis.tracebacks[-1].exception_type, "ZeroDivisionError")
        finding, = diagnosis.findings
        self.assertEqual(finding.kind, "python_exception")
        self.assertIn("division by zero", finding.summary)
        self.assertIn("Check the divisor", finding.summary)
        self.assertNotIn("fixture.py", finding.summary)

    def test_missing_file_names_the_target_and_last_frame(self):
        log = ('Traceback (most recent call last):\n'
               '  File "wrapper.py", line 2, in main\n'
               '  File "reports.py", line 9, in load\n'
               "FileNotFoundError: [Errno 2] No such file or directory: 'orders.csv'")
        finding, = diagnose_log(log).findings
        self.assertIn("'orders.csv'", finding.summary)
        self.assertIn("reports.py, line 9", finding.summary)
        self.assertIn("working directory", finding.summary)
        self.assertNotIn("wrapper.py", finding.summary)
        self.assertEqual(finding.commands, [])

    def test_an_unknown_python_exception_retains_the_general_summary(self):
        finding, = diagnose_log("IndexError: list index out of range").findings
        self.assertEqual(finding.summary, "Review the last Python exception and its frames.")
