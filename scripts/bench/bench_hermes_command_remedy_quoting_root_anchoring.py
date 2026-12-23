#!/usr/bin/env python3
"""bench_hermes_command_remedy_quoting_root_anchoring — do Hermes command remedies quote anchored paths?

    python3 scripts/bench/bench_hermes_command_remedy_quoting_root_anchoring.py --samples docs/experiments/E-481/raw/samples.jsonl
    python3 scripts/bench/bench_hermes_command_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. Hermes /metodoloji-add on a spaced/apostrophe project prints the exact quoted anchored external-context finalize command with the resolved root and concrete slug, drops the old bare finalize wording, and leaves the caller cwd empty
  2. executing the printed finalize command from another spaced cwd reaches external-context finalize for the diagnosed draft, refuses the incomplete draft, and leaves both cwds empty
  3. /metodoloji-add with no source keeps its usage line and prints an exact quoted anchored finalize command carrying the quoted root and preserved "<slug>" placeholder
  4. the Hermes orientation digest for a missing gate key prints the quoted anchored run_experiment --init-secret command with no bare slash wording, executes from another spaced cwd in an isolated HOME, and a present key stays command-free
  5. a copied plugin at a spaced/apostrophe path prints and executes its own quoted external-context and run_experiment commands from another spaced cwd
  6. repeated /metodoloji-add runs across two spaced/apostrophe project roots are byte-identical per root, anchor each command at its own root and script path, and the live source keeps the quoting helper while dropping legacy wording

`--broken` restores raw unquoted join commands and the old bare
`run finalize.` / `/metodoloji-verify action=check_secret` wording.

The metric is `hermes_command_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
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
PLUGIN_INIT = ROOT / "__init__.py"
EXTERNAL = ROOT / "scripts" / "external-context.py"
GATE = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
sys.path.insert(0, str(ROOT))

THRESHOLD = "hermes_command_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "Hermes /metodoloji-add on a spaced/apostrophe project prints the exact quoted anchored external-context finalize command with the resolved root and concrete slug, drops the old bare finalize wording, and leaves the caller cwd empty",
    "executing the printed finalize command from another spaced cwd reaches external-context finalize for the diagnosed draft, refuses the incomplete draft, and leaves both cwds empty",
    "/metodoloji-add with no source keeps its usage line and prints an exact quoted anchored finalize command carrying the quoted root and preserved \"<slug>\" placeholder",
    "the Hermes orientation digest for a missing gate key prints the quoted anchored run_experiment --init-secret command with no bare slash wording, executes from another spaced cwd in an isolated HOME, and a present key stays command-free",
    "a copied plugin at a spaced/apostrophe path prints and executes its own quoted external-context and run_experiment commands from another spaced cwd",
    "repeated /metodoloji-add runs across two spaced/apostrophe project roots are byte-identical per root, anchor each command at its own root and script path, and the live source keeps the quoting helper while dropping legacy wording",
)

LEGACY_OUTPUT = (
    "run finalize.",
    "action=check_secret",
)

LEGACY_SOURCE = (
    "Then ask the agent to complete the prepared entry and run finalize.",
    'f"  python3 {script} finalize --project-root {agent_cwd()} --slug {payload[\'slug\']}\\n"',
    "run /metodoloji-verify action=check_secret",
)

_BROKEN = False
_PLUGIN = None
_ORIG_ANCHORED = None
_ORIG_RENDER = None


def _env(extra: dict | None = None) -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "CLAUDE_PLUGIN_ROOT", "METODOLOJI_PLUGIN_ROOT"):
        env.pop(key, None)
    env.update(extra or {})
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _seed_project(project: pathlib.Path) -> pathlib.Path:
    project.mkdir(parents=True, exist_ok=True)
    registry = project / "docs" / "research" / "external"
    registry.mkdir(parents=True, exist_ok=True)
    (registry / "_template.md").write_bytes(
        (ROOT / "templates" / "external-context.md").read_bytes())
    (registry / "README.md").write_bytes(
        (ROOT / "templates" / "external-context-README.md").read_bytes())
    return project


def _source_file(project: pathlib.Path) -> pathlib.Path:
    source = project / "source odd's.md"
    source.write_text("# Source odd\n\nOne observed fact.\n", encoding="utf-8")
    return source


def _load_plugin():
    global _PLUGIN, _ORIG_ANCHORED, _ORIG_RENDER
    if _PLUGIN is None:
        spec = importlib.util.spec_from_file_location(
            "_e481_hermes_plugin", PLUGIN_INIT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _PLUGIN = module
        _ORIG_ANCHORED = module._anchored_command
        _ORIG_RENDER = module._render_digest
    return _PLUGIN


def _install_control(plugin) -> None:
    if not _BROKEN:
        plugin._anchored_command = _ORIG_ANCHORED
        plugin._render_digest = _ORIG_RENDER
        return
    plugin._anchored_command = lambda script, *args: " ".join(
        ["python3", str(pathlib.Path(script).resolve()), *[str(a) for a in args]])
    orig = _ORIG_RENDER

    def broken_render(digest):
        text = orig(digest)
        gate = digest.get("gate_key") or {}
        if gate and not gate.get("present"):
            text = re.sub(
                r"- gate key: MISSING \(run `[^`]*`\)",
                "- gate key: MISSING (run /metodoloji-verify action=check_secret)",
                text)
        return text

    plugin._render_digest = broken_render


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _expected(script: pathlib.Path, *args: str) -> str:
    parts = ["python3", shlex.quote(str(pathlib.Path(script).resolve()))]
    for arg in args:
        text = str(arg)
        if (len(text) >= 2 and text[0] == text[-1] == '"'
                and "<" in text and ">" in text):
            parts.append(text)
        else:
            parts.append(shlex.quote(text))
    return " ".join(parts)


def _draft_slug(text: str) -> str:
    match = re.search(
        r"Prepared external-context draft: docs/research/external/([^/]+)/context\.md",
        text)
    return match.group(1) if match else ""


def _run(command: str, cwd: pathlib.Path,
         extra_env: dict | None = None) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env(extra_env))


def _probe_add_exact(root):
    plugin = _load_plugin()
    _install_control(plugin)
    project = _seed_project(
        (pathlib.Path(root) / "first it's project").resolve())
    cwd = _cwd(root, "caller place")
    plugin.agent_cwd = lambda: str(project)
    out = plugin._command_add(str(_source_file(project)))
    cmds = _commands(out)
    slug = _draft_slug(out)
    expected = _expected(
        EXTERNAL, "finalize", "--project-root", str(project),
        "--slug", slug) if slug else ""
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (len(cmds) == 1
          and bool(slug)
          and cmds[0] == expected
          and shlex.split(cmds[0]) == shlex.split(expected)
          and "--project-root" in cmds[0]
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"slug={slug!r} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_add_execute(root):
    plugin = _load_plugin()
    _install_control(plugin)
    project = _seed_project(
        (pathlib.Path(root) / "exec it's project").resolve())
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "other call cwd")
    plugin.agent_cwd = lambda: str(project)
    out = plugin._command_add(str(_source_file(project)))
    cmds = _commands(out)
    slug = _draft_slug(out)
    if len(cmds) != 1 or not slug:
        return False, f"cmds={cmds!r} slug={slug!r}"
    proc = _run(cmds[0], run_cwd)
    draft_rel = f"docs/research/external/{slug}/context.md"
    body = proc.stdout + proc.stderr
    ok = (proc.returncode == 1
          and f"Not registered: {draft_rel}" in body
          and "finalize" in body
          and (project / draft_rel).is_file()
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} draft_seen={f'Not registered: {draft_rel}' in body} "
                f"run_cwd_empty={not list(run_cwd.iterdir())} "
                f"caller_empty={not list(cwd.iterdir())}")


def _probe_usage(root):
    plugin = _load_plugin()
    _install_control(plugin)
    project = _seed_project(
        (pathlib.Path(root) / "usage it's project").resolve())
    cwd = _cwd(root, "usage cwd")
    plugin.agent_cwd = lambda: str(project)
    out = plugin._command_add("")
    cmds = _commands(out)
    expected = _expected(
        EXTERNAL, "finalize", "--project-root", str(project),
        "--slug", '"<slug>"')
    tokens = shlex.split(cmds[0]) if len(cmds) == 1 else []
    ok = (out.startswith("Usage: /metodoloji-add ")
          and len(cmds) == 1
          and cmds[0] == expected
          and '"<slug>"' in cmds[0]
          and tokens[-2:] == ["--slug", "<slug>"]
          and "run finalize." not in out
          and not list(cwd.iterdir()))
    return ok, (f"cmds={cmds!r} expected={expected!r} "
                f"tokens_tail={tokens[-3:]!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_digest_key(root):
    plugin = _load_plugin()
    _install_control(plugin)
    project = _seed_project(
        (pathlib.Path(root) / "digest it's project").resolve())
    cwd = _cwd(root, "digest caller")
    run_cwd = _cwd(root, "digest run cwd")
    home = _cwd(root, "home it's")
    missing = plugin._render_digest({
        "project_root": str(project), "plugin_version": "9.9.9",
        "records": {}, "gate_key": {"present": False}})
    cmds = _commands(missing)
    expected = _expected(GATE, "--init-secret")
    present = plugin._render_digest({
        "project_root": str(project), "plugin_version": "9.9.9",
        "records": {}, "gate_key": {"present": True}})
    proc = _run(cmds[0], run_cwd, {"HOME": str(home)}) if len(cmds) == 1 else None
    key_ok = bool(proc and proc.returncode == 0
                  and (home / ".metodoloji" / "gate-key").is_file())
    present_clean = ("gate key: present" in present
                     and "`" not in present
                     and "python3" not in present
                     and "--init-secret" not in present)
    ok = (len(cmds) == 1
          and cmds[0] == expected
          and not any(phrase in missing for phrase in LEGACY_OUTPUT)
          and key_ok
          and present_clean
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"cmds={cmds!r} expected={expected!r} key_ok={key_ok} "
                f"present_clean={present_clean} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _break_source(source: str) -> str:
    old = (
        '    parts = ["python3", shlex.quote(str(Path(script).resolve()))]\n'
        "    for arg in args:\n"
        "        text = str(arg)\n"
        "        if len(text) >= 2 and text[0] == text[-1] == '\"' and \"<\" in text and \">\" in text:\n"
        "            parts.append(text)\n"
        "        else:\n"
        "            parts.append(shlex.quote(text))\n"
        "    return \" \".join(parts)\n")
    new = (
        '    return " ".join(["python3", str(Path(script).resolve())] '
        '+ [str(a) for a in args])\n')
    if old not in source:
        raise AssertionError("could not rewrite _anchored_command for --broken")
    return source.replace(old, new, 1)


def _build_plugin_copy(root: pathlib.Path) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    (plugin / "scripts").mkdir(parents=True)
    for rel in ("__init__.py", "hermes_adapter.py", "hermes_tools.py",
                "plugin.yaml"):
        shutil.copy2(ROOT / rel, plugin / rel)
    for rel in ("external-context.py", "external_context_common.py"):
        shutil.copy2(ROOT / "scripts" / rel, plugin / "scripts" / rel)
    (plugin / "templates").mkdir(parents=True)
    for rel in ("external-context.md", "external-context-README.md"):
        shutil.copy2(ROOT / "templates" / rel, plugin / "templates" / rel)
    gate_copy = (plugin / "skills" / "research-experiment" / "scripts")
    gate_copy.mkdir(parents=True)
    shutil.copy2(GATE, gate_copy / "run_experiment.py")
    shutil.copytree(
        ROOT / "hooks" / "engine", plugin / "hooks" / "engine",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if _BROKEN:
        init = plugin / "__init__.py"
        init.write_text(
            _break_source(init.read_text(encoding="utf-8")), encoding="utf-8")
    return plugin


def _run_copied(plugin: pathlib.Path, project: pathlib.Path,
                action: str, arg: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    code = (
        "import importlib.util, json, sys\n"
        "root, project, action, arg = sys.argv[1:5]\n"
        "sys.path.insert(0, root)\n"
        "spec = importlib.util.spec_from_file_location('copied_plugin', root + '/__init__.py')\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "mod.agent_cwd = lambda: project\n"
        "if action == 'add':\n"
        "    print(mod._command_add(arg))\n"
        "elif action == 'digest':\n"
        "    print(mod._render_digest({'project_root': project, 'plugin_version': '9.9.9',\n"
        "          'records': {}, 'gate_key': {'present': arg == 'present'}}))\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code, str(plugin), str(project), action, arg],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_copied_plugin(root):
    plugin_dir = _build_plugin_copy(root)
    project = _seed_project(
        (pathlib.Path(root) / "copy it's project").resolve())
    caller = _cwd(root, "copy caller")
    run_cwd = _cwd(root, "copy run cwd")
    home = _cwd(root, "copy home it's")
    source = _source_file(project)
    proc = _run_copied(plugin_dir, project, "add", str(source), caller)
    add_out = proc.stdout
    cmds = _commands(add_out)
    slug = _draft_slug(add_out)
    copied_external = plugin_dir / "scripts" / "external-context.py"
    expected_add = _expected(
        copied_external, "finalize", "--project-root", str(project),
        "--slug", slug) if slug else ""
    dig = _run_copied(plugin_dir, project, "digest", "missing", caller)
    digest_cmds = _commands(dig.stdout)
    copied_gate = (plugin_dir / "skills" / "research-experiment" / "scripts"
                   / "run_experiment.py")
    expected_key = _expected(copied_gate, "--init-secret")
    finalized = _run(cmds[0], run_cwd) if len(cmds) == 1 else None
    key_run = (_run(digest_cmds[0], run_cwd, {"HOME": str(home)})
               if len(digest_cmds) == 1 else None)
    draft_rel = f"docs/research/external/{slug}/context.md" if slug else ""
    ok = (proc.returncode == 0
          and dig.returncode == 0
          and len(cmds) == 1
          and cmds[0] == expected_add
          and len(digest_cmds) == 1
          and digest_cmds[0] == expected_key
          and bool(finalized and finalized.returncode == 1
                   and f"Not registered: {draft_rel}" in
                   (finalized.stdout + finalized.stderr))
          and bool(key_run and key_run.returncode == 0
                   and (home / ".metodoloji" / "gate-key").is_file())
          and not list(caller.iterdir())
          and not list(run_cwd.iterdir()))
    return ok, (f"add={cmds!r} expected_add={expected_add!r} "
                f"digest={digest_cmds!r} expected_key={expected_key!r} "
                f"finalize_rc={finalized.returncode if finalized else None} "
                f"key_rc={key_run.returncode if key_run else None} "
                f"caller_empty={not list(caller.iterdir())} "
                f"run_empty={not list(run_cwd.iterdir())}")


def _reset_registry(project: pathlib.Path) -> None:
    registry = project / "docs" / "research" / "external"
    for child in registry.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
    (registry / "README.md").write_bytes(
        (ROOT / "templates" / "external-context-README.md").read_bytes())


def _probe_two_roots_and_source(root):
    plugin = _load_plugin()
    _install_control(plugin)
    project_a = _seed_project(
        (pathlib.Path(root) / "first it's project").resolve())
    project_b = _seed_project(
        (pathlib.Path(root) / "second it's project").resolve())
    cwd_a = _cwd(root, "det caller a")
    cwd_b = _cwd(root, "det caller b")
    plugin.agent_cwd = lambda: str(project_a)
    first = plugin._command_add(str(_source_file(project_a)))
    _reset_registry(project_a)
    second = plugin._command_add(str(_source_file(project_a)))
    plugin.agent_cwd = lambda: str(project_b)
    third = plugin._command_add(str(_source_file(project_b)))
    cmds_a = _commands(first)
    cmds_b = _commands(third)
    tokens_a = shlex.split(cmds_a[0]) if len(cmds_a) == 1 else []
    tokens_b = shlex.split(cmds_b[0]) if len(cmds_b) == 1 else []
    script = str(EXTERNAL.resolve())
    isolated = (str(project_a) in tokens_a and str(project_b) not in tokens_a
                and str(project_b) in tokens_b and str(project_a) not in tokens_b
                and script in tokens_a and script in tokens_b)
    source = PLUGIN_INIT.read_text(encoding="utf-8")
    helpers = all(token in source for token in (
        "def _anchored_command(script: Path, *args: str) -> str:",
        "shlex.quote(str(Path(script).resolve()))",
        "_anchored_command(gate_script, \"--init-secret\")",
        "script, \"finalize\", \"--project-root\", str(project_root),",
    ))
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    ok = (first == second
          and first != third
          and isolated
          and helpers and legacy_absent
          and not list(cwd_a.iterdir()) and not list(cwd_b.iterdir()))
    return ok, (f"repeat_equal={first == second} differs={first != third} "
                f"isolated={isolated} helpers={helpers} "
                f"legacy_absent={legacy_absent} "
                f"cwd_empty={not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())}")


PROBES = (
    _probe_add_exact,
    _probe_add_execute,
    _probe_usage,
    _probe_digest_key,
    _probe_copied_plugin,
    _probe_two_roots_and_source,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e481-hermes-remedy-"))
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
    print("hermes_command_remedy_quoting_root_anchoring_accuracy="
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
