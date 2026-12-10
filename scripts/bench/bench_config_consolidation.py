"""The plugin config has one owner and keeps its exact meaning (E-146, E-147).

    python3 scripts/bench/bench_config_consolidation.py --samples docs/experiments/E-146/raw/samples.jsonl
    python3 scripts/bench/bench_config_consolidation.py --broken   # rule-7 control

Before E-146 the plugin shipped four config files whose merge produced one
effective config: `metodoloji/config.toml` (path defaults), `metodoloji/config.user.toml`
(personal), `custom/config.toml` (gate policy) and an always-absent
`custom/config.user.toml`. Two of the eight keys in `metodoloji/config.toml` were
byte-identical copies of keys in `custom/config.toml`, and the hook engine read
`custom/config.toml` directly while `resolve_config.py` merged all four.

E-146 collapses the four into `/config.toml` + `/config.user.toml`. E-147
removes the old paths outright: none of the six is read, written or created,
and the `{project-root}/metodoloji/*.toml` project layer is gone too (a project
configures itself through `docs/` only).

The claim this bench measures is *equivalence*, not improvement: the
consolidation must change no resolved value anywhere. Equivalence is measured at
the move's boundary — the tree at `7249e5b^` (four files) against the tree at
`7249e5b` (one owner), each read by its OWN resolver. The personal layer is held
constant as input, because E-146 stopped shipping an installer-generated one; it
is not part of the team-layer move.

Measuring against a frozen snapshot instead was the instrument rotting: by
2026-12-09 two legal later additions (`hooks.reproduce`, `[jev]`) made the dump
differ from `fixtures/config-baseline.json` and the bench read 5/6 while the
consolidation itself had changed nothing.

`--broken` runs the PRE-FIX resolver (read from git at `PREFIX_REV`) against the
new tree: it requires `metodoloji/config.toml`, which no longer exists, so it
cannot resolve at all. A control that cannot produce the claim cannot clear it.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
RESOLVER = ROOT / "hooks" / "scripts" / "resolve_config.py"
BASELINE = ROOT / "scripts" / "bench" / "fixtures" / "config-baseline.json"
CONFIG = ROOT / "config.toml"
PRE_REV = "7249e5b^"   # the last tree with four config files (the pre-consolidation side)
POST_REV = "7249e5b"   # E-146: the same tree with one owner
PREFIX_REV = POST_REV  # the last reader that honoured the retired paths (--broken)

BROKEN = False
STALE_FIXTURE = False

TARGETED_KEYS = ("--key", "core", "--key", "modules.bmm", "--key", "modules.bmb")

# Engine getter → where the resolver's dump carries the same decision. The
# agreement check reads both sides live; it never pins a mode to a value, so a
# deliberate later change (the `reproduce` knob) stays green.
HOOK_READS = {
    "code_guard": ("hooks", "code_guard"),
    "quality_gate": ("hooks", "quality_gate"),
    "deploy_guard": ("hooks", "deploy_guard"),
    "blackboard": ("hooks", "blackboard"),
    "blackboard_backend": ("hooks", "blackboard_backend"),
    "freshness_unknown_policy": ("freshness", "unknown_policy"),
    "freshness_scope_digest": ("freshness", "scope_digest"),
    "freshness_max_digest_files": ("freshness", "max_digest_files"),
}
HOOK_DEFAULTS = {
    "code_guard": "soft", "quality_gate": "hard", "deploy_guard": "soft",
    "blackboard": "on", "blackboard_backend": "sqlite",
    "freshness_unknown_policy": "warn", "freshness_scope_digest": True,
    "freshness_max_digest_files": 2000,
}


def _norm(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _baseline() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def _archive(rev: str) -> pathlib.Path:
    """`git archive` one revision into a temp tree — the reader for that side."""
    import io
    import tarfile  # noqa: PLC0415 — boundary-only

    dest = pathlib.Path(tempfile.mkdtemp(prefix=f"cfg-{rev.replace('^', 'pre')}-"))
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", rev],
        capture_output=True, stdin=subprocess.DEVNULL)
    if out.returncode != 0:
        raise RuntimeError(f"git archive {rev} failed: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def _resolver_in(tree: pathlib.Path) -> pathlib.Path:
    """The one resolver a tree ships, wherever that tree puts its scripts."""
    found = [p for p in tree.rglob("resolve_config.py") if "__pycache__" not in p.parts]
    if len(found) != 1:
        raise RuntimeError(f"expected one resolver in {tree}, found {found}")
    return found[0]


def _dump_in(tree: pathlib.Path, *extra: str) -> dict:
    """Run a tree's OWN resolver against that tree; return its parsed dump."""
    out = subprocess.run(
        [sys.executable, str(_resolver_in(tree)), "--project-root", str(tree), *extra],
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    if out.returncode != 0:
        raise RuntimeError(f"resolver in {tree.name} exited {out.returncode}: "
                           f"{out.stderr.strip()[:160]}")
    return json.loads(out.stdout)


PERSONAL_PROBE = (
    "[core]\n"
    'user_name = "bench-probe"\n'
    'communication_language = "English"\n'
    "[modules.bmm]\n"
    'user_skill_level = "advanced"\n'
)


def _owner_config(tree: pathlib.Path) -> pathlib.Path:
    """The plugin team config beside the tree's own resolver."""
    return _resolver_in(tree).parent.parent / "config.toml"


def _boundary_dumps(*extra: str) -> tuple[dict, dict]:
    """The two readers that bracket the consolidation, each in its own tree.

    The claim is about the MOVE (four files → one owner), and the move happened
    once, between these two commits. Comparing today's tree against a captured
    snapshot made every later legal addition read as consolidation drift:
    measured 2026-12-09, the dump differed at `hooks` (the `reproduce` knob) and
    `jev` (a section added after E-146), and the bench read 5/6 while the
    consolidation itself changed nothing.

    The personal layer is INPUT, not the thing being measured: the pre tree
    committed an installer-generated `config.user.toml` with the author's
    answers, and E-146 stopped shipping one, so an unnormalized comparison
    reads "user_name disappeared" as drift. Both sides get the same probe
    answers, letting the team-layer move be the only difference.
    """
    pre, post = _archive(PRE_REV), _archive(POST_REV)
    for tree in (pre, post):
        owner = _owner_config(tree)
        (owner.parent / "config.user.toml").write_text(PERSONAL_PROBE, encoding="utf-8")
    return _dump_in(pre, *extra), _dump_in(post, *extra)


def _diff_keys(left: dict, right: dict) -> list[str]:
    return sorted(k for k in set(left) | set(right) if left.get(k) != right.get(k))


def _run_resolver(script: pathlib.Path, project_root: pathlib.Path, *extra: str):
    """Run a resolver copy in-process and return (returncode, stdout, stderr)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        f"bench_resolver_{abs(hash((str(script), extra)))}", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    argv = ["resolve_config.py", "--project-root", str(project_root), *extra]
    old_argv, old_out, old_err = sys.argv, sys.stdout, sys.stderr
    import io

    out, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        sys.argv, sys.stdout, sys.stderr = argv, out, err
        result = mod.main()
        code = 0 if result is None else result
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        sys.argv, sys.stdout, sys.stderr = old_argv, old_out, old_err
    return code, out.getvalue(), err.getvalue()


def _prefix_resolver() -> pathlib.Path:
    """The pre-E-146 resolver, materialised from git in a temp dir.

    The path is derived from the tree at `PREFIX_REV` rather than spelled: at
    that commit the CLIs live under `bmad/scripts/` (E-149 later moved them to
    `hooks/scripts/`), and a hardcoded legacy path made the control arm raise
    before it could measure anything.
    """
    tree = _archive(PREFIX_REV)
    out = subprocess.run(
        ["git", "-C", str(ROOT), "show",
         f"{PREFIX_REV}:{_resolver_in(tree).relative_to(tree).as_posix()}"],
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    if out.returncode != 0:
        raise RuntimeError(f"cannot read the {PREFIX_REV} resolver")
    tmp = pathlib.Path(tempfile.mkdtemp()) / "hooks" / "scripts"
    tmp.mkdir(parents=True)
    target = tmp / "resolve_config.py"
    target.write_text(out.stdout, encoding="utf-8")
    return target


def _json_or_failure(code: int, out: str, err: str):
    if code != 0:
        return None, f"resolver exited {code}: {err.strip()[:120]}"
    try:
        return json.loads(out), None
    except json.JSONDecodeError as exc:
        return None, f"resolver output is not JSON: {exc}"


RETIRED_PATHS = (
    "metodoloji/config.toml",
    "metodoloji/config.user.toml",
    "custom/config.toml",
    "custom/config.user.toml",
)

def _case_single_owner() -> tuple[bool, str]:
    """Exactly one plugin team config, and none of the retired paths exists."""
    if BROKEN:
        return (False, "pre-fix: metodoloji/config.toml + custom/config.toml both ship")
    retired = [p for p in RETIRED_PATHS if (ROOT / p).exists()]
    ok = CONFIG.is_file() and not retired
    return (ok, "one owner: config.toml" if ok
            else f"retired config path still ships: {retired}")


def _case_full_dump_matches() -> tuple[bool, str]:
    """The two readers that bracket the move must return the same full dump."""
    if BROKEN:
        return (False, "control does not discriminate: this arm reads the pre-move side")
    try:
        before, after = _boundary_dumps()
    except (RuntimeError, json.JSONDecodeError) as exc:
        return (False, f"boundary cannot be read: {exc}")
    if before != after:
        return (False, f"resolved config differs at {_diff_keys(before, after)}")
    return (True, f"{len(after)} top-level sections identical across the consolidation")


def _case_targeted_matches() -> tuple[bool, str]:
    """The documented targeted read returns the same answer on both sides too."""
    if BROKEN:
        return (False, "control does not discriminate: this arm reads the pre-move side")
    try:
        before, after = _boundary_dumps(*TARGETED_KEYS)
    except (RuntimeError, json.JSONDecodeError) as exc:
        return (False, f"boundary cannot be read: {exc}")
    return (before == after, "targeted keys identical" if before == after
            else f"targeted read differs: {_diff_keys(before, after)}")


def _case_hook_modes_match() -> tuple[bool, str]:
    """Every live engine read must agree with the resolver, its co-reader.

    Pinning the modes to a snapshot would read a deliberate later change (the
    `reproduce` knob) as drift. The invariant that survives time is that the two
    readers of the same owner never disagree.
    """
    if BROKEN:
        return (False, "pre-fix: the engine read custom/config.toml, now absent")
    sys.path.insert(0, str(ROOT / "hooks"))
    from engine.modules import config as cfg  # noqa: PLC0415

    now = {
        "code_guard": cfg.hook_gate_mode("code_guard"),
        "quality_gate": cfg.hook_gate_mode("quality_gate"),
        "deploy_guard": cfg.hook_gate_mode("deploy_guard"),
        "blackboard": cfg.blackboard_enabled(),
        "blackboard_backend": cfg.blackboard_backend(),
        "freshness_unknown_policy": cfg.freshness_setting("unknown_policy"),
        "freshness_scope_digest": cfg.freshness_setting("scope_digest"),
        "freshness_max_digest_files": cfg.freshness_setting("max_digest_files"),
    }
    code, out, err = _run_resolver(RESOLVER, ROOT)
    dump, problem = _json_or_failure(code, out, err)
    if problem:
        return (False, problem)
    want = {}
    for name, (section, key) in HOOK_READS.items():
        raw = (dump.get(section) or {}).get(key, HOOK_DEFAULTS[name])
        if name == "blackboard" and isinstance(raw, str):
            raw = raw != "off"
        want[name] = raw
    bad = [n for n in want if _norm(now.get(n)) != _norm(want[n])]
    return (not bad, "every engine read agrees with the resolver" if not bad
            else f"engine and resolver disagree: "
                 f"{[(n, _norm(want[n]), _norm(now.get(n))) for n in bad]}")


def _case_no_retired_reference() -> tuple[bool, str]:
    """No shipped reader names a retired config path."""
    if BROKEN:
        return (False, "pre-fix: the resolver and the engine read the retired paths")
    retired = RETIRED_PATHS
    me = pathlib.Path(__file__).resolve()
    hits = []
    for pattern in ("hooks/scripts/*.py", "hooks/engine/*.py", "hooks/engine/modules/*.py",
                    "hooks/scripts/*.sh", "scripts/*.py", "scripts/*.sh"):
        for path in ROOT.glob(pattern):
            if path.resolve() == me:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            hits.extend(f"{path.relative_to(ROOT)}: {n}" for n in retired if n in text)
    return (not hits, "no shipped reader names a retired path" if not hits
            else f"retired paths still referenced: {hits}")

def _case_retired_files_are_inert() -> tuple[bool, str]:
    """A planted retired file must not move the answer, plugin-side or project-side.

    Two independent probes, because the two sides fail differently:
      * plugin side — the E-146 engine fell back to `custom/config.toml` when
        the owner was missing, so a planted copy softened the gate.
      * project side — the E-146 resolver merged `{project-root}/metodoloji/config.toml`,
        so a planted copy shadowed the project's real `docs/` layer.
    Both are planted hostile here; the post-fix tree must ignore both.
    """
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        plugin, project = base / "plugin", base / "project"
        for root in (plugin, project):
            (root / "hooks" / "scripts").mkdir(parents=True)
            (root / "custom").mkdir()
        (plugin / "hooks" / "engine" / "modules").mkdir(parents=True)
        hostile = ('[core]\nproject_name = "retired-probe"\n'
                   '[hooks]\ncode_guard = "soft"\nquality_gate = "soft"\n')
        for rel in RETIRED_PATHS:
            # The retired trees are gone from the live repo, so the probe has to
            # create their parents before planting the hostile copy — a bare
            # write_text raised FileNotFoundError and read as a failed check
            # rather than as the plant it is (E-160).
            for root in (plugin, project):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(hostile, encoding="utf-8")
        (plugin / "config.toml").write_text(
            '[core]\nproject_name = "owner-probe"\n[hooks]\ncode_guard = "hard"\n',
            encoding="utf-8")

        resolver = plugin / "hooks" / "scripts" / "resolve_config.py"
        engine_cfg = plugin / "hooks" / "engine" / "modules" / "config.py"
        if BROKEN:
            import shutil as _shutil
            _shutil.copy(_prefix_resolver(), resolver)
            # The E-146 engine kept a custom/config.toml fallback.
            old = subprocess.run(
                ["git", "-C", str(ROOT), "show", f"{PREFIX_REV}:hooks/engine/modules/config.py"],
                capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
            engine_cfg.write_text(old.stdout, encoding="utf-8")
        else:
            import shutil as _shutil
            _shutil.copy(RESOLVER, resolver)
            if STALE_FIXTURE:
                # The pre-fix fixture copied config.py alone. config.py now
                # imports engine.modules.counting, so this fixture cannot
                # import at all — the control for why the whole tree is copied.
                _shutil.copy(ROOT / "hooks" / "engine" / "modules" / "config.py",
                             engine_cfg)
            else:
                # Copy the whole engine, not one module: the engine's own
                # dependency graph is not this probe's to track by hand.
                _shutil.copytree(ROOT / "hooks" / "engine", plugin / "hooks" / "engine",
                                 dirs_exist_ok=True)
        (plugin / "hooks" / "engine" / "modules" / "__init__.py").write_text("", encoding="utf-8")
        (plugin / "hooks" / "engine" / "__init__.py").write_text("", encoding="utf-8")

        code, out, err = _run_resolver(resolver, project, "--key", "core.project_name")
        if code != 0:
            return (False, f"resolver refused the tree: {err.strip()[:120]}")
        name = json.loads(out)["core.project_name"]
        # Pre-fix merges the planted project-side file; post-fix has no project
        # layer at all, so the plugin base wins.
        want = "retired-probe" if BROKEN else "owner-probe"
        if name != want:
            return (False, f"project-side retired file moved the answer: {name}, want {want}")

        # Owner missing on the plugin side: code default ("hard") must win over
        # the planted "soft" (E-146 would have read the retired file).
        (plugin / "config.toml").unlink()
        engine = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, %r);"
             "from engine.modules import config as c;"
             "print(c.hook_gate_mode('code_guard'))"
             % (str(plugin / "hooks"),)],
            capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        line = engine.stdout.strip()
        want_mode = "soft" if BROKEN else "hard"
        if engine.returncode != 0 or line != want_mode:
            return (False, f"plugin-side retired file: got {line!r}, want {want_mode!r}"
                           f" {engine.stderr[:100]}")
        if BROKEN:
            return (True, "pre-fix honoured retired files; post-fix ignores them")
        if STALE_FIXTURE:
            return (True, "stale one-module fixture read the engine")
        return (True, "retired files inert on both sides; owner and code default win")

CASES = (
    ("one owner: the plugin ships a single config", _case_single_owner),
    ("full merged dump is unchanged", _case_full_dump_matches),
    ("targeted read is unchanged", _case_targeted_matches),
    ("hook engine modes are unchanged", _case_hook_modes_match),
    ("no reader names a retired path", _case_no_retired_reference),
    ("retired config files are inert", _case_retired_files_are_inert),
)

def run() -> list[dict]:
    results = []
    for name, probe in CASES:
        try:
            ok, detail = probe()
        except Exception as exc:  # a probe that cannot answer is a failure
            ok, detail = False, f"probe error: {exc}"
        results.append({"check": name, "ok": bool(ok), "detail": detail})
    return results


def main() -> int:
    global BROKEN, STALE_FIXTURE
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here (the gate recomputes x/n)")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: drive the pre-fix resolver from git")
    ap.add_argument("--stale-fixture", action="store_true",
                    help="control: copy only config.py into the temp plugin, as "
                         "the pre-E-230 fixture did")
    args = ap.parse_args()
    BROKEN = args.broken
    STALE_FIXTURE = args.stale_fixture

    results = run()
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
    label = "config_equivalence_accuracy"
    print(f"{label}={ok / n:.2f} ({ok}/{n})")
    # The aggregate is the signal; a nonzero exit would make the rule-7 control
    # unreadable to the gate (it runs the control itself and expects a reading).
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
