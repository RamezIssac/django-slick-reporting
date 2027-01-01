# Contributing

Open a pull request as a draft and mark it ready for review when it is finished: the checks start then.

## Mutation testing

Pull requests to `develop` or `master` run `.github/workflows/mutation.yml`. It runs
[mutmut](https://github.com/boxed/mutmut) (pinned in `tests/requirements-mutation.txt`) on the `slick_reporting/`
lines the PR changed and measures their coverage (the suite under coverage.py, through pytest-django). It posts the
mutant counts, the changed-lines coverage, up to 40 survivors (`file:line`, original and mutant) and the changed lines
no test runs to the job summary and a PR comment. A PR that changes no `slick_reporting/*.py` gets a "nothing to
mutate" report, and a change that yields no mutants (a docstring edit) gets a one-line "no mutants" report. It reports
only: survivors and uncovered lines do not fail the PR.

Run the same check locally from the repository root (Python 3.10+):

```bash
pip install -r tests/requirements-mutation.txt
python scripts/mutate_changed.py origin/develop   # BASE: the branch the PR targets
```

The report prints at the end and stays in `mutants/comment.md`. `mutmut browse` opens the results. The mutmut and
pytest settings live in `pyproject.toml`.

A survivor is either a missing test or an equivalent mutant (no test can tell it from the original). Mark an
equivalent mutant with a pragma comment on its line that says why:

```python
separator = ", "  # pragma: no mutate, display text, no behaviour reads it
```

Note: put a comma after `no mutate`, not a colon or a space, because mutmut reads a first word `block`, `start` or `end`
as a pragma mode.

## Public API surface

Pull requests to `develop` run `.github/workflows/api-surface.yml`. It loads `slick_reporting` at the PR's base and
head with griffe and lists the public names added, removed or changed: modules, classes, functions, methods and
module or class attributes, with their kind and signature or value. Public follows griffe: no leading underscore, not
imported, listed in `__all__` when the module defines it. Test and migrations modules and instance attributes are left
out. It reports only: it fails on tool errors, never on what it lists.

```bash
pip install "griffe==2.4.1"  # Python 3.11+
python scripts/api_surface.py "$(git merge-base origin/develop HEAD)" HEAD
```

## PR comments

Both reports go to the job summary and to one PR comment each, replaced on every push. The report job uploads
`comment.md` as the `pr-comment` artifact, and `.github/workflows/pr-comment.yml` (a `workflow_run` job, which also
works for fork PRs) posts it. The comment starts with a hidden marker that picks the comment to replace:
`<!-- mutation-report -->` for mutation testing, written by the script, and one naming the workflow for the API
surface. `workflow_run` jobs run from `develop`, so a change to `pr-comment.yml` takes effect once merged.
