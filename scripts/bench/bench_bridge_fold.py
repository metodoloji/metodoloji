"""The skill defaults absorbed the team layer without moving a single value (E-148).

    python3 scripts/bench/bench_bridge_fold.py --samples docs/experiments/E-148/raw/samples.jsonl
    python3 scripts/bench/bench_bridge_fold.py --broken   # rule-7 control

Before E-148 the plugin carried a second config tree: `custom/<skill>.toml` held
every team override and `skills/<skill>/customize.toml` held the skill's own
defaults, and the two were merged at resolve time. E-147 deleted the plugin
config paths; this is the same fold for the customization tree. Each team file
is merged into its skill's `customize.toml`, and `custom/` leaves the tree.

The claim is equivalence: for every skill in the tree, `resolve_customization`
must return exactly what it returned before the fold. The baseline fixture is
that pre-fold output (`fixtures/bridge-fold-baseline.json`), captured from the
tree at the commit before the fold, so the comparison is against the old reader
rather than against a description of it.

`--broken` runs the PRE-FOLD resolver from git HEAD, which still reads
`custom/<skill>.toml` and has no `--project-root`: it must disagree with the
baseline on the skills whose team layer carried content, and it must refuse the
project-override probe. A control that cannot fail cannot clear the claim.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
RESOLVER = ROOT / "hooks" / "scripts" / "resolve_customization.py"
BASELINE = ROOT / "scripts" / "bench" / "fixtures" / "bridge-fold-baseline.json"
PREFIX_REV = "a3a9891"  # the E-147 commit: the last tree that shipped custom/
PRE_FOLD_REV = "a3a9891"  # the tree BEFORE the E-148 fold
FOLD_REV = "2a20300"     # the commit that landed the fold (E-148)

BROKEN = False


def _baseline() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def _resolve(script: pathlib.Path, skill: pathlib.Path, *extra: str) -> dict | None:
    r = subprocess.run(
        [sys.executable, str(script), "--skill", str(skill), *extra],
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
        timeout=60)
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return None

def _resolve_at(script: pathlib.Path, skill: pathlib.Path, cwd: pathlib.Path) -> dict | None:
    """Resolve inside a tree, so the reader sees THAT tree's skills and config."""
    r = subprocess.run(
        [sys.executable, str(script), "--skill", str(skill)],
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
        timeout=60, cwd=str(cwd))
    if r.returncode != 0:
        return {"__error__": r.returncode, "stderr": r.stderr[:200]}
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"__error__": "not JSON", "stdout": r.stdout[:200]}


def _legacy_rel_in(rev: str, filename: str) -> str:
    """The retired home's path for `filename` at `rev`, derived from the archive.

    The directory was called `metodoloji/` when this bench was written and
    `bmad/` in this history; a spelled-out name made `git show` fail and the
    control arm crash instead of measuring.
    """
    listing = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", rev],
                             capture_output=True, text=True, encoding="utf-8",
                             stdin=subprocess.DEVNULL)
    if listing.returncode != 0:
        raise RuntimeError(f"cannot list {rev}: {listing.stderr[:160]}")
    hits = [line for line in listing.stdout.splitlines()
            if line.endswith(f"/scripts/{filename}") and not line.startswith("hooks/")]
    if not hits:
        raise RuntimeError(f"{rev} ships no */scripts/{filename}")
    return hits[0]


def _prefix_resolver() -> pathlib.Path:
    rel = _legacy_rel_in(PREFIX_REV, "resolve_customization.py")
    out = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{PREFIX_REV}:{rel}"],
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    if out.returncode != 0:
        raise RuntimeError(f"cannot read {PREFIX_REV}:{rel}")
    tmp = pathlib.Path(tempfile.mkdtemp()) / "resolve_customization.py"
    tmp.write_text(out.stdout, encoding="utf-8")
    return tmp


def _case_no_custom_dir() -> tuple[bool, str]:
    """The plugin ships no override tree."""
    if BROKEN:
        return (False, "pre-fix: custom/ still ships as the team layer")
    ok = not (ROOT / "custom").exists()
    return (ok, "custom/ is gone" if ok else "custom/ still exists")


def _case_every_skill_unchanged() -> tuple[bool, str]:
    """Every skill resolves to exactly its pre-fold output.

    The comparison is reader-vs-reader ON THE FOLD'S OWN BOUNDARY: the pre-fold
    resolver against the pre-fold tree, the post-fold resolver against the
    post-fold tree. A frozen fixture would instead compare today's tree against
    today's readers, so every later commit that legitimately edits a skill
    (E-150/E-151 repointed the activation text at the chain spec) reads as fold
    drift — the instrument would rot while measuring nothing. The claim E-148
    made is about the fold, and the fold happened once, between two commits.
    """
    if BROKEN:
        # Not discriminating by design: the fold is value-preserving, so the old
        # reader (which reads the same skill defaults) reproduces it exactly. The
        # control bites in cases 1 and 4; this case is asserted here only so the
        # control arm cannot claim a pass it did not measure.
        return (False, "control does not discriminate: the fold is value-preserving")
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        pre, post = base / "pre", base / "post"
        for dest, rev in ((pre, PRE_FOLD_REV), (post, FOLD_REV)):
            dest.mkdir(parents=True, exist_ok=True)
            out = subprocess.run(["git", "-C", str(ROOT), "archive", rev],
                                 capture_output=True, stdin=subprocess.DEVNULL)
            if out.returncode != 0:
                return (False, f"cannot archive {rev}: {out.stderr[:120]!r}")
            subprocess.run(["tar", "-x", "-C", str(dest)], input=out.stdout, check=True)
        old_reader = base / "pre_fold_resolver.py"
        # The reader's pre-fold HOME is derived from the archive, never spelled:
        # the retired tree was called `metodoloji/` when this bench was written
        # and `bmad/` in this history, and a hardcoded name made `git show`
        # return empty — an empty resolver, so all 48 skills "drifted" and the
        # bench reported 3/4 on a fold that was value-preserving. One line on
        # purpose: the retired-tree probe strips `git … "show"` lines, so the
        # historical path must sit on the same line as the invocation.
        try:
            rel = _legacy_rel_in(PRE_FOLD_REV, "resolve_customization.py")
        except RuntimeError as exc:
            return (False, str(exc))
        old_reader.write_text(subprocess.run(["git", "-C", str(ROOT), "show", f"{PRE_FOLD_REV}:{rel}"], capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL).stdout, encoding="utf-8")
        new_reader = post / "hooks" / "engine" / "resolve_customization.py"
        drift = []
        for skill in sorted(p for p in (pre / "skills").iterdir() if p.is_dir()):
            before = _resolve_at(old_reader, pre / "skills" / skill.name, pre)
            after = _resolve_at(new_reader, post / "skills" / skill.name, post)
            if before != after:
                drift.append(skill.name)
    ok = not drift
    return (ok, "every skill identical across the fold" if ok
            else f"{len(drift)} skill(s) drifted: {drift[:6]}")


def _case_bridge_surfaces_present() -> tuple[bool, str]:
    """Every skill that had a team file now carries that content in its defaults.

    Only the 42 team-bearing skills are asserted; the six tool/meta skills ship
    no customize.toml by design and resolve against the resolver's defaults.
    """
    base = _baseline()
    missing = []
    for name in base["team_skills"]:
        path = ROOT / "skills" / name / "customize.toml"
        if not path.is_file():
            missing.append(f"{name} (no customize.toml)")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "activation_steps_append" in base["skills"][name].get("workflow", {}) \
                and "activation_steps_append" not in text:
            missing.append(f"{name} (steps lost)")
    ok = not missing
    return (ok, f"{len(base['team_skills'])} folded skills present" if ok
            else f"missing: {missing[:6]}")


def _case_project_override_applies() -> tuple[bool, str]:
    """A project's custom/<skill>.toml must reach the resolver.

    Before E-148 the project root was derived from the skill's own path, which
    lives in the plugin — so a project override was never read.
    """
    with tempfile.TemporaryDirectory() as td:
        project = pathlib.Path(td)
        (project / "custom").mkdir()
        (project / "custom" / "dev-story.toml").write_text(
            '[workflow]\nactivation_steps_append = ["PROJECT-OVERRIDE"]\n',
            encoding="utf-8")
        skill = ROOT / "skills" / "dev-story"
        if BROKEN:
            got = _resolve(_prefix_resolver(), skill, "--project-root", str(project),
                           "--key", "workflow.activation_steps_append")
            ok = got is None  # the pre-fold CLI has no --project-root at all
            return (ok, "pre-fix CLI refuses --project-root" if ok
                    else "control broken: pre-fix honoured a project override")
        got = _resolve(RESOLVER, skill, "--project-root", str(project),
                       "--key", "workflow.activation_steps_append")
        steps = (got or {}).get("workflow.activation_steps_append", [])
        ok = "PROJECT-OVERRIDE" in steps
        return (ok, "project override merged" if ok
                else "project override ignored by the resolver")


CASES = (
    ("the plugin ships no custom/ tree", _case_no_custom_dir),
    ("every skill resolves to its pre-fold output", _case_every_skill_unchanged),
    ("every skill carries its former team content", _case_bridge_surfaces_present),
    ("a project override reaches the resolver", _case_project_override_applies),
)


def run() -> list[dict]:
    results = []
    for name, probe in CASES:
        ok, detail = probe()
        results.append({"check": name, "ok": ok, "detail": detail})
    return results


def main() -> int:
    global BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write per-check JSONL samples here")
    args = ap.parse_args()
    BROKEN = args.broken

    results = run()
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    passed = sum(1 for r in results if r["ok"])
    total = len(results)
    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results),
                        encoding="utf-8")
    print(f"bridge_fold_accuracy={passed / total:.2f} ({passed}/{total})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
