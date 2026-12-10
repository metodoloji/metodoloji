#!/usr/bin/env python3
"""One work unit, one operative QR — the syncer and the gate must agree.

    python3 scripts/bench/bench_qr_unit_mirror.py --samples docs/experiments/E-273/raw/samples.jsonl
    python3 scripts/bench/bench_qr_unit_mirror.py --broken   # rule-7 control

A generated methodology record (`S-056`) and the native story it mirrors
(`S-055`) are ONE work unit (E-032). The chain gate has always resolved them
that way (`story_quality._unit_declaration_aliases`); `sync-story-qr.py`
resolved one file at a time by its own name, so wherever a QR declared the far
side of the mirror the two readers answered differently.

Measured on live cloud-mail 2026-12-10 (76 stories, gate resolved all 76):
the syncer disagreed with the gate on 8 rows — `S-055`/`S-057` were reported
`DANGLING … names docs/quality/QR-055.md` (a file neither story ever mentions)
while the gate answered `QR-038`/`QR-039` APPROVED, and six stale pointers
(`S-002` → `QR-004`, `S-009`..`S-012` → `QR-007`..`QR-010`, `S-021` →
`QR-018`) were never repaired because the operative record sat on the other
side of the mirror. After the fix: 0/76 disagreements.

Each probe asks BOTH readers about one throwaway project and compares their
answers — the syncer's row and `chain-gate.py --stage quality-review`.

`--broken` runs the same probes against HEAD's reconciler (the control must
score below the threshold).

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "qr_unit_mirror_agreement_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)
_GATE_QR_RE = re.compile(r"quality-review:\s*(QR-\d+\.md)\b")


def _load_sync(tree: pathlib.Path):
    spec = importlib.util.spec_from_file_location(
        "sync_story_qr_bench", tree / "scripts" / "sync-story-qr.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _gate_qr(root: pathlib.Path, slug: str) -> tuple[str, int]:
    """The gate's operative QR for one story — the fixed reader in every arm."""
    proc = subprocess.run(
        [sys.executable, str(ROOT / "hooks" / "scripts" / "chain-gate.py"),
         "--stage", "quality-review", "--slug", slug,
         "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)
    m = _GATE_QR_RE.search(proc.stdout)
    return (m.group(1) if m else ""), proc.returncode


def _check(root: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TREE / "scripts" / "sync-story-qr.py"),
         "--check", "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)


def _row(root: pathlib.Path, story: str) -> dict:
    rows = {r["story"]: r for r in _load_sync(TREE).compute_sync_rows(root)}
    return rows.get(story, {})


def _write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _mirror(root: pathlib.Path, qr_decl: str) -> None:
    """S-055 (native) ⇄ S-056 (its methodology record); the QR declares one side."""
    _write(root / "docs" / "development" / "stories" / "S-055.md",
           "# Story 5.1: SPF kayıtları\n\n- **Status:** done\n\n"
           "<!-- Methodology record: docs/development/stories/S-056.md -->\n\n"
           "## Definition of Done\n\n- [DoD-001] Kayıtlar çözülür\n")
    _write(root / "docs" / "development" / "stories" / "S-056.md",
           "# Methodology Record: S-056\n\n| Field | Value |\n|------|-------|\n"
           "| Date | 2026-12-08 |\n| Status | done |\n"
           "| Native Story | docs/development/stories/S-055.md |\n")
    _write(root / "docs" / "quality" / "QR-038.md",
           f"# Quality Record — QR-038\n\n- **Story:** {qr_decl}\n"
           "- **Status:** APPROVED\n\n"
           "## DoD Verification Results\n\n"
           "| DoD Item | Status | Evidence | Date |\n"
           "|----------|--------|----------|------|\n"
           "| DoD-001 | ✅ passed | `dig` çıktısı | 2026-12-08 |\n")


def _probe_native_sees_record(root: pathlib.Path) -> tuple[bool, str]:
    """The QR declares the RECORD; the NATIVE story's row must resolve it."""
    _mirror(root, "S-056")
    row = _row(root, "S-055.md")
    gate, gate_rc = _gate_qr(root, "S-055")
    ok = (row.get("qr") == "docs/quality/QR-038.md" and gate == "QR-038.md"
          and not row.get("dangling") and not row.get("unowned")
          and _check(root).returncode == 0)
    return ok, f"sync={row.get('qr')!r} gate={gate!r} rc={gate_rc}"


def _probe_record_sees_native(root: pathlib.Path) -> tuple[bool, str]:
    """The mirror image: the QR declares the NATIVE, the record's row answers."""
    _mirror(root, "S-055")
    row = _row(root, "S-056.md")
    gate, gate_rc = _gate_qr(root, "S-056")
    ok = (row.get("qr") == "docs/quality/QR-038.md" and gate == "QR-038.md"
          and _check(root).returncode == 0)
    return ok, f"sync={row.get('qr')!r} gate={gate!r} rc={gate_rc}"


def _probe_stale_pointer_is_a_repair(root: pathlib.Path) -> tuple[bool, str]:
    """A surviving pointer names the superseded review; the owner names the new one.

    Live shape (cloud-mail S-002): the story still points at QR-004 while the
    unit's operative review is QR-005 — the gate has always answered QR-005.
    """
    _write(root / "docs" / "development" / "stories" / "S-002.md",
           "# Story 1.2\n\n- **Status:** done\n\n"
           "- **QR Record Path:** docs/quality/QR-004.md\n\n"
           "<!-- Methodology record: docs/development/stories/S-008.md -->\n")
    _write(root / "docs" / "development" / "stories" / "S-008.md",
           "# Methodology Record: S-008\n\n| Field | Value |\n|------|-------|\n"
           "| Status | done |\n"
           "| Native Story | docs/development/stories/S-002.md |\n")
    _write(root / "docs" / "quality" / "QR-004.md",
           "# Quality Record: QR-004\n\n- **Story:** S-002\n"
           "- **Status:** APPROVED\n")
    _write(root / "docs" / "quality" / "QR-005.md",
           "# Quality Record: QR-005\n\n- **Story:** S-008\n"
           "- **Status:** APPROVED\n")
    row = _row(root, "S-002.md")
    gate, gate_rc = _gate_qr(root, "S-002")
    proc = _check(root)
    ok = (row.get("qr") == "docs/quality/QR-005.md" and gate == "QR-005.md"
          and row.get("repair") == "docs/quality/QR-005.md"
          and not row.get("dangling")
          and proc.returncode == 1 and "PATH REPAIR" in proc.stdout
          and "DANGLING" not in proc.stdout)
    return ok, (f"sync={row.get('qr')!r} repair={row.get('repair')!r} "
                f"gate={gate!r} rc={gate_rc}/{proc.returncode}")


def _probe_unowned_is_not_a_fabricated_path(root: pathlib.Path) -> tuple[bool, str]:
    """A story that names nothing gets its own verdict, not a guessed path.

    The old line said `names docs/quality/QR-055.md` about a story that never
    named it — a false statement about the record, pointing the reader at the
    wrong file to create.
    """
    _write(root / "docs" / "development" / "stories" / "S-055.md",
           "# Story 5.1\n\n- **Status:** done\n")
    row = _row(root, "S-055.md")
    proc = _check(root)
    ok = (row.get("unowned") == "docs/quality/QR-055.md"
          and row.get("dangling") == ""
          and proc.returncode == 1 and "UNOWNED" in proc.stdout
          and "DANGLING" not in proc.stdout)
    return ok, f"unowned={row.get('unowned')!r} rc={proc.returncode}"


def _probe_genuinely_dangling_is_still_reported(root: pathlib.Path) -> tuple[bool, str]:
    """Control: a DECLARED path that resolves to nothing must stay red."""
    _write(root / "docs" / "development" / "stories" / "S-055.md",
           "# Story 5.1\n\n- **Status:** done\n\n"
           "### QR Summary\n- **QR Record Path**: docs/quality/QR-055.md\n")
    row = _row(root, "S-055.md")
    proc = _check(root)
    ok = (row.get("dangling") == "docs/quality/QR-055.md"
          and row.get("qr") == "docs/quality/QR-055.md"
          and proc.returncode == 1 and "DANGLING" in proc.stdout)
    return ok, f"dangling={row.get('dangling')!r} rc={proc.returncode}"


PROBES = [
    ("the native story resolves the QR that declares its record",
     _probe_native_sees_record),
    ("the record resolves the QR that declares its native story",
     _probe_record_sees_native),
    ("a stale pointer becomes a repair to the operative review",
     _probe_stale_pointer_is_a_repair),
    ("a story that names nothing is UNOWNED, not a fabricated path",
     _probe_unowned_is_not_a_fabricated_path),
    ("a genuinely dangling declaration is still reported",
     _probe_genuinely_dangling_is_still_reported),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        with tempfile.TemporaryDirectory(prefix="qr-unit-mirror-") as td:
            root = pathlib.Path(td)
            try:
                ok, detail = probe(root)
            except Exception as exc:  # a crash is a failed probe, not an abort
                ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="qr-unit-mirror-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "scripts", "hooks"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        if subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                          capture_output=True).returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__))],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("qr_unit_mirror_agreement_rate="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]} "
              f"stderr={child.stderr[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe here")
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()
    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}, ensure_ascii=False) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"qr_unit_mirror_agreement_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
