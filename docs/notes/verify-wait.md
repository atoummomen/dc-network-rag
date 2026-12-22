# verify waits for convergence

Branch `fix/verify-wait`, from `phase/p0` (12e8019, the `p0-done` tag). No live-lab command was run. No sudo, no push, no tag.

## Problem

`scripts/verify.sh` ran its checks once, right after deploy. BGP and BFD had not converged yet, so it reported false failures. It now re-checks until everything passes or a deadline is reached.

## Commits

| Commit | Subject |
| --- | --- |
| 0e1e6bb | test(verify): verify waits for delayed convergence and exits 0 |
| 38b304b | fix(verify): poll checks every 5 s until pass or 120 s deadline |
| bc583cb | fix(verify): time the deadline in nanoseconds |
| d2e453a | test(verify): a link that never converges fails at the deadline |

## Design

- `checks()` holds the original check logic, unchanged. It runs once per round and sets `fails`.
- The main loop runs `checks` every `VERIFY_INTERVAL` (default 5 s).
  - All checks pass: print the full output and `VERIFY OK`, exit 0.
  - Deadline reached (`VERIFY_DEADLINE`, default 120 s): print only the `FAIL` lines, then `VERIFY FAILED: n check(s) after 120s`, exit 1.
- The two `VERIFY_*` variables exist so the tests can run in seconds. The defaults are the spec values.
- The deadline is measured with `date +%s%N`. The first version used `$SECONDS`, which counts whole seconds. The new test found that this could end the wait about 1 s early (2.8 s measured against a 3 s deadline). Commit bc583cb fixes it.

## Tests

`tests/test_verify.py` runs `scripts/verify.sh` with a fake `docker` on `PATH`. The fake reports every check as passing once `CONVERGE_AFTER` seconds have passed, or never when the value is -1. Real `jq` parses the output. The tests skip if `jq` is missing.

Step 1 (0e1e6bb) fails on the old script. Its run with the committed script (before the fix) gave:

```
1 failed in 0.44s
```

The test failed because the old script exited 1 at the first check, before convergence.

Step 3 (d2e453a) also caught the `$SECONDS` bug. Its failure before bc583cb:

```
AssertionError: 2.8001787980028894
assert 2.8001787980028894 >= 3
1 failed, 1 passed in 6.01s
```

Verbose run on the final branch:

```
tests/test_verify.py::test_verify_waits_for_convergence_then_passes PASSED [ 50%]
tests/test_verify.py::test_verify_fails_at_deadline_when_link_never_converges PASSED [100%]

============================== 2 passed in 7.35s ===============================
```

## Gates

Run on `fix/verify-wait` at d2e453a:

```
uv run ruff check .
All checks passed!
uv run ruff format --check .
9 files already formatted
uv run mypy
Success: no issues found in 5 source files
```

```
uv run pytest -q
.............                                                            [100%]
13 passed in 7.63s
```

`make gen` followed by `git diff --exit-code`: clean (`GEN_DIFF_CLEAN`). Generated files are unchanged, because no topology or template was touched.

## Not covered

- The live lab was not checked. The first real run of the poll loop against it is the next step, after the owner runs `make verify`.
- The stub checks only the pass and timeout paths. A partial failure that later clears is covered only by the logic, not by a test.
- `VERIFY_INTERVAL` and `VERIFY_DEADLINE` are read from the environment. Nothing else in the repo sets them.
