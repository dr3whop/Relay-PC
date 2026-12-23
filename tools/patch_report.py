"""Run local simulations in temporary folders and produce a private Markdown test record."""
from collections import Counter
from datetime import datetime
import importlib.metadata
import io
import os
from pathlib import Path
import platform
import re
import sys
import unittest
from time import perf_counter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PACKAGES = ("uvicorn", "starlette", "openpyxl", "python-docx", "python-pptx", "pypdf", "reportlab", "lxml")


class Checks(unittest.TextTestResult):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.rows = []

    def stopTest(self, test):
        super().stopTest(test)
        outcomes = [(self.errors, "ERROR"), (self.failures, "FAIL"), (self.skipped, "SKIP"),
                    (self.expectedFailures, "EXPECTED FAILURE")]
        name = test.id().split(".")[-1]
        status = next((label for group, label in outcomes
                       if any(obj == test or getattr(obj, 'test_case', None) == test for obj, _ in group)), "PASS")
        if test in self.unexpectedSuccesses:
            status = "UNEXPECTED SUCCESS"
        self.rows.append((re.sub("[^A-Za-z0-9_]", "", name), status))


def version(pkg):
    try:
        return importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        return "missing"


def main():
    os.chdir(ROOT)
    start = datetime.now().astimezone()
    output = ROOT / "local-reports"
    if output.is_symlink() or output.resolve() != output:
        raise OSError("Choose an ordinary local folder for reports.")
    output.mkdir(exist_ok=True)
    print("Running Relay's simulated tests. No live model or app is needed.")
    suite = unittest.defaultTestLoader.loadTestsFromName("test_relay")
    before = perf_counter()
    runner = unittest.TextTestRunner(stream=io.StringIO(), resultclass=Checks)
    result = runner.run(suite)
    elapsed = perf_counter() - before
    counts = Counter(state for _, state in result.rows)
    passed = counts["PASS"]
    ok = result.wasSuccessful() and passed == result.testsRun and passed >= 11
    summary = f'{"PASS" if ok else "REVIEW"} | {passed}/{result.testsRun} tests passed'
    print(summary)
    for name, state in result.rows:
        if state != "PASS":
            print(state, name)
    if result.testsRun < 11:
        print("The original suite has 11 tests. Check for missing tests or dependencies.")
    if not ok:
        print("For details run .venv\\Scripts\\python.exe -m unittest -v test_relay locally.")
    lines = [
        "# Relay | Local test and patch report", "",
        f"**{summary}**  ", f"Run on {start.isoformat(timespec='seconds')}  ",
        f"{platform.system()} / Python {platform.python_version()} / {elapsed:.2f} seconds", "",
        "This result covers simulated app checks only. Windows, model quality and GPU speed require separate checks.",
        "Use this private copy for measurements. Put only a reviewed summary in the changelog.", "",
        "## Offline checks", "", "| Test | Result |", "| --- | --- |",
        *[f"| {name} | {state} |" for name, state in result.rows],
        "", "## Package versions", "", ", ".join(f"{n} {version(n)}" for n in PACKAGES), "",
        "## Fill in for this change", "",
        "- Previous version and proposed version or short commit ID",
        "- What changed and why",
        "- Known issue or regression",
        "- How to undo it and which backup was checked",
        "- Decision and next step", "",
        "## Live checks still to run", "",
        "- [ ] Windows starts Relay, chat works and a declined action stays cancelled.",
        "- [ ] Image test in LM Studio. Record correct facts and any guesses.",
        "- [ ] If applicable, test phone access or a render separately.", "",
        "| Measurement | Before | After |", "| --- | --- | --- |",
        "| LM Studio version and model file | | |", "| Context length and GPU offload | | |",
        "| Cold seconds to final answer | | |", "| Median seconds of 3 warm runs | | |",
        "| Peak dedicated GPU memory in GB | | |", "| Screenshot facts and missing information | | |",
        "| Any errors or extra model switches | | |", "",
        "Keep this record private. Omit tokens, machine names, personal prompts, file paths and screenshots.", ""
    ]
    report = output / f"Relay-{start:%Y%m%d-%H%M%S-%f}.md"
    with report.open("x", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    print("Saved in", report.relative_to(ROOT))
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError:
        print("Unable to run or write the report. Check the folder, available space and write permission.")
        sys.exit(2)
