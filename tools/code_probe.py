"""Run python -B -m tools.code_probe to check synthetic case 13 on Windows.

No command-line input, files, paths, model or externally supplied program.
"""
from code_worker import check_python


TOTAL = "print(sum(differences))"
LOOP = "total = 0\nfor value in differences:\n    total += value\nprint(total)"


def main():
    for program in (TOTAL, LOOP):
        for values, expected in (([12, 66, 12], "90"), ([], "0"), ([-4, 18, 23], "37")):
            if check_python(program, values) != expected:
                raise AssertionError("The isolated sum did not match the synthetic case.")
    for program in (
        "import os\nsum(differences)",
        "open('synthetic.txt')",
        "for n in differences:\n    value = open('synthetic.txt')\n0",
        "print(differences.__class__)",
        "while True:\n    pass\n0",
        "print(1)\nprint(2)",
        "print(2**60)",
    ):
        try:
            check_python(program, [])
        except ValueError as error:
            if "Use integer arithmetic" not in str(error):
                raise
        else:
            raise AssertionError("The checker allowed an unsupported program.")
    print("PASS: isolated sums 90, 0 and 37, including a loop. Seven unsupported programs rejected.")


if __name__ == "__main__":
    main()
