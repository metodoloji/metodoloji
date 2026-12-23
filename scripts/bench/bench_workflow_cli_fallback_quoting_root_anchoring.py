#!/usr/bin/env python3
"""bench_workflow_cli_fallback_quoting_root_anchoring — does workflow's import-failure remedy stay runnable?

    python3 scripts/bench/bench_workflow_cli_fallback_quoting_root_anchoring.py --samples docs/experiments/E-478/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_cli_fallback_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. when the engine utils import fails, cli_command emits an exact shlex-quoted workflow.py command anchored at this plugin's own script path and resolved project root, preserving placeholder tokens and dropping the bare unquoted wording
  2. the fallback-printed status command executes from another spaced/apostrophe cwd against the diagnosed spaced/apostrophe project, prints its JSON, and leaves the caller cwd empty
  3. the no-workflow story refusal built under the import-failure path carries exact quoted adopt and list commands that parse and execute from another spaced cwd while gain-free ghost refusals stay command-free
  4. the fallback command equals the canonical plugin_project_cmd output for the same spaced/apostrophe root and arguments, including quoted script, quoted root, and readable placeholders
  5. clean success output stays command-free, and source keeps the quoted script-anchored fallback helper while dropping the legacy bare join
  6. repeated fallback commands across two spaced/apostrophe roots are byte-identical, anchor each command at its own root, and leave caller cwds empty

`--broken` replaces the fallback helper with the pre-fix unquoted
`workflow.py <verb> ... --project-root <root>` join with no anchored script
path and no quoting.

The metric is `workflow_cli_fallback_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import builtins
import contextlib
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from hooks.workflow import engine as engine_mod  # noqa: E402

THRESHOLD = "workflow_cli_fallback_quoting_root_anchoring_accuracy == 1.0"
WORKFLOW = ROOT / "hooks" / "scripts" / "workflow.py"
LEGACY = "return \"workflow.py \" + \" \".join([*args, \"--project-root\", str(project_root)])"

PROBE_NAMES = (
    "when the engine utils import fails, cli_command emits an exact shlex-quoted workflow.py command anchored at this plugin's own script path and resolved project root, preserving placeholder tokens and dropping the bare unquoted wording",
    "the fallback-printed status command executes from another spaced/apostrophe cwd against the diagnosed spaced/apostrophe project, prints its JSON, and leaves the caller cwd empty",
    "the no-workflow story refusal built under the import-failure path carries exact quoted adopt and list commands that parse and execute from another spaced cwd while gain-free ghost refusals stay command-free",
    "the fallback command equals the canonical plugin_project_cmd output for the same spaced/apostrophe root and arguments, including quoted script, quoted root, and readable placeholders",
    "clean success output stays command-free, and source keeps the quoted script-anchored fallback helper while dropping the legacy bare join",
    "repeated fallback commands across two spaced/apostrophe roots are byte-identical, anchor each command at its own root, and leave caller cwds empty",
)

_BROKEN = False
_ORIG_FALLBACK = engine_mod._fallback_cli_command


def _legacy_fallback(project_root: str, *args: str) -> str:
    return "workflow.py " + " ".join([*args, "--project-root", str(project_root)])


def _install_control():
    engine_mod._fallback_cli_command = (
        _legacy_fallback if _BROKEN else _ORIG_FALLBACK)


@contextlib.contextmanager
def _blocked_utils():
    """Make the plugin_project_cmd import raise so cli_command takes its fallback."""
    real_import = builtins.__import__

    def blocked(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "hooks.engine.modules.utils":
            raise ImportError("blocked for fallback probe")
        return real_import(name, globals, locals, fromlist, level)

    builtins.__import__ = blocked
    try:
        yield
    finally:
        builtins.__import__ = real_import


def _spec() -> dict:
    return {
        "id": "demo",
        "title": "demo flow",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md",
                          "contains": ["A1"]},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _expected(project_root, *args: str) -> str:
    import re

    def _quote(arg: str) -> str:
        text = str(arg)
        if ("<" in text and ">" in text
                and re.fullmatch(r"[A-Za-z0-9_.:/=|<>-]+", text) is not None):
            return text
        return shlex.quote(text)

    return " ".join([
        "python3", shlex.quote(str(WORKFLOW)),
        *[_quote(a) for a in args],
        "--project-root", shlex.quote(str(project_root)),
    ])


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_exact_quoted_commands(root):
    project = (pathlib.Path(root) / "first it's project").resolve()
    engine_mod.create(str(project), _spec(), slug="demo")
    cwd = _cwd(root, "caller cwd")
    with _blocked_utils():
        status = engine_mod.cli_command(str(project), "status", "--slug", "demo")
        placeholder = engine_mod.cli_command(
            str(project), "status", "--slug", "<slug>")
        adopt = engine_mod.cli_command(str(project), "adopt", "--story", "S-017")
    expected_status = _expected(project, "status", "--slug", "demo")
    expected_placeholder = _expected(project, "status", "--slug", "<slug>")
    expected_adopt = _expected(project, "adopt", "--story", "S-017")
    parsed = shlex.split(status)
    ok = (status == expected_status
          and placeholder == expected_placeholder
          and adopt == expected_adopt
          and not status.startswith("workflow.py ")
          and parsed == ["python3", str(WORKFLOW), "status", "--slug", "demo",
                         "--project-root", str(project)]
          and "<slug>" in placeholder and "'<slug>'" not in placeholder
          and "--project-root " + str(project) not in status
          and not list(cwd.iterdir()))
    return ok, (f"status={status!r} placeholder={placeholder!r} "
                f"expected_status={expected_status!r} adopt={adopt!r} "
                f"tokens={parsed!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_from_spaced_cwd(root):
    project = (pathlib.Path(root) / "first it's project").resolve()
    engine_mod.create(str(project), _spec(), slug="demo")
    other = _cwd(root, "other it's cwd")
    with _blocked_utils():
        command = engine_mod.cli_command(str(project), "status", "--slug", "demo")
    proc = _run(command, other)
    data = json.loads(proc.stdout) if proc.returncode == 0 else {}
    ok = (proc.returncode == 0 and data.get("slug") == "demo"
          and not proc.stderr.strip()
          and not list(other.iterdir()))
    return ok, (f"command={command!r} rc={proc.returncode} slug={data.get('slug')!r} "
                f"stderr={proc.stderr.strip()!r} cwd_empty={not list(other.iterdir())}")


def _probe_refusal_fallback_commands(root):
    project = (pathlib.Path(root) / "refusal it's project").resolve()
    project.mkdir(parents=True, exist_ok=True)
    engine_mod.create(str(project), _spec(), slug="demo")
    other = _cwd(root, "refusal run cwd")
    with _blocked_utils():
        refusal = engine_mod.status(str(project), "S-017")
        ghost = engine_mod.status(str(project), "ghost")
    error = refusal.get("error", "")
    expected_adopt = _expected(project, "adopt", "--story", "S-017")
    expected_list = _expected(project, "list")
    listing = _run(expected_list, other)
    ok = (refusal.get("ok") is False
          and "no workflow 'S-017'" in error
          and expected_adopt in error
          and expected_list in error
          and not error.startswith("workflow.py ")
          and "`workflow.py adopt" not in error
          and "`workflow.py list" not in error
          and ghost.get("error") == "no workflow 'ghost'."
          and "`" not in ghost.get("error", "")
          and listing.returncode == 0
          and json.loads(listing.stdout).get("ok") is True
          and not list(other.iterdir()))
    return ok, (f"error={error!r} ghost={ghost.get('error')!r} "
                f"list_rc={listing.returncode} cwd_empty={not list(other.iterdir())}")


def _probe_matches_canonical(root):
    from hooks.engine.modules.utils import plugin_project_cmd
    project = (pathlib.Path(root) / "canon it's project").resolve()
    args = ("complete", "--slug", "it's run", "--stage", "<stage>")
    with _blocked_utils():
        fallback = engine_mod.cli_command(str(project), *args)
    canonical = plugin_project_cmd("hooks/scripts/workflow.py", str(project), *args)
    ok = (fallback == canonical
          and "<stage>" in fallback and "'<stage>'" not in fallback
          and "'it'\"'\"'s run'" in fallback
          and shlex.split(fallback) == [
              "python3", str(WORKFLOW), "complete", "--slug", "it's run",
              "--stage", "<stage>", "--project-root", str(project)])
    return ok, (f"fallback={fallback!r} canonical={canonical!r} "
                f"equal={fallback == canonical}")


def _probe_benign_and_source(root):
    project = (pathlib.Path(root) / "benign it's project").resolve()
    project.mkdir(parents=True, exist_ok=True)
    engine_mod.create(str(project), _spec(), slug="demo")
    other = _cwd(root, "benign cwd")
    with _blocked_utils():
        command = engine_mod.cli_command(str(project), "status", "--slug", "demo")
    proc = _run(command, other)
    out = proc.stdout + proc.stderr
    benign = (proc.returncode == 0 and "`" not in out
              and "python3" not in out and "workflow.py" not in out
              and not list(other.iterdir()))
    source = (ROOT / "hooks" / "workflow" / "engine.py").read_text(encoding="utf-8")
    ok = (benign
          and LEGACY not in source
          and "def _fallback_cli_command" in source
          and "shlex.quote(str(workflow))" in source
          and 'parents[1] / "scripts" / "workflow.py"' in source
          and "return _fallback_cli_command(project_root, *args)" in source
          and _expected(project, "status", "--slug", "demo") == command)
    return ok, (f"benign={benign} legacy_absent={LEGACY not in source} "
                f"rc={proc.returncode}")


def _probe_two_roots_deterministic(root):
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    project_a.mkdir(parents=True, exist_ok=True)
    project_b.mkdir(parents=True, exist_ok=True)
    cwd = _cwd(root, "determinism cwd")
    for project in (project_a, project_b):
        engine_mod.create(str(project), _spec(), slug="demo")
    with _blocked_utils():
        first = engine_mod.cli_command(str(project_a), "status", "--slug", "demo")
        second = engine_mod.cli_command(str(project_a), "status", "--slug", "demo")
        third = engine_mod.cli_command(str(project_b), "status", "--slug", "demo")
    tokens_a = shlex.split(first)
    tokens_b = shlex.split(third)
    isolated = (str(project_a) in tokens_a and str(project_b) not in tokens_a
                and str(project_b) in tokens_b and str(project_a) not in tokens_b)
    ok = (first == second and first != third and isolated
          and str(WORKFLOW) in tokens_a and str(WORKFLOW) in tokens_b
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first == second} differs={first != third} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_quoted_commands,
    _probe_execute_from_spaced_cwd,
    _probe_refusal_fallback_commands,
    _probe_matches_canonical,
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
    _install_control()
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e478-workflow-fallback-"))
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
    engine_mod._fallback_cli_command = _ORIG_FALLBACK
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("workflow_cli_fallback_quoting_root_anchoring_accuracy="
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
