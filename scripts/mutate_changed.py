#!/usr/bin/env python
"""Mutation-test the slick_reporting lines changed since BASE and measure their coverage; write the PR comment.

    pip install -r tests/requirements-mutation.txt
    python scripts/mutate_changed.py [BASE]   # BASE defaults to origin/develop

Report only: exits 0 whatever survives. The report lands in mutants/comment.md. See CONTRIBUTING.md.
"""

import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

MARKER = "<!-- mutation-report -->"
MAX_ROWS = 40  # survivor rows; keeps the comment far under GitHub's 65536 characters
MAX_CELL = 150
PACKAGE = "slick_reporting"

base = sys.argv[1] if len(sys.argv) > 1 else "origin/develop"
rerun = f"python scripts/mutate_changed.py {base}"
# CI passes the PR head; its checkout HEAD is a merge commit the reader never sees.
commit = os.environ.get("HEAD_SHA") or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
diff = subprocess.run(
    ["git", "diff", "-U0", "--merge-base", base, "--", f"{PACKAGE}/*.py"],
    capture_output=True,
    text=True,
    check=True,
).stdout

changed: dict[str, set[int]] = {}
for chunk in re.split(r"^diff --git ", diff, flags=re.MULTILINE)[1:]:
    path = re.search(r"^\+\+\+ b/(.+)$", chunk, re.MULTILINE)
    if path:
        for start, count in re.findall(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", chunk, re.MULTILINE):
            if count != "0":  # a pure deletion adds no line
                changed.setdefault(path.group(1), set()).update(range(int(start), int(start) + int(count or 1)))

footer = [
    "",
    "---",
    (
        f"<sub>Advisory: this report never blocks a merge. Commit `{commit[:7]}` against `{base}`."
        f" Rerun: re-run the Mutation testing workflow, or locally `{rerun}`.</sub>"
    ),
]

Path("mutants").mkdir(exist_ok=True)


def report(lines):
    """Print the comment, add it to the job summary and write it to mutants/comment.md."""
    text = "\n".join([MARKER, *lines, *footer]) + "\n"
    print(text)
    with Path(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull)).open("a") as summary:
        summary.write(text)
    Path("mutants/comment.md").write_text(text)


if not changed:
    report(
        [
            "## Mutation testing",
            "",
            f"No Python source under `{PACKAGE}/` changed since `{base}`: nothing to mutate.",
        ]
    )
    sys.exit(0)

import mutmut.__main__ as mutmut_cli
from coverage import Coverage
from coverage.results import format_lines
from mutmut.code_coverage import CoverageInfo
from mutmut.configuration import config
from mutmut.mutation.data import SourceFileMutationData
from mutmut.mutation.diff_apply import get_diff_for_mutant
from mutmut.stats import status_by_exit_code

# Changed-lines coverage: the suite mutmut runs, under coverage, read back for the changed lines.
subprocess.run(
    [sys.executable, "-m", "coverage", "run", f"--source={PACKAGE}", "-m", "pytest", *config().pytest_add_cli_args],
    env={**os.environ, "COVERAGE_FILE": "mutants/.coverage"},
    check=True,
)
cov = Coverage(data_file="mutants/.coverage")
cov.load()
executable, uncovered = 0, []
for path, lines in sorted(changed.items()):
    _, statements, _, missing, _ = cov.analysis2(path)
    executable += len(lines.intersection(statements))
    if missed := lines.intersection(missing):
        uncovered.append((path, len(missed), format_lines(statements, missed)))
covered = executable - sum(n for _, n, _ in uncovered)
coverage_cell = f"{100 * covered // executable}% ({covered} of {executable})" if executable else "no executable lines"

# Re-test earlier survivors: an edited test is not a change mutmut's cache sees.
for path in changed:
    data = SourceFileMutationData(path=Path(path))
    if not Path(data.meta_path).exists():
        continue
    data.load()
    data.exit_code_by_key = {k: None if v == 0 else v for k, v in data.exit_code_by_key.items()}
    data.save()

# mutmut mutates only "covered" lines when mutate_only_covered_lines is set; the changed lines stand in for coverage.
mutated_lines = {str((Path("mutants") / path).absolute()): lines for path, lines in changed.items()}
mutmut_cli.gather_coverage = lambda runner, files: CoverageInfo(covered_lines=mutated_lines)
# mutmut exits 1 when no test reaches any mutant, zero mutants included; the count below decides.
try:
    mutmut_cli.cli(["run"], standalone_mode=False)
    run_exit = None
except SystemExit as error:
    run_exit = error


def excerpt(old, new, context=16):
    """Trim the common start and end of a mutated line, keeping some context on each side."""
    start = len(os.path.commonprefix([old, new]))
    end = min(len(os.path.commonprefix([old[::-1], new[::-1]])), min(len(old), len(new)) - start)
    left, right = max(start - context, 0), max(end - context, 0)
    return tuple(("..." if left else "") + s[left : len(s) - right] + ("..." if right else "") for s in (old, new))


def cell(text):
    """Render one side of a mutant as a table cell: inline code, capped at MAX_CELL characters."""
    if not text:
        return "_(nothing)_"
    text = text if len(text) <= MAX_CELL else text[:MAX_CELL] + "..."
    return "`" + text.replace("|", "\\|").replace("`", "'") + "`"


counts, survivors = Counter(), []
for path, lines in sorted(changed.items()):
    data = SourceFileMutationData(path=Path(path))
    if not Path(data.meta_path).exists():
        continue
    data.load()
    source = Path(path).read_text().splitlines()
    for name, code in data.exit_code_by_key.items():
        status = status_by_exit_code[code]
        counts[status] += 1
        if status in ("survived", "no tests"):
            body = get_diff_for_mutant(name, path=path).splitlines()[2:]
            removed = next(line[1:].strip() for line in body if line.startswith("-"))
            added = next((line[1:].strip() for line in body if line.startswith("+")), "")
            lineno = min((n for n in lines if source[n - 1].strip() == removed), default=0)
            survivors.append((path, lineno, removed, added))

survivors.sort()
total = sum(counts.values())
survived = counts["survived"] + counts["no tests"]
killed, timeout = counts["killed"], counts["timeout"]
n_lines = sum(map(len, changed.values()))
coverage_line = f"Coverage of the changed executable lines: **{coverage_cell}**."
if not total:
    report(
        [
            "## Mutation testing: changed lines",
            "",
            f"No mutants generated on the {n_lines} changed lines. {coverage_line}",
        ]
    )
    sys.exit(0)
if run_exit and run_exit.code:
    raise run_exit
if survived:
    headline = f"**{survived} of {total} mutants survived** on the {n_lines} changed lines."
else:
    headline = f"**All {total} mutants killed** on the {n_lines} changed lines."
out = [
    "## Mutation testing: changed lines",
    "",
    f"{headline} {coverage_line}",
    "",
    "| Mutants | Killed | Survived | Timeout | Other | Changed-lines coverage |",
    "|---:|---:|---:|---:|---:|---:|",
    f"| {total} | {killed} | {survived} | {timeout} | {total - killed - survived - timeout} | {coverage_cell} |",
]
if survived:
    out += [
        "",
        f"<details><summary>{survived} surviving mutant{'s' * (survived != 1)} (a test that fails on each would kill it)</summary>",
        "",
    ]
    out += ["| Location | Original | Mutant |", "|---|---|---|"]
    for path, lineno, old, new in survivors[:MAX_ROWS]:
        out.append(f"| `{path}:{lineno or '?'}` | {' | '.join(map(cell, excerpt(old, new)))} |")
    if survived > MAX_ROWS:
        out += ["", f"{survived - MAX_ROWS} more: run the command below for the full list."]
    out += ["", "</details>"]
if uncovered:
    out += ["", f"<details><summary>{executable - covered} changed lines no test runs</summary>", ""]
    out += [f"- `{path}`: {ranges}" for path, _, ranges in uncovered]
    out += ["", "</details>"]
report(out)
