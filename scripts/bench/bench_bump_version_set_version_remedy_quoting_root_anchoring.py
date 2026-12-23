#!/usr/bin/env python3
"""bench_bump_version_set_version_remedy_quoting_root_anchoring — do bump refusals quote a runnable refill?

    python3 scripts/bench/bench_bump_version_set_version_remedy_quoting_root_anchoring.py --samples docs/experiments/E-486/raw/samples.jsonl
    python3 scripts/bench/bench_bump_version_set_version_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. bump-version --position on a declared line in a spaced/apostrophe project prints the exact quoted anchored --set-version command with the quoted placeholder and resolved root, drops the legacy bare wording, and leaves the caller cwd empty
  2. bump-version --by on a declared line prints the same exact quoted anchored --set-version command, drops the legacy bare wording, and leaves the caller cwd empty
  3. executing the printed --set-version command after choosing a declared patch from another spaced cwd bumps the diagnosed manifests and derived claims and leaves the caller cwd empty
  4. a copied bump-version.py at a spaced/apostrophe plugin path quotes its own script path, executes its printed command, keeps clean check/bump output command-free, and live source keeps the quoting helper while dropping the legacy wording
  5. repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites a copied script's declared-line refusals back to the bare
`use --set-version` wording with no script path, no root, and no quoting.

The metric is `bump_version_set_version_remedy_quoting_root_anchoring_accuracy`.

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

THRESHOLD = (
    "bump_version_set_version_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "bump-version --position on a declared line in a spaced/apostrophe project prints the exact quoted anchored --set-version command with the quoted placeholder and resolved root, drops the legacy bare wording, and leaves the caller cwd empty",
    "bump-version --by on a declared line prints the same exact quoted anchored --set-version command, drops the legacy bare wording, and leaves the caller cwd empty",
    "executing the printed --set-version command after choosing a declared patch from another spaced cwd bumps the diagnosed manifests and derived claims and leaves the caller cwd empty",
    "a copied bump-version.py at a spaced/apostrophe plugin path quotes its own script path, executes its printed command, keeps clean check/bump output command-free, and live source keeps the quoting helper while dropping the legacy wording",
    "repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

LEGACY_PHRASES = ("— use --set-version",)
LEGACY_SOURCE = (
    'f"positional — use --set-version"',
    'f"— use --set-version"',
)

_BROKEN = False


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _seed_tree(root: pathlib.Path, version: str = "1.0.5") -> None:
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


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a bump plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    pattern = re.compile(
        r'raise BumpError\(\n\s*f"\{old\} is a declared line: its number is not "\n'
        r'\s*f"positional — set one with `\{_set_version_remedy\(root\)\}`"\)')
    text, count = pattern.subn(
        'raise BumpError(f"{old} is a declared line: its number is not "\n'
        '                                f"positional — use --set-version")',
        text, count=1)
    if count != 1:
        raise AssertionError("position refusal changed; update the bench control")
    pattern = re.compile(
        r'raise BumpError\(\n\s*f"\{old\} is a declared line: --by is positional — "\n'
        r'\s*f"set one with `\{_set_version_remedy\(root\)\}`"\)')
    text, count = pattern.subn(
        'raise BumpError(f"{old} is a declared line: --by is positional "\n'
        '                                f"— use --set-version")',
        text, count=1)
    if count != 1:
        raise AssertionError("by refusal changed; update the bench control")
    target = scripts / "bump-version.py"
    target.write_text(text, encoding="utf-8")
    shutil.copy2(VERSIONING, scripts / "versioning.py")
    return target


def _script_for(root) -> pathlib.Path:
    return _broken_script(root) if _BROKEN else SCRIPT


def _bump(script: pathlib.Path, project: pathlib.Path, cwd: pathlib.Path,
          *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), "--root", str(project), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 [^`\n]*bump-version\.py[^`\n]*)`", text)]


def _expected_cmd(script: pathlib.Path, project: pathlib.Path) -> str:
    return " ".join([
        "python3", shlex.quote(str(script.resolve())),
        "--set-version", '"<X.Y.Z>"',
        "--root", shlex.quote(str(pathlib.Path(project).resolve())),
    ])


def _legacy(out: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in out]


def _run_printed(command: str, target_version: str,
                 cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    tokens = [target_version if token == "<X.Y.Z>" else token
              for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_exact_position(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "position cwd")
    _seed_tree(project)
    proc = _bump(script, project, cwd, "--position", "7")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected_cmd(script, project)
    legacy = _legacy(out)
    ok = (proc.returncode == 1 and len(cmds) == 1
          and cmds[0] == expected
          and "--set-version" in cmds[0]
          and '"<X.Y.Z>"' in cmds[0]
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_by(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "by cwd")
    _seed_tree(project, "1.2.5")
    proc = _bump(script, project, cwd, "--by", "1")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected_cmd(script, project)
    legacy = _legacy(out)
    ok = (proc.returncode == 1 and len(cmds) == 1
          and cmds[0] == expected
          and "declared line" in out and "--by is positional" in out
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_printed(root):
    script = _script_for(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    _seed_tree(project, "1.0.5")
    proc = _bump(script, project, cwd, "--position", "42")
    cmds = _commands(proc.stdout + proc.stderr)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    run_cwd = _cwd(root, "another cwd")
    bumped = _run_printed(cmds[0], "1.0.6", run_cwd)
    manifest_ok = all('1.0.6' in (project / rel).read_text(encoding="utf-8")
                      for rel in MANIFESTS)
    readme_ok = "version-1.0.6-" in (project / "README.md").read_text(
        encoding="utf-8")
    cache_ok = "0.0.0" not in (project / "commands" / "init.md").read_text(
        encoding="utf-8") and ".../1.0.6/" in (
            project / "commands" / "init.md").read_text(encoding="utf-8")
    clean = _bump(script, project, cwd, "--check")
    clean_out = clean.stdout + clean.stderr
    ok = (bumped.returncode == 0 and "bumped 1.0.5 -> 1.0.6" in bumped.stdout
          and manifest_ok and readme_ok and cache_ok
          and clean.returncode == 0 and "consistent (1.0.6)" in clean_out
          and "`" not in bumped.stdout and "`" not in clean_out
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"bump_rc={bumped.returncode} manifest_ok={manifest_ok} "
                f"readme_ok={readme_ok} cache_ok={cache_ok} "
                f"check_rc={clean.returncode} cmd_free={'`' not in bumped.stdout} "
                f"cwd_empty={not list(run_cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    plugin = (pathlib.Path(root) / "it's a bump plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    copied = scripts / "bump-version.py"
    shutil.copy2(SCRIPT, copied)
    shutil.copy2(VERSIONING, scripts / "versioning.py")
    if _BROKEN:
        copied = _broken_script(root)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    cwd = _cwd(root, "copied cwd")
    _seed_tree(project, "1.0.5")
    proc = _bump(copied, project, cwd, "--by", "1")
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected_cmd(copied, project)
    if len(cmds) != 1:
        return False, f"rc={proc.returncode} cmds={cmds!r}"
    run_cwd = _cwd(root, "copied run cwd")
    bumped = _run_printed(cmds[0], "1.0.8", run_cwd)
    source = SCRIPT.read_text(encoding="utf-8")
    helpers = all(token in source for token in (
        "def _set_version_remedy(root: pathlib.Path) -> str:",
        "shlex.quote(str(pathlib.Path(__file__).resolve()))",
        '"--set-version", \'"<X.Y.Z>"\'',
        '"--root", shlex.quote(str(pathlib.Path(root).resolve()))',
    ))
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    ok = (proc.returncode == 1 and cmds[0] == expected
          and str(copied.resolve()) in shlex.split(cmds[0])
          and copied.resolve() != SCRIPT.resolve()
          and bumped.returncode == 0
          and "bumped 1.0.5 -> 1.0.8" in bumped.stdout
          and "`" not in bumped.stdout
          and helpers and legacy_absent
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"bump_rc={bumped.returncode} helpers={helpers} "
                f"legacy_absent={legacy_absent} "
                f"cwd_empty={not list(run_cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script_for(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    _seed_tree(project_a, "1.0.5")
    _seed_tree(project_b, "1.0.5")
    first = _bump(script, project_a, cwd, "--position", "3")
    second = _bump(script, project_a, cwd, "--position", "3")
    third = _bump(script, project_b, cwd, "--position", "3")
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(first_out)
    cmd_b = _commands(third_out)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a = str(project_a)
    root_b = str(project_b)
    script_path = str(script.resolve())
    isolated = (root_a in tokens_a and root_b not in tokens_a
                and root_b in tokens_b and root_a not in tokens_b)
    quoted = script_path in tokens_a and script_path in tokens_b
    ok = (first.returncode == second.returncode == third.returncode == 1
          and first_out == second_out and first_out != third_out
          and isolated and quoted
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"quoted={quoted} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_position,
    _probe_exact_by,
    _probe_execute_printed,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e486-bump-remedy-"))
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
    print("bump_version_set_version_remedy_quoting_root_anchoring_accuracy="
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
