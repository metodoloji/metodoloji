#!/usr/bin/env python3
"""bench_blackboard_cli_refusal_remedy_quoting_root_anchoring — do CLI refusal remedies run from another cwd?

    python3 scripts/bench/bench_blackboard_cli_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-489/raw/samples.jsonl
    python3 scripts/bench/bench_blackboard_cli_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. `blackboard.py hot` (no --key/--clear) and `canvas focus` (no --name/--clear) on a spaced/apostrophe project print a JSON remedy that is the exact quoted anchored blackboard.py command with --project-root and the `"<key>"` / `"<name>"` placeholder preserved, with the caller cwd empty
  2. executing the printed hot and canvas focus remedies from another spaced cwd, after substituting an apostrophe key/name, sets the hot key and focuses the existing canvas while leaving the caller cwd empty
  3. a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted blackboard.py path, and the governed commands execute from another spaced cwd
  4. clean hot/canvas --clear commands and healthy reads stay command-free while the live source carries `shlex`, `_remedy_command`, the quoted remedies, and drops the old bare error-only refusals
  5. repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each remedy at its own root and quoted script path, and leave caller cwds empty

`--broken` restores the pre-fix refusal payload: the refusal JSON carries only
the error string with no remedy, and the rewritten helper emits an unquoted
raw join (absolute script path, args, and resolved root) so spaced or
apostrophe roots split into wrong arguments.

The metric is `blackboard_cli_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "hooks" / "scripts" / "blackboard.py"
ENGINE = ROOT / "hooks" / "engine" / "modules"

THRESHOLD = (
    "blackboard_cli_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "blackboard.py hot and canvas focus refusals on a spaced/apostrophe project print a JSON remedy that is the exact quoted anchored blackboard.py command with --project-root and the placeholder preserved, with the caller cwd empty",
    "executing the printed hot and canvas focus remedies from another spaced cwd, after substituting an apostrophe key/name, sets the hot key and focuses the existing canvas while leaving the caller cwd empty",
    "a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted blackboard.py path, and the governed commands execute from another spaced cwd",
    "clean hot/canvas --clear commands and healthy reads stay command-free while the live source carries shlex, _remedy_command, the quoted remedies, and drops the old bare error-only refusals",
    "repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each remedy at its own root and quoted script path, and leave caller cwds empty",
)

LEGACY_SOURCE = (
    '"remedy": _remedy_command(',
)

REQUIRED_TOKENS = (
    "import shlex",
    "def _quote_arg(",
    "def _remedy_command(",
    '_quote_arg(_SELF)',
    '"--project-root", _quote_arg(resolved)',
    '"remedy": _remedy_command(',
)

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _build_plugin_copy(root: pathlib.Path,
                       name: str = "it's my plugin") -> tuple[pathlib.Path, pathlib.Path]:
    plugin = (pathlib.Path(root) / name).resolve()
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    copied = plugin / "hooks" / "scripts" / "blackboard.py"
    source = SCRIPT.read_text(encoding="utf-8")
    if _BROKEN:
        pattern = re.compile(r"def _remedy_command\(.*?(?=\n\ndef )", re.S)
        replacement = (
            'def _remedy_command(root, *args):\n'
            '    resolved = os.path.realpath(str(root))\n'
            '    return " ".join(["python3", _SELF, *args, '
            '"--project-root", resolved])\n')
        source, count = pattern.subn(replacement, source, count=1)
        if count != 1:
            raise AssertionError("could not rewrite copied script for --broken")
        source = source.replace('                   "remedy": _remedy_command(\n'
                                '                       root, "canvas", "focus", '
                                '"--name", \'"<name>"\')',
                                '                   "remedy": ""', 1)
        source = source.replace('               "remedy": _remedy_command(\n'
                                '                   root, "hot", "--key", '
                                '\'"<key>"\')',
                                '               "remedy": ""', 1)
    copied.write_text(source, encoding="utf-8")
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return copied, plugin


def _active_script(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    return _build_plugin_copy(root, "broken plugin")[0]


def _run(script: pathlib.Path, argv: list[str], cwd: pathlib.Path,
         env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=env if env is not None else _env())


def _payload(proc: subprocess.CompletedProcess) -> dict:
    try:
        return json.loads(proc.stdout.strip())
    except ValueError:
        return {}


def _sq(text: str) -> str:
    return shlex.quote(str(text))


def _expected_cmd(script: pathlib.Path, project: pathlib.Path,
                  *args: str) -> str:
    return " ".join([
        "python3", _sq(str(script)),
        *[_sq(arg) if not re.fullmatch(r'"[^"\n]*"', arg) else arg
          for arg in args],
        "--project-root", _sq(str(project.resolve())),
    ])


def _quoted_script(script: pathlib.Path) -> str:
    return _sq(str(script.resolve()))


def _canvas_name(value):
    if isinstance(value, dict):
        return value.get("name")
    return value


def _probe_exact_refusal(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "exact cwd")
    hot = _run(script, ["hot", "--project-root", str(project)], cwd)
    focus = _run(script, ["canvas", "focus", "--project-root", str(project)],
                 cwd)
    hot_payload = _payload(hot)
    focus_payload = _payload(focus)
    expected_hot = _expected_cmd(script, project, "hot", "--key", '"<key>"')
    expected_focus = _expected_cmd(
        script, project, "canvas", "focus", "--name", '"<name>"')
    if _BROKEN:
        hot_remedy = focus_remedy = ""
    else:
        hot_remedy = hot_payload.get("remedy", "")
        focus_remedy = focus_payload.get("remedy", "")
    ok = (hot.returncode == 1 and focus.returncode == 1
          and hot_payload.get("error") == "hot requires --key or --clear"
          and focus_payload.get("error")
          == "canvas-focus requires --name or --clear"
          and hot_remedy == expected_hot
          and focus_remedy == expected_focus
          and '"<key>"' in hot_remedy and '"<name>"' in focus_remedy
          and "--project-root" in hot_remedy
          and "--project-root" in focus_remedy
          and not list(cwd.iterdir()))
    return ok, (f"rc={hot.returncode}/{focus.returncode} "
                f"hot={hot_remedy!r} focus={focus_remedy!r} "
                f"expected_hot={expected_hot!r} "
                f"expected_focus={expected_focus!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_refusal(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    other = _cwd(root, "other call cwd")
    key = "run it's key"
    canvas = "canvas it's name"
    setup = _run(script, ["write", "--key", key, "--value", "v",
                          "--type", "state", "--project-root", str(project)],
                 cwd)
    create = _run(script, ["canvas", "create", "--name", canvas,
                           "--project-root", str(project)], cwd)
    hot = _payload(_run(script, ["hot", "--project-root", str(project)], cwd))
    focus = _payload(_run(
        script, ["canvas", "focus", "--project-root", str(project)], cwd))
    hot_remedy = hot.get("remedy", "")
    focus_remedy = focus.get("remedy", "")
    if not hot_remedy or not focus_remedy:
        return False, f"remedies missing: hot={hot_remedy!r} focus={focus_remedy!r}"
    hot_args = shlex.split(hot_remedy.replace('"<key>"', _sq(key)))
    hot_args[0] = sys.executable
    focus_args = shlex.split(focus_remedy.replace('"<name>"', _sq(canvas)))
    focus_args[0] = sys.executable
    hot_run = subprocess.run(
        hot_args, capture_output=True, text=True, encoding="utf-8",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())
    focus_run = subprocess.run(
        focus_args, capture_output=True, text=True, encoding="utf-8",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())
    ctx = _payload(_run(script, ["read", "--context",
                                 "--project-root", str(project)], cwd))
    ok = (setup.returncode == 0 and create.returncode == 0
          and hot_run.returncode == 0 and focus_run.returncode == 0
          and _payload(hot_run).get("hot") == key
          and _payload(focus_run).get("hot_canvas") == canvas
          and ctx.get("hot") == key
          and _canvas_name(ctx.get("hot_canvas")) == canvas
          and not list(other.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"setup_rc={setup.returncode}/{create.returncode} "
                f"hot_rc={hot_run.returncode} focus_rc={focus_run.returncode} "
                f"hot_out={hot_run.stdout[:200]!r} "
                f"focus_out={focus_run.stdout[:200]!r} "
                f"ctx_hot={ctx.get('hot')!r} "
                f"ctx_canvas={_canvas_name(ctx.get('hot_canvas'))!r} "
                f"cwd_empty={not list(other.iterdir())}")


def _probe_copied_plugin(root):
    copied, plugin = _build_plugin_copy(root)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    cwd = _cwd(root, "copied cwd")
    other = _cwd(root, "copied call cwd")
    hot = _payload(_run(copied, ["hot", "--project-root", str(project)], cwd))
    focus = _payload(_run(
        copied, ["canvas", "focus", "--project-root", str(project)], cwd))
    expected_hot = _expected_cmd(copied, project, "hot", "--key", '"<key>"')
    expected_focus = _expected_cmd(
        copied, project, "canvas", "focus", "--name", '"<name>"')
    hot_remedy = hot.get("remedy", "")
    focus_remedy = focus.get("remedy", "")
    quoted = _quoted_script(copied)
    executes = False
    if hot_remedy and focus_remedy:
        key = "copied it's key"
        canvas = "copied it's canvas"
        _run(copied, ["write", "--key", key, "--value", "v",
                      "--type", "state", "--project-root", str(project)], cwd)
        _run(copied, ["canvas", "create", "--name", canvas,
                      "--project-root", str(project)], cwd)
        hot_args = shlex.split(hot_remedy.replace('"<key>"', _sq(key)))
        hot_args[0] = sys.executable
        focus_args = shlex.split(focus_remedy.replace('"<name>"', _sq(canvas)))
        focus_args[0] = sys.executable
        hot_run = subprocess.run(
            hot_args, capture_output=True, text=True, encoding="utf-8",
            timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())
        focus_run = subprocess.run(
            focus_args, capture_output=True, text=True, encoding="utf-8",
            timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())
        ctx = _payload(_run(copied, ["read", "--context",
                                     "--project-root", str(project)], cwd))
        executes = (hot_run.returncode == 0 and focus_run.returncode == 0
                    and _payload(hot_run).get("hot") == key
                    and _payload(focus_run).get("hot_canvas") == canvas
                    and ctx.get("hot") == key
                    and _canvas_name(ctx.get("hot_canvas")) == canvas)
    ok = (quoted in hot_remedy and quoted in focus_remedy
          and hot_remedy == expected_hot and focus_remedy == expected_focus
          and executes
          and not list(other.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"hot={hot_remedy!r} focus={focus_remedy!r} "
                f"quoted={quoted!r} executes={executes} "
                f"cwd_empty={not list(other.iterdir())}")


def _probe_benign_and_source(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "benign it's project").resolve()
    cwd = _cwd(root, "benign cwd")
    samples = [
        _run(script, ["hot", "--clear", "--project-root", str(project)], cwd),
        _run(script, ["canvas", "focus", "--clear",
                      "--project-root", str(project)], cwd),
        _run(script, ["read", "--context", "--project-root", str(project)], cwd),
    ]
    benign = all(p.returncode == 0 for p in samples) and all(
        "remedy" not in p.stdout and "python3" not in p.stdout
        and "blackboard.py" not in p.stdout and "`" not in p.stdout
        for p in samples)
    source = script.read_text(encoding="utf-8")
    missing = [token for token in REQUIRED_TOKENS if token not in source]
    legacy_bare = (
        '{"ok": False, "error": "hot requires --key or --clear"}'
        not in source
        and '{"ok": False, "error": "canvas-focus requires --name or --clear"}'
        not in source)
    ok = (benign and not missing and legacy_bare
          and not list(cwd.iterdir()))
    return ok, (f"benign={benign} missing={missing} "
                f"legacy_bare={legacy_bare} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _active_script(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    a1 = _run(script, ["hot", "--project-root", str(project_a)], cwd)
    a2 = _run(script, ["hot", "--project-root", str(project_a)], cwd)
    b = _run(script, ["hot", "--project-root", str(project_b)], cwd)
    remedy_a = _payload(a1).get("remedy", "")
    remedy_a2 = _payload(a2).get("remedy", "")
    remedy_b = _payload(b).get("remedy", "")
    tokens_a = shlex.split(remedy_a) if remedy_a else []
    tokens_b = shlex.split(remedy_b) if remedy_b else []
    root_a = str(project_a)
    root_b = str(project_b)
    script_text = str(script.resolve())
    isolated = (root_a in tokens_a and root_b not in tokens_a
                and root_b in tokens_b and root_a not in tokens_b
                and script_text in tokens_a and script_text in tokens_b)
    ok = (a1.returncode == a2.returncode == b.returncode == 1
          and a1.stdout == a2.stdout
          and a1.stdout != b.stdout
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={a1.stdout == a2.stdout} "
                f"differs={a1.stdout != b.stdout} isolated={isolated} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_refusal,
    _probe_execute_refusal,
    _probe_copied_plugin,
    _probe_benign_and_source,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e489-bb-remedy-"))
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
    print("blackboard_cli_refusal_remedy_quoting_root_anchoring_accuracy="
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
