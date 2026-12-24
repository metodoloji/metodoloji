#!/usr/bin/env python3
"""bench_bump_version_usage_remedy_quoting_root_anchoring — do bump usage/value refusals quote anchored commands?

    python3 scripts/bench/bench_bump_version_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-507/raw/samples.jsonl
    python3 scripts/bench/bench_bump_version_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. bump-version --by 0 on a spaced/apostrophe project prints the exact quoted anchored --by command with an N placeholder and resolved root, keeps the >= 1 diagnosis, drops the legacy bare wording, exits 1, writes nothing and leaves the caller cwd empty
  2. conflicting --by and --set-version print two exact anchored placeholder commands in canonical order, touch nothing, and each printed command after filling its placeholder bumps the diagnosed project from another spaced cwd
  3. all three target flags together print three exact anchored placeholder commands; each executes from another spaced cwd on its own diagnosed copy and reaches the chosen version while leaving caller cwds empty
  4. a backwards --set-version refusal prints the exact anchored set-version placeholder command, writes nothing, and executing it with a higher target from another spaced cwd bumps the project
  5. malformed --set-version and negative --position value refusals print exact anchored commands with their supplied option placeholders and diagnoses, exit 1, and execute from another spaced cwd
  6. a copied plugin at a spaced/apostrophe path quotes its own script path in the --by 0 refusal and executes its command, the live source keeps the option-remedy helper and drops legacy bare patterns, and benign --check plus a successful bump stay command-free
  7. repeated --by 0 refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites a copied script's four refusal blocks back to the legacy
bare option rules and raw VersionError text with no anchored commands.

The metric is `bump_version_usage_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "bump-version.py"
VERSIONING = ROOT / "scripts" / "versioning.py"
MANIFESTS = (
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    ".plugin/plugin.json",
    ".plugin/marketplace.json",
    ".opencode-plugin/plugin.json",
    "opencode-plugin/package.json",
    "opencode-plugin/package-lock.json",
    "plugin.yaml",
    "pyproject.toml",
)
DERIVED = ("README.md", "commands/init.md")

THRESHOLD = "bump_version_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "bump-version --by 0 on a spaced/apostrophe project prints the exact quoted anchored --by command with an N placeholder and resolved root, keeps the >= 1 diagnosis, drops the legacy bare wording, exits 1, writes nothing and leaves the caller cwd empty",
    "conflicting --by and --set-version print two exact anchored placeholder commands in canonical order, touch nothing, and each printed command after filling its placeholder bumps the diagnosed project from another spaced cwd",
    "all three target flags together print three exact anchored placeholder commands; each executes from another spaced cwd on its own diagnosed copy and reaches the chosen version while leaving caller cwds empty",
    "a backwards --set-version refusal prints the exact anchored set-version placeholder command, writes nothing, and executing it with a higher target from another spaced cwd bumps the project",
    "malformed --set-version and negative --position value refusals print exact anchored commands with their supplied option placeholders and diagnoses, exit 1, and execute from another spaced cwd",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the --by 0 refusal and executes its command, the live source keeps the option-remedy helper and drops legacy bare patterns, and benign --check plus a successful bump stay command-free",
    "repeated --by 0 refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

PLACEHOLDERS = {
    "--by": '"<N>"',
    "--position": '"<N>"',
    "--set-version": '"<X.Y.Z>"',
}

BY_BLOCK = '''            if steps < 1:
                raise BumpError(
                    f"--by must be >= 1, got {steps} — run "
                    f"`{_option_remedy(root, '--by')}`")'''
BY_LEGACY = '''            if steps < 1:
                raise BumpError(f"--by must be >= 1, got {steps}")'''

VALUE_BLOCK = '''    except versioning.VersionError as exc:
        if target is not None:
            option = "--set-version"
        elif position is not None:
            option = "--position"
        elif by is not None:
            option = "--by"
        else:
            option = "--set-version"
        raise BumpError(
            f"{exc} — run `{_option_remedy(root, option)}`") from exc
    # Monotone, always: the bump commit must own a number no commit has held.
    if versioning.split(new) <= versioning.split(old):
        raise BumpError(
            f"refusing to move the version backwards: {old} -> {new} — "
            f"choose a higher target with `{_set_version_remedy(root)}`")'''
VALUE_LEGACY = '''    except versioning.VersionError as exc:
        raise BumpError(str(exc)) from exc
    # Monotone, always: the bump commit must own a number no commit has held.
    if versioning.split(new) <= versioning.split(old):
        raise BumpError(f"refusing to move the version backwards: {old} -> {new}")'''

CONFLICT_BLOCK = '''        if len(given) > 1:
            choices = " or ".join(
                f"`{_option_remedy(root, option)}`" for option in given)
            raise BumpError(
                "pass at most one of " + ", ".join(given) + " — run " + choices)'''
CONFLICT_LEGACY = '''        if len(given) > 1:
            raise BumpError("pass at most one of " + ", ".join(given))'''

_BROKEN = False


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _seed_tree(root: pathlib.Path, version: str = "0.1.6") -> None:
    for rel in MANIFESTS:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".toml"):
            path.write_text('[project]\nname = "metodoloji"\n'
                            f'version = "{version}"\n', encoding="utf-8")
        elif rel.endswith((".yaml", ".yml")):
            path.write_text("name: metodoloji\nversion: " + version + "\n",
                            encoding="utf-8")
        elif rel.endswith("package-lock.json"):
            path.write_text(json.dumps({
                "name": "metodoloji-opencode-plugin", "version": version,
                "packages": {"": {"name": "metodoloji-opencode-plugin",
                                   "version": version}},
            }, indent=2) + "\n", encoding="utf-8")
        elif "marketplace" in rel:
            path.write_text(json.dumps({
                "name": "metodoloji",
                "plugins": [{"name": "metodoloji", "version": version}],
            }), encoding="utf-8")
        else:
            path.write_text(json.dumps({
                "name": "metodoloji", "version": version,
            }), encoding="utf-8")
    (root / "README.md").write_text(
        f"![v](https://img.shields.io/badge/version-{version}-0b7285)\n",
        encoding="utf-8")
    (root / "commands").mkdir(parents=True, exist_ok=True)
    (root / "commands" / "init.md").write_text(
        f"versioned cache e.g. `.../{version}/`\n", encoding="utf-8")


def _snapshot(project: pathlib.Path) -> dict[str, bytes]:
    return {rel: (project / rel).read_bytes()
            for rel in (*MANIFESTS, *DERIVED)}


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a bump usage plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    for product, legacy in ((BY_BLOCK, BY_LEGACY), (VALUE_BLOCK, VALUE_LEGACY),
                            (CONFLICT_BLOCK, CONFLICT_LEGACY)):
        if product not in text:
            raise AssertionError("bump-version refusal changed; update the bench")
        text = text.replace(product, legacy, 1)
    (scripts / "bump-version.py").write_text(text, encoding="utf-8")
    shutil.copy2(VERSIONING, scripts / "versioning.py")
    return scripts / "bump-version.py"


def _script(root=None) -> pathlib.Path:
    return _broken_script(root) if _BROKEN else SCRIPT


def _bump(script: pathlib.Path, project: pathlib.Path, cwd: pathlib.Path,
          *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), "--root", str(project), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _expected(script: pathlib.Path, project: pathlib.Path,
              *options: str) -> str:
    parts: list[str] = []
    for option in options:
        parts += [option, PLACEHOLDERS[option]]
    return " ".join([
        "python3", shlex.quote(str(script.resolve())),
        *parts,
        "--root", shlex.quote(str(pathlib.Path(project).resolve())),
    ])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*bump-version\.py[^`\n]*)`", text)]


def _run_printed(command: str, replacements: dict[str, str],
                 cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_by_zero(root):
    script = _script(root)
    project = (pathlib.Path(root) / "by zero it's project").resolve()
    cwd = _cwd(root, "by zero cwd")
    _seed_tree(project)
    before = _snapshot(project)
    proc = _bump(script, project, cwd, "--by", "0")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, project, "--by")
    unchanged = _snapshot(project) == before
    ok = (proc.returncode == 1 and cmds == [expected]
          and "--by must be >= 1, got 0" in out
          and 'raise BumpError(f"--by must be >= 1, got {steps}")' not in out
          and unchanged and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"unchanged={unchanged} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_conflicting_pair(root):
    script = _script(root)
    project = (pathlib.Path(root) / "conflict it's project").resolve()
    cwd = _cwd(root, "conflict cwd")
    _seed_tree(project)
    before = _snapshot(project)
    proc = _bump(script, project, cwd, "--by", "1", "--set-version", "0.1.8")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected_a = _expected(script, project, "--by")
    expected_b = _expected(script, project, "--set-version")
    ok = (proc.returncode == 1 and cmds == [expected_a, expected_b]
          and "pass at most one of --by, --set-version" in out
          and _snapshot(project) == before and not list(cwd.iterdir()))
    if ok:
        run_a = _run_printed(cmds[0], {"<N>": "2"}, _cwd(root, "pair a cwd"))
        mid = _snapshot(project)
        ok = (run_a.returncode == 0 and b"0.1.8" in mid["pyproject.toml"])
        project_b = (pathlib.Path(root) / "conflict it's project b").resolve()
        _seed_tree(project_b, "0.1.6")
        expected_b2 = _expected(script, project_b, "--set-version")
        proc_b = _bump(script, project_b, cwd, "--by", "1",
                       "--set-version", "0.1.8")
        cmds_b = _commands(proc_b.stdout + proc_b.stderr)
        ok = ok and cmds_b == [_expected(script, project_b, "--by"), expected_b2]
        if ok:
            run_b = _run_printed(cmds_b[1], {"<X.Y.Z>": "0.1.8"},
                                 _cwd(root, "pair b cwd"))
            ok = (run_b.returncode == 0
                  and b"0.1.8" in _snapshot(project_b)["pyproject.toml"])
    return ok, (f"rc={proc.returncode} pair={cmds == [expected_a, expected_b]} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_all_three_flags(root):
    script = _script(root)
    cwd = _cwd(root, "three cwd")
    project = (pathlib.Path(root) / "three it's project").resolve()
    _seed_tree(project)
    proc = _bump(script, project, cwd, "--by", "1", "--position", "8",
                 "--set-version", "0.1.8")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = [
        _expected(script, project, "--by"),
        _expected(script, project, "--position"),
        _expected(script, project, "--set-version"),
    ]
    ok = (proc.returncode == 1 and cmds == expected
          and "pass at most one of --by, --position, --set-version" in out
          and not list(cwd.iterdir()))
    if ok:
        details = []
        for index, (option, placeholder, value) in enumerate((
                ("--by", "<N>", "2"), ("--position", "<N>", "8"),
                ("--set-version", "<X.Y.Z>", "0.1.8"))):
            project_i = (pathlib.Path(root) / f"three case {index} it's project").resolve()
            _seed_tree(project_i, "0.1.6")
            proc_i = _bump(script, project_i, cwd, "--by", "1", "--position", "8",
                           "--set-version", "0.1.8")
            cmds_i = _commands(proc_i.stdout + proc_i.stderr)
            if cmds_i != [_expected(script, project_i, "--by"),
                          _expected(script, project_i, "--position"),
                          _expected(script, project_i, "--set-version")]:
                ok = False
                details.append(f"{option}:cmds={len(cmds_i)}")
                continue
            run = _run_printed(cmds_i[index], {placeholder: value},
                               _cwd(root, f"three run {index} cwd"))
            text = _snapshot(project_i)["pyproject.toml"].decode("utf-8")
            passed = run.returncode == 0 and 'version = "0.1.8"' in text
            ok = ok and passed
            details.append(f"{option}:{passed}")
        ok = ok and not list(cwd.iterdir())
    return ok, (f"rc={proc.returncode} cmds={len(cmds)} "
                f"exact={cmds == expected} cwd_empty={not list(cwd.iterdir())}")


def _probe_backwards(root):
    script = _script(root)
    project = (pathlib.Path(root) / "backwards it's project").resolve()
    cwd = _cwd(root, "backwards cwd")
    _seed_tree(project, "0.1.6")
    before = _snapshot(project)
    proc = _bump(script, project, cwd, "--set-version", "0.1.5")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, project, "--set-version")
    unchanged = _snapshot(project) == before
    ok = (proc.returncode == 1 and cmds == [expected]
          and "refusing to move the version backwards: 0.1.6 -> 0.1.5" in out
          and unchanged and not list(cwd.iterdir()))
    if ok:
        run = _run_printed(cmds[0], {"<X.Y.Z>": "0.1.8"},
                           _cwd(root, "backwards run cwd"))
        ok = (run.returncode == 0
              and b"0.1.8" in _snapshot(project)["pyproject.toml"])
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"unchanged={unchanged} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_value_refusals(root):
    script = _script(root)
    cwd = _cwd(root, "values cwd")
    details = []
    all_ok = True
    for name, args, option, marker, fill in (
        ("shape", ("--set-version", "0.1"), "--set-version",
         "is not plain X.Y.Z", "0.1.8"),
        ("position", ("--position", "-2"), "--position",
         "position must be >= 0", "8"),
    ):
        project = (pathlib.Path(root) / f"{name} it's project").resolve()
        _seed_tree(project, "0.1.6")
        before = _snapshot(project)
        proc = _bump(script, project, cwd, *args)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        expected = _expected(script, project, option)
        ok = (proc.returncode == 1 and cmds == [expected]
              and marker in out and _snapshot(project) == before)
        if ok:
            placeholder = "<N>" if option == "--position" else "<X.Y.Z>"
            run = _run_printed(cmds[0], {placeholder: fill},
                               _cwd(root, f"{name} run cwd"))
            ok = (run.returncode == 0
                  and b"0.1.8" in _snapshot(project)["pyproject.toml"])
        all_ok = all_ok and ok
        details.append(f"{name}:{ok}")
    all_ok = all_ok and not list(cwd.iterdir())
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage cwd")
    project = (pathlib.Path(root) / "copied usage it's project").resolve()
    _seed_tree(project, "0.1.6")
    proc = _bump(script, project, cwd, "--by", "0")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    quoted = len(cmds) == 1 and shlex.quote(str(script.resolve())) in cmds[0]
    executed = False
    if len(cmds) == 1:
        run = _run_printed(cmds[0], {"<N>": "2"},
                           _cwd(root, "copied usage run cwd"))
        executed = (run.returncode == 0
                    and b"0.1.8" in _snapshot(project)["pyproject.toml"])
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("def _option_remedy(root: pathlib.Path, *options: str) -> str:"
              in live and "_TARGET_PLACEHOLDERS" in live)
    legacy_absent = not any(literal in live for literal in (
        BY_LEGACY, VALUE_LEGACY, CONFLICT_LEGACY))
    clean_project = (pathlib.Path(root) / "clean usage it's project").resolve()
    _seed_tree(clean_project, "0.1.6")
    check = _bump(script, clean_project, cwd, "--check")
    bump = _bump(script, clean_project, cwd, "--by", "1")
    benign = (check.returncode == 0 and "consistent (0.1.6)" in check.stdout
              and bump.returncode == 0 and "bumped 0.1.6 -> 0.1.7" in bump.stdout
              and "`" not in check.stdout + check.stderr
              and "`" not in bump.stdout + bump.stderr
              and not list(cwd.iterdir()))
    ok = (proc.returncode == 1 and quoted and executed and helper
          and legacy_absent and benign and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} quoted={quoted} executed={executed} "
                f"helper={helper} legacy_absent={legacy_absent} "
                f"benign={benign} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    cwd = _cwd(root, "determinism usage cwd")
    project_a = (pathlib.Path(root) / "first usage it's project").resolve()
    project_b = (pathlib.Path(root) / "second usage it's project").resolve()
    _seed_tree(project_a)
    _seed_tree(project_b)
    a1 = _bump(script, project_a, cwd, "--by", "0")
    a2 = _bump(script, project_a, cwd, "--by", "0")
    b1 = _bump(script, project_b, cwd, "--by", "0")
    out_a1 = a1.stdout + a1.stderr
    out_a2 = a2.stdout + a2.stderr
    out_b1 = b1.stdout + b1.stderr
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    exp_a = _expected(script, project_a, "--by")
    exp_b = _expected(script, project_b, "--by")
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a, root_b = str(project_a), str(project_b)
    isolated = (root_a in tok_a and root_b not in tok_a
                and root_b in tok_b and root_a not in tok_b)
    ok = (a1.returncode == a2.returncode == b1.returncode == 1
          and out_a1 == out_a2 and out_a1 != out_b1
          and cmd_a == [exp_a] and cmd_b == [exp_b]
          and isolated and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={out_a1 == out_a2} differs={out_a1 != out_b1} "
                f"exact_a={cmd_a == [exp_a]} exact_b={cmd_b == [exp_b]} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_by_zero,
    _probe_conflicting_pair,
    _probe_all_three_flags,
    _probe_backwards,
    _probe_value_refusals,
    _probe_copied_plugin_and_source,
    _probe_two_roots_deterministic,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e507-bump-usage-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("bump_version_usage_remedy_quoting_root_anchoring_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
