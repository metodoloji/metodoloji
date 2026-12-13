#!/usr/bin/env python3
"""A plan-hash refusal names the commit that moved the plan, not a phantom amendment (E-288).

    python3 scripts/bench/bench_plan_drift_diagnosis.py --samples docs/experiments/E-288/raw/samples.jsonl
    python3 scripts/bench/bench_plan_drift_diagnosis.py --broken   # rule-7 control

`verify` refuses a record whose recorded `Final Plan Hash` no longer re-derives
from its own text, and that refusal is right: an approval authorises the plan it
was signed for. What it printed was not: "the plan (amendments) changed after
approval" — a cause it never checked. On 68 live records of this project the
cause is a tree-wide rename commit (`814d655`) that rewrote the `Planned Files`
lines; none of them made an amendment, and an operator following the message
hunts for one that never existed.

The hash binds four components and cannot say which moved, so the message names
the ones it verifies and — with `diagnose=True`, which the CLI's `--verify`
sets — asks the repository the question the operator would: `git log -S<line>`
for the record's CURRENT `Planned Files` line, which returns the one commit whose
change altered that line. Measured on this tree 2026-12-13: all 68 plan-hash
refusals name `814d655 (2026-12-04, Retire the old name and the five records that
carried it)`.

The diagnosis never changes a verdict. `diagnose` is off by default because it
costs a subprocess per failing record and the write path / corpus pass read only
the verdict: the corpus pass stayed at 0.93s while `--verify E-004` alone pays
~0.25s for its one answer.

Closed set — eight probes:

  1. a rename commit after approval is NAMED as the writer of the plan line
  2. the named commit is the line's writer, not the file's last-touching commit
  3. `diagnose=False` prints the fact-only refusal (no git call, same rc)
  4. the verdict is identical with and without diagnosis on every record
  5. a genuine, untouched record still verifies (the clause is not invented)
  6. a directory that is not a repository yields the fact-only refusal, rc 1
  7. `plan_divergence_reason` stays callable with its old three arguments
  8. the writer lookup never raises — an unreadable path answers ''

The fixture is a throwaway git project the driver builds and signs with a
hermetic test key. `--broken` runs the same driver against `CONTROL_BASE`, whose
`plan_divergence_reason` has no writer argument: probes 1, 3 and 7 fail there.

Deterministic, offline, stdlib + git only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "plan_drift_named_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "91a24a1"

TEST_KEY = "plan-drift-diagnosis-key"
CLAIM = "fixture_metric >= 0.9"

PROBE_NAMES = (
    "a rename commit after approval is named as the plan line's writer",
    "the named commit is the line's writer, not the file's last commit",
    "diagnose=False prints the fact-only refusal with the same rc",
    "the verdict is identical with and without diagnosis",
    "a genuine, untouched record still verifies",
    "a non-repository answers with the fact-only refusal",
    "plan_divergence_reason accepts its old three arguments",
    "the writer lookup never raises on an unreadable path",
)


def _git(root: pathlib.Path, *args: str) -> str:
    env = dict(os.environ, METODOLOJI_GATE_KEY=TEST_KEY,
               GIT_AUTHOR_NAME="bench", GIT_AUTHOR_EMAIL="b@x.invalid",
               GIT_COMMITTER_NAME="bench", GIT_COMMITTER_EMAIL="b@x.invalid")
    out = subprocess.run(["git", "-C", str(root), *args], check=True,
                         capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, env=env)
    return out.stdout.strip()


def _record_text(did: str, plan_files: str, token: str,
                 plan_hash: str = "HASH") -> str:
    return (
        f"## Experiment: {did} — fixture\n"
        "- **Status:** completed\n"
        "- **Theory:** hermetic plan-drift fixture\n"
        f'- **Hypothesis:** H-001: "{CLAIM}"\n'
        f"- **Measurement Metrics:** {CLAIM}\n"
        "- **Experiment Design:** test fixture\n"
        "- **Code Scope:** src/**\n"
        "- **Measurement Command:** run fixture\n"
        "- **Raw Results:** measured=1.0; n=40\n"
        "- **Uncertainty:** none (adequate)\n"
        "- **Metric:** consistent\n"
        "- **Measurement Command:** run fixture\n"
        "\n## Implementation Plan (GRP)\n\n"
        f"- **Planned Files:** {plan_files}\n"
        "- **Planned Tests:** tests/test_fixture.py\n"
        "- **Known Gaps:** none\n"
        "- **Amendments:** none\n"
        f"- **Final Plan Hash:** {plan_hash}\n"
        "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n"
        f'- **Gate Evidence:** measured=1.0 claim="{CLAIM}" {token}\n'
        "- **Next Step:** Proceed to Code\n"
    )


def _signed(gate_mod, did: str, plan_files: str) -> str:
    """A record whose token binds the plan hash of the text it is written in.

    The `Final Plan Hash` field the gate writes on `--run` is part of the shape:
    without it `verify` has nothing to compare, and the refusal becomes
    UNVERIFIABLE instead of a plan divergence.
    """
    unsigned = _record_text(did, plan_files, "TOKEN")
    plan_hash = gate_mod._plan.final_plan_hash(unsigned)
    tok = gate_mod.gate_token(CLAIM, 1.0, did, TEST_KEY.encode("utf-8"),
                              "run fixture", "src/**", plan_hash)
    return _record_text(did, plan_files, tok, plan_hash)


def _build(root: pathlib.Path, gate_mod) -> dict:
    for sub in ("src", "tests", "docs/experiments"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "src" / "app.py").write_text("# baseline\n", encoding="utf-8")
    (root / "tests" / "test_fixture.py").write_text("# t\n", encoding="utf-8")
    rec = root / "docs" / "experiments" / "E-001.md"
    # The plan the approval is signed for — the OLD path.
    rec.write_text(_signed(gate_mod, "E-001", "src/app.py, tests/test_fixture.py"),
                   encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "approve E-001")
    approved = _git(root, "rev-parse", "--short", "HEAD")

    # A tree-wide rename rewrites the plan-bound line, exactly the shape that
    # produced this project's 68 refusals.
    rec.write_text(rec.read_text(encoding="utf-8").replace("src/app.py", "lib/app.py"),
                   encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "rename src to lib")
    rename = _git(root, "rev-parse", "--short", "HEAD")

    # A later commit touches the FILE but not the plan line: the pickup must
    # still name the rename, not the newest commit that touched the record.
    rec.write_text(rec.read_text(encoding="utf-8") + "\n- **Note:** an unrelated edit\n",
                   encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "note: unrelated edit")
    note = _git(root, "rev-parse", "--short", "HEAD")

    # A second, untouched record that must still verify.
    genuine = root / "docs" / "experiments" / "E-002.md"
    genuine.write_text(_signed(gate_mod, "E-002", "src/app.py"), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "add E-002")
    return {"record": rec, "rename": rename, "note": note, "approved": approved,
            "genuine": genuine}


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    gate_scripts = root / "skills" / "research-experiment" / "scripts"
    if not (gate_scripts / "run_experiment.py").is_file():
        raise RuntimeError(f"no gate module under {gate_scripts}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    sys.modules.pop("run_experiment", None)
    for path in (str(engine), str(gate_scripts)):
        if path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
    import run_experiment as gate_mod  # noqa: PLC0415 — the tree under test
    return gate_mod


def _capture(gate_mod, path, **kwargs):
    """verify()'s (rc, message); a tree without `diagnose` simply has no clause."""
    out = io.StringIO()
    err = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = gate_mod.verify(str(path), **kwargs)
        except TypeError:
            rc = gate_mod.verify(str(path))
    return rc, (out.getvalue() or err.getvalue()).strip()


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        gate_mod = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's gate: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    os.environ["METODOLOJI_GATE_KEY"] = TEST_KEY
    with tempfile.TemporaryDirectory(prefix="plan-drift-") as td:
        fixture = _build(pathlib.Path(td) / "project", gate_mod)
        rec = fixture["record"]

        rc_diag, msg_diag = _capture(gate_mod, rec, diagnose=True)
        rc_plain, msg_plain = _capture(gate_mod, rec)
        rc_genuine, msg_genuine = _capture(gate_mod, fixture["genuine"],
                                           diagnose=True)

        add(PROBE_NAMES[0],
            fixture["rename"] in msg_diag and rc_diag == 1,
            f"rc={rc_diag} names {fixture['rename']}={fixture['rename'] in msg_diag}")

        add(PROBE_NAMES[1],
            fixture["note"] not in msg_diag and fixture["rename"] in msg_diag,
            f"named rename={fixture['rename'] in msg_diag} "
            f"named newer-file-commit={fixture['note'] in msg_diag}")

        add(PROBE_NAMES[2],
            "Version control names" not in msg_plain and rc_plain == rc_diag,
            f"rc={rc_plain} clause_absent={'Version control names' not in msg_plain}")

        same = (rc_plain == rc_diag
                and msg_plain.split(" Compare")[0].split(" Version control")[0]
                == msg_diag.split(" Compare")[0].split(" Version control")[0])
        add(PROBE_NAMES[3], same, f"rc {rc_plain}/{rc_diag} same_core={same}")

        add(PROBE_NAMES[4], rc_genuine == 0 and "VERIFIED" in msg_genuine,
            f"rc={rc_genuine} {msg_genuine[:60]}")

        bare = pathlib.Path(td) / "bare"
        (bare / "docs" / "experiments").mkdir(parents=True)
        copy = bare / "docs" / "experiments" / "E-001.md"
        copy.write_text(rec.read_text(encoding="utf-8"), encoding="utf-8")
        rc_bare, msg_bare = _capture(gate_mod, copy, diagnose=True)
        add(PROBE_NAMES[5],
            rc_bare == 1 and "Version control names" not in msg_bare,
            f"rc={rc_bare} clause_absent={'Version control names' not in msg_bare}")

        try:
            reason = gate_mod._plan.plan_divergence_reason(
                rec.read_text(encoding="utf-8"), "a" * 64, "b" * 64)
            ok7 = "Compare those lines" in reason
        except TypeError as exc:
            ok7, reason = False, f"TypeError: {exc}"
        add(PROBE_NAMES[6], ok7, reason[-60:])

        try:
            value = gate_mod.plan_line_rewriter(str(bare / "does-not-exist.md"))
            ok8 = value == ""
        except Exception as exc:  # noqa: BLE001 — the probe IS "never raises"
            ok8, value = False, f"{type(exc).__name__}: {exc}"
        add(PROBE_NAMES[7], ok8, f"answer={value!r}")
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: run the probes against CONTROL_BASE")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()

    temp = None
    if args.broken:
        temp = tempfile.mkdtemp(prefix="plan-drift-base-")
        try:
            root = _base_tree(pathlib.Path(temp))
        except RuntimeError as exc:
            print(f"control unavailable: {exc}")
            shutil.rmtree(temp, ignore_errors=True)
            return 0
    else:
        root = ROOT
    try:
        results = _probes(root)
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)

    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"plan_drift_named_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
