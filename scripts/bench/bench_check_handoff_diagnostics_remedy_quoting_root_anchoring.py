#!/usr/bin/env python3
"""bench_check_handoff_diagnostics_remedy_quoting_root_anchoring — do check-handoff diagnostic remedies run from another cwd?

    python3 scripts/bench/bench_check_handoff_diagnostics_remedy_quoting_root_anchoring.py --samples docs/experiments/E-475/raw/samples.jsonl
    python3 scripts/bench/bench_check_handoff_diagnostics_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-handoff on a fixture with a missing orientation digest, a config dump, a module dump, and an ungrounded router/guest prints exact quoted anchored orient.py, resolve_config.py --key, and blackboard.py read --context commands carrying the spaced/apostrophe plugin paths and resolved project root, with legacy bare wording absent and the caller cwd empty
  2. executing the printed orient, resolve-config, and board-context commands from another spaced cwd returns the digest, resolves the named config key, reads the bounded context, leaves the diagnosed project untouched, and leaves the caller cwd empty
  3. bounded-board-read errors for the raw two-call pair and a digest-first context re-read each anchor the quoted orient.py digest command at the plugin and project root, and that command executes from another spaced cwd
  4. check-handoff.py --project-root forwards a spaced/apostrophe root into the copied plugin's digest, config, and module-dump errors, anchors its own quoted orient.py and resolve_config.py paths, and keeps the remedy-root --help wording
  5. a fully wired fixture emits command-free benign output while the live source carries the anchored helpers and drops the legacy bare strings
  6. repeated checks against two different spaced/apostrophe project roots are byte-identical, anchor every emitted command at its own root, and leave caller cwds empty

`--broken` restores the pre-fix diagnostic remedy shape: bare script
filenames and option snippets (`orient.py`, `resolve_config.py --key`,
`run 'orient.py'`) with no anchored script path, no diagnosed
--project-root, and no quoting; the copied CLI script emits the same bare
snippets.

The metric is `check_handoff_diagnostics_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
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
SCRIPT = ROOT / "scripts" / "check-handoff.py"

_spec = importlib.util.spec_from_file_location("check_handoff_e475", SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

THRESHOLD = (
    "check_handoff_diagnostics_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "check-handoff on a fixture with a missing orientation digest, a config dump, a module dump, and an ungrounded router/guest prints exact quoted anchored orient.py, resolve_config.py --key, and blackboard.py read --context commands carrying the spaced/apostrophe plugin paths and resolved project root, with legacy bare wording absent and the caller cwd empty",
    "executing the printed orient, resolve-config, and board-context commands from another spaced cwd returns the digest, resolves the named config key, reads the bounded context, leaves the diagnosed project untouched, and leaves the caller cwd empty",
    "bounded-board-read errors for the raw two-call pair and a digest-first context re-read each anchor the quoted orient.py digest command at the plugin and project root, and that command executes from another spaced cwd",
    "check-handoff.py --project-root forwards a spaced/apostrophe root into the copied plugin's digest, config, and module-dump errors, anchors its own quoted orient.py and resolve_config.py paths, and keeps the remedy-root --help wording",
    "a fully wired fixture emits command-free benign output while the live source carries the anchored helpers and drops the legacy bare strings",
    "repeated checks against two different spaced/apostrophe project roots are byte-identical, anchor every emitted command at its own root, and leave caller cwds empty",
)

LEGACY_OUTPUT = (
    "(orient.py) — run-openers start from the digest",
    "name the keys with --key (docs/research/B-001)",
    "read targeted (--key)",
    "run 'orient.py'",
    "the digest replaced that pair",
)

LEGACY_SOURCE = (
    "(orient.py) — run-openers start from the digest",
    "name the keys with --key (docs/research/B-001)",
    "read targeted (--key)",
    "run '{BOARD_GROUNDED_MARKER}'",
    "the digest replaced that pair",
)

_BROKEN = False
_ORIG_PLUGIN_CMD = mod._plugin_cmd
_ORIG_BOARD_CMD = mod._board_cmd
_ATTRS = (
    "PLUGIN", "SKILLS", "EXPECTED_POSTS", "PEEK_EXEMPT", "FORWARDERS",
    "DIGEST_FIRST", "EXPECTED_LINKS", "EXPECTED_SUBSCRIPTIONS",
    "SHARED_NAMESPACES",
)
_ORIG_ATTRS = {name: getattr(mod, name) for name in _ATTRS}


def _legacy_plugin_cmd(project_root, script, *args):
    """Pre-fix diagnostic remedy: bare script/options, no root, no quoting."""
    return " ".join([str(script), *[str(arg) for arg in args]])


def _restore() -> None:
    for name, value in _ORIG_ATTRS.items():
        setattr(mod, name, value)
    mod._plugin_cmd = _ORIG_PLUGIN_CMD
    mod._board_cmd = _ORIG_BOARD_CMD


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root: pathlib.Path, name: str = "caller place") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _quote_arg(arg: str) -> str:
    text = str(arg)
    if ("<" in text and ">" in text
            and re.fullmatch(r"[A-Za-z0-9_.:/=|<>-]+", text) is not None):
        return text
    return shlex.quote(text)


def _expected_cmd(plugin: pathlib.Path, project: pathlib.Path,
                  script: str, *args: str) -> str:
    script_path = plugin / script
    root = pathlib.Path(project).resolve()
    return " ".join([
        "python3", shlex.quote(str(script_path)),
        *[_quote_arg(arg) for arg in args],
        "--project-root", shlex.quote(str(root)),
    ])


def _build_plugin(root: pathlib.Path, name: str = "it's my plugin") -> pathlib.Path:
    plugin = (pathlib.Path(root) / name).resolve()
    plugin.mkdir(parents=True)
    for cfg in ("config.toml", "config.user.toml"):
        src = ROOT / cfg
        if src.is_file():
            shutil.copy2(src, plugin / cfg)
    shutil.copytree(
        ROOT / "hooks" / "scripts", plugin / "hooks" / "scripts",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return plugin


def _configure(plugin: pathlib.Path, *, expected_posts: dict,
               peek_exempt: dict, digest_first: tuple,
               skill_texts: dict) -> None:
    skills = plugin / "skills"
    for skill, text in skill_texts.items():
        path = skills / skill
        path.mkdir(parents=True, exist_ok=True)
        (path / "SKILL.md").write_text(text, encoding="utf-8")
    mod.PLUGIN = plugin
    mod.SKILLS = skills
    mod.EXPECTED_POSTS = expected_posts
    mod.PEEK_EXEMPT = peek_exempt
    mod.FORWARDERS = {}
    mod.DIGEST_FIRST = digest_first
    mod.EXPECTED_LINKS = {}
    mod.EXPECTED_SUBSCRIPTIONS = {}
    mod.SHARED_NAMESPACES = {}
    mod._plugin_cmd = _legacy_plugin_cmd if _BROKEN else _ORIG_PLUGIN_CMD
    mod._board_cmd = _ORIG_BOARD_CMD


def _diagnostic_fixture(root: pathlib.Path, *,
                        project_name: str = "it's my project"):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / project_name).resolve()
    project.mkdir(parents=True)
    _configure(
        plugin,
        expected_posts={"opener": [], "dumper": [], "door": [], "guest": []},
        peek_exempt={"opener": "feeder", "dumper": "feeder",
                     "door": "router", "guest": "contributor"},
        digest_first=("opener", "dumper"),
        skill_texts={
            "opener": "## On Activation\n\n1. greet the user\n",
            "dumper": ("## On Activation\n\n"
                       "1. orient.py --project-root {project-root}\n"
                       "2. resolve_config.py --project-root {project-root} "
                       "--module bmm\n"),
            "door": "## On Activation\n\n1. greet the user\n",
            "guest": "## On Activation\n\n1. greet the user\n",
        })
    return plugin, project


def _check(project: pathlib.Path) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = mod.check(project)
    return rc, buf.getvalue()


def _line(out: str, phrase: str) -> str:
    for line in out.splitlines():
        if phrase in line:
            return line
    return ""


def _python_commands(text: str) -> list[str]:
    spans = re.findall(r"`([^`]*)`", text)
    return [span for span in spans if span.startswith("python3 ")]


def _tokens(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _run_tokens(tokens: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    if not tokens:
        raise ValueError("empty command tokens")
    return subprocess.run(tokens, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run_printed(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = _tokens(command)
    if not tokens:
        raise ValueError(f"unparseable command: {command!r}")
    if tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return _run_tokens(tokens, cwd)


def _probe_exact_commands(root):
    plugin, project = _diagnostic_fixture(root)
    cwd = _cwd(root)
    rc, out = _check(project)
    digest_line = _line(out, "opener: activation does not run the orientation digest")
    config_line = _line(out, "dumper: activation reads config with a")
    dump_line = _line(out, "skills/dumper/SKILL.md:4: module dump")
    door_line = _line(out, "door: a router must ground in the board via one call")
    guest_line = _line(out, "guest: a contributor must ground in the board via one call")
    expected_orient = _expected_cmd(
        plugin, project, "hooks/scripts/orient.py")
    expected_config = _expected_cmd(
        plugin, project, "hooks/scripts/resolve_config.py",
        "--key", "<dotted.path>")
    expected_context = _expected_cmd(
        plugin, project, "hooks/scripts/blackboard.py", "read", "--context")
    got_digest = _python_commands(digest_line)
    got_config = _python_commands(config_line)
    got_dump = _python_commands(dump_line)
    got_door = _python_commands(door_line)
    got_guest = _python_commands(guest_line)
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (rc == 1
          and got_digest == [expected_orient]
          and got_config == [expected_config]
          and got_dump == [expected_config]
          and got_door == [expected_orient, expected_context]
          and got_guest == [expected_orient, expected_context]
          and all(expected_orient in line for line in (door_line, guest_line))
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} digest={got_digest!r} config={got_config!r} "
                f"dump={got_dump!r} door={got_door!r} guest={got_guest!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_commands(root):
    plugin, project = _diagnostic_fixture(root)
    _, out = _check(project)
    digest_cmd = (_python_commands(
        _line(out, "opener: activation does not run the orientation digest"))
        or [""])[0]
    config_cmd = (_python_commands(
        _line(out, "dumper: activation reads config with a")) or [""])[0]
    context_cmd = (_python_commands(
        _line(out, "door: a router must ground in the board via one call"))
        or ["", ""])[-1]
    if not (digest_cmd and config_cmd and context_cmd):
        return False, (f"missing commands: digest={digest_cmd!r} "
                       f"config={config_cmd!r} context={context_cmd!r}")
    cwd = _cwd(root, "other cwd")
    orient_proc = _run_printed(digest_cmd, cwd)
    config_proc = _run_printed(
        config_cmd.replace("<dotted.path>", "core.project_name"), cwd)
    context_proc = _run_printed(context_cmd, cwd)
    orient_out = orient_proc.stdout
    try:
        config_payload = json.loads(config_proc.stdout or "{}")
    except json.JSONDecodeError:
        config_payload = {}
    try:
        context_payload = json.loads(context_proc.stdout or "{}")
    except json.JSONDecodeError:
        context_payload = {}
    first_text = (project / "docs" / "experiments").exists()
    ok = (orient_proc.returncode == 0
          and "METODOLOJI orient" in orient_out
          and str(project.resolve()) in orient_out
          and config_proc.returncode == 0
          and config_payload.get("core.project_name") == "unconfigured"
          and context_proc.returncode == 0
          and "focus" in context_payload and "memory" in context_payload
          and not list(cwd.iterdir())
          and not list(project.iterdir())
          and not first_text)
    return ok, (f"orient_rc={orient_proc.returncode} "
                f"config_rc={config_proc.returncode} "
                f"context_rc={context_proc.returncode} "
                f"config_keys={sorted(config_payload)[:3]} "
                f"project_empty={not list(project.iterdir())} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_bounded_reads(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "it's bounded project").resolve()
    project.mkdir()
    _configure(
        plugin,
        expected_posts={"rawdoor": [], "digestdoor": []},
        peek_exempt={"rawdoor": "feeder", "digestdoor": "feeder"},
        digest_first=("digestdoor",),
        skill_texts={
            "rawdoor": ("## On Activation\n\n"
                        "1. orient.py --project-root {project-root}\n"
                        "2. blackboard.py read --context --project-root "
                        "{project-root}\n"
                        "3. blackboard.py handoffs --project-root "
                        "{project-root}\n"),
            "digestdoor": ("## On Activation\n\n"
                           "1. orient.py --project-root {project-root}\n"
                           "2. blackboard.py read --context --project-root "
                           "{project-root}\n"),
        })
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = mod.check_bounded_board_reads(project)
    out = buf.getvalue()
    expected_orient = _expected_cmd(plugin, project, "hooks/scripts/orient.py")
    raw_line = _line(out, "rawdoor: activation spells the raw two-call board read")
    reread_line = _line(out, "digestdoor: opens from the digest and still spells")
    raw_cmds = _python_commands(raw_line)
    reread_cmds = _python_commands(reread_line)
    cwd = _cwd(root, "bounded cwd")
    proc = _run_printed(expected_orient, cwd) if raw_cmds else None
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (rc == 2
          and raw_cmds == [expected_orient]
          and reread_cmds == [expected_orient]
          and proc is not None and proc.returncode == 0
          and str(project.resolve()) in proc.stdout
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} raw={raw_cmds!r} reread={reread_cmds!r} "
                f"exec_rc={proc.returncode if proc else None} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _legacy_script_copy(source: str) -> str:
    if not _BROKEN:
        return source
    pattern = re.compile(
        r"def _plugin_cmd\(.*?\n(?=\n\ndef _board_cmd)", re.S)
    replacement = (
        "def _plugin_cmd(project_root, script, *args):\n"
        "    return \" \".join([str(script), *[str(arg) for arg in args]])\n")
    changed, count = pattern.subn(replacement, source, count=1)
    return changed if count == 1 else source


def _probe_cli_project_root(root):
    plugin = _build_plugin(root, name="it's plugin cli")
    (plugin / "scripts").mkdir(parents=True)
    fake_script = plugin / "scripts" / "check-handoff.py"
    fake_script.write_text(
        _legacy_script_copy(SCRIPT.read_text(encoding="utf-8")),
        encoding="utf-8")
    dev = plugin / "skills" / "dev-story"
    dev.mkdir(parents=True)
    (dev / "SKILL.md").write_text(
        "## On Activation\n\n"
        "1. peek: handoffs --skill dev-story\n"
        "2. close: mirror --key story.x --value y --to code-review "
        "--sender dev-story\n"
        "3. Resolve: resolve_config.py --project-root {project-root} "
        "--module bmm\n",
        encoding="utf-8")
    project = (pathlib.Path(root) / "it's project cli").resolve()
    project.mkdir()
    cwd = _cwd(root, "cli cwd")
    proc = _run_tokens(
        [sys.executable, str(fake_script), "--project-root", str(project)],
        cwd)
    out = proc.stdout + proc.stderr
    expected_orient = _expected_cmd(
        plugin, project, "hooks/scripts/orient.py")
    expected_config = _expected_cmd(
        plugin, project, "hooks/scripts/resolve_config.py",
        "--key", "<dotted.path>")
    digest_cmds = _python_commands(
        _line(out, "dev-story: activation does not run the orientation digest"))
    config_cmds = _python_commands(
        _line(out, "dev-story: activation reads config with a"))
    dump_cmds = _python_commands(
        _line(out, "skills/dev-story/SKILL.md:5: module dump"))
    help_proc = _run_tokens([sys.executable, str(fake_script), "--help"], cwd)
    help_out = help_proc.stdout + help_proc.stderr
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (digest_cmds == [expected_orient]
          and config_cmds == [expected_config]
          and dump_cmds == [expected_config]
          and "--project-root" in help_out
          and "traceability remedies" in help_out
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"digest={digest_cmds!r} config={config_cmds!r} "
                f"dump={dump_cmds!r} root_in_help={'--project-root' in help_out} "
                f"legacy={legacy} rc={proc.returncode}")


def _probe_benign_and_source(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "it's benign project").resolve()
    project.mkdir()
    _configure(
        plugin,
        expected_posts={"opener": [], "dumper": [], "door": [], "guest": []},
        peek_exempt={"opener": "feeder", "dumper": "feeder",
                     "door": "router", "guest": "contributor"},
        digest_first=("opener", "dumper"),
        skill_texts={
            "opener": ("## On Activation\n\n"
                       "1. orient.py --project-root {project-root}\n"),
            "dumper": ("## On Activation\n\n"
                       "1. orient.py --project-root {project-root}\n"
                       "2. resolve_config.py --project-root {project-root} "
                       "--key core.project_name\n"),
            "door": ("## On Activation\n\n"
                     "1. orient.py --project-root {project-root}\n"),
            "guest": ("## On Activation\n\n"
                      "1. blackboard.py read --context --project-root "
                      "{project-root}\n"),
        })
    cwd = _cwd(root, "benign cwd")
    rc, out = _check(project)
    benign_ok = (
        rc == 0
        and "[ERROR]" not in out
        and "grounds in the board (read-only, via 'orient.py')" in out
        and "inherits the invoking run's context with one bounded read" in out
        and "starts from the orientation digest" in out
        and "`" not in out
        and "python3" not in out
        and "--project-root" not in out
        and not list(cwd.iterdir())
    )
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    helpers = all(token in source for token in (
        "def _plugin_cmd(", "def _board_cmd(",
        'return _plugin_cmd(project_root, "hooks/scripts/blackboard.py"',
        "check_digest_first(project_root)",
        "check_targeted_config_reads(project_root)",
        "check_no_module_dump_in_skills(project_root)",
        "check_bounded_board_reads(project_root)"))
    ok = benign_ok and legacy_absent and helpers
    return ok, (f"benign={benign_ok} legacy_absent={legacy_absent} "
                f"helpers={helpers}")


def _probe_two_roots_deterministic(root):
    plugin, project_a = _diagnostic_fixture(
        root, project_name="first it's project")
    project_b = (pathlib.Path(root) / "second project").resolve()
    project_b.mkdir()
    first_rc, first = _check(project_a)
    second_rc, second = _check(project_a)
    third_rc, third = _check(project_b)
    root_a = str(project_a.resolve())
    root_b = str(project_b.resolve())
    commands_a = _python_commands(first)
    commands_b = _python_commands(third)
    repeat_commands = _python_commands(second)
    tokens_a = [_tokens(cmd) for cmd in commands_a]
    tokens_b = [_tokens(cmd) for cmd in commands_b]
    roots_isolated = (
        tokens_a and tokens_b
        and all(root_a in tokens and root_b not in tokens for tokens in tokens_a)
        and all(root_b in tokens and root_a not in tokens for tokens in tokens_b))
    tokens_equal = tokens_a == [_tokens(cmd) for cmd in repeat_commands]
    cwd = _cwd(root, "determinism cwd")
    ok = (first_rc == second_rc == third_rc == 1
          and first == second
          and first != third
          and roots_isolated
          and tokens_equal
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first == second} differs={first != third} "
                f"roots_isolated={roots_isolated} "
                f"tokens_equal={tokens_equal} count={len(commands_a)}")


PROBES = (
    _probe_exact_commands,
    _probe_execute_commands,
    _probe_bounded_reads,
    _probe_cli_project_root,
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
        _restore()
        root = pathlib.Path(tempfile.mkdtemp(prefix="e475-handoff-diag-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            _restore()
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("check_handoff_diagnostics_remedy_quoting_root_anchoring_accuracy="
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
