#!/usr/bin/env python3
"""bench_check_handoff_traceability_remedy_quoting_root_anchoring — do check-handoff traceability remedies run from another cwd?

    python3 scripts/bench/bench_check_handoff_traceability_remedy_quoting_root_anchoring.py --samples docs/experiments/E-473/raw/samples.jsonl
    python3 scripts/bench/bench_check_handoff_traceability_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-handoff on a fixture with a missing graph edge and a missing subscription prints exact quoted anchored blackboard.py link and subscribe commands carrying the spaced/apostrophe plugin script path and resolved project root, with legacy bare wording absent and the caller cwd empty
  2. executing the printed link and subscribe commands from another spaced cwd after replacing the link placeholders writes the exact graph edge and subscription to the diagnosed project board and leaves the caller cwd empty
  3. multiple missing graph edges and subscriptions are joined with ' ; ' into independently parseable quoted commands, and executing all of them records every edge and subscription on the diagnosed board
  4. check-handoff.py --project-root forwards a spaced/apostrophe root into the copied plugin's traceability warnings, anchors its own quoted blackboard.py path, and advertises the remedy root in --help
  5. a fully wired fixture emits command-free benign output while the live check-handoff source carries the anchored helpers and drops the legacy bare remedy strings
  6. repeated checks against two different spaced/apostrophe project roots are byte-identical, anchor each warning at its own root, and leave caller cwds empty

`--broken` restores the pre-fix traceability remedy shape: bare
`link --a <run-key> ...` and `subscribe --watcher ...` option templates with no
anchored blackboard.py path, no diagnosed --project-root, and no argument
quoting; the copied CLI script emits the same bare commands.

The metric is `check_handoff_traceability_remedy_quoting_root_anchoring_accuracy`.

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
BLACKBOARD = ROOT / "hooks" / "scripts" / "blackboard.py"
ENGINE_MODULES = ROOT / "hooks" / "engine" / "modules"

_spec = importlib.util.spec_from_file_location("check_handoff_e473", SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

THRESHOLD = (
    "check_handoff_traceability_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "check-handoff on a fixture with a missing graph edge and a missing subscription prints exact quoted anchored blackboard.py link and subscribe commands carrying the spaced/apostrophe plugin script path and resolved project root, with legacy bare wording absent and the caller cwd empty",
    "executing the printed link and subscribe commands from another spaced cwd after replacing the link placeholders writes the exact graph edge and subscription to the diagnosed project board and leaves the caller cwd empty",
    "multiple missing graph edges and subscriptions are joined with ' ; ' into independently parseable quoted commands, and executing all of them records every edge and subscription on the diagnosed board",
    "check-handoff.py --project-root forwards a spaced/apostrophe root into the copied plugin's traceability warnings, anchors its own quoted blackboard.py path, and advertises the remedy root in --help",
    "a fully wired fixture emits command-free benign output while the live check-handoff source carries the anchored helpers and drops the legacy bare remedy strings",
    "repeated checks against two different spaced/apostrophe project roots are byte-identical, anchor each warning at its own root, and leave caller cwds empty",
)

LEGACY_OUTPUT = (
    "trace the relay with 'link --a <run-key>",
    "run 'subscribe --watcher",
    "--relation <informs|constrains|validates>'",
    "--channel <c>'",
)

_BROKEN = False
_ORIG_BOARD_CMD = mod._board_cmd
_ATTRS = (
    "PLUGIN", "SKILLS", "EXPECTED_POSTS", "PEEK_EXEMPT", "FORWARDERS",
    "DIGEST_FIRST", "EXPECTED_LINKS", "EXPECTED_SUBSCRIPTIONS",
)
_ORIG_ATTRS = {name: getattr(mod, name) for name in _ATTRS}


def _legacy_board_cmd(project_root, *args):
    """Pre-fix traceability remedy: bare options, no script, no root, no quoting."""
    return " ".join(str(arg) for arg in args)


def _restore() -> None:
    for name, value in _ORIG_ATTRS.items():
        setattr(mod, name, value)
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
                  *args: str) -> str:
    script = plugin / "hooks" / "scripts" / "blackboard.py"
    root = pathlib.Path(project).resolve()
    return " ".join([
        "python3", shlex.quote(str(script)),
        *[_quote_arg(arg) for arg in args],
        "--project-root", shlex.quote(str(root)),
    ])


def _build_plugin(root: pathlib.Path, name: str = "it's my plugin") -> pathlib.Path:
    plugin = (pathlib.Path(root) / name).resolve()
    plugin.mkdir(parents=True)
    hooks = plugin / "hooks" / "scripts"
    hooks.mkdir(parents=True)
    shutil.copy2(BLACKBOARD, hooks / "blackboard.py")
    shutil.copytree(
        ENGINE_MODULES, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return plugin


def _configure(plugin: pathlib.Path, *, edges: tuple, subscriptions: tuple,
               skill_text: str) -> None:
    skills = plugin / "skills"
    producer = skills / "producer"
    nxt = skills / "next"
    producer.mkdir(parents=True, exist_ok=True)
    nxt.mkdir(parents=True, exist_ok=True)
    (producer / "SKILL.md").write_text(skill_text, encoding="utf-8")
    (nxt / "SKILL.md").write_text("terminal skill, consumes the baton\n",
                                  encoding="utf-8")
    mod.PLUGIN = plugin
    mod.SKILLS = skills
    mod.EXPECTED_POSTS = {"producer": ["next"], "next": []}
    mod.PEEK_EXEMPT = {"next": "terminal"}
    mod.FORWARDERS = {}
    mod.DIGEST_FIRST = ()
    mod.EXPECTED_LINKS = {"producer": edges}
    mod.EXPECTED_SUBSCRIPTIONS = {"producer": subscriptions}
    mod._board_cmd = _legacy_board_cmd if _BROKEN else _ORIG_BOARD_CMD


def _skill_text(edge_lines: tuple = (), sub_lines: tuple = ()) -> str:
    text = ("peek: handoffs --skill producer\n"
            "close: mirror --key x --value y --to next\n")
    for line in edge_lines:
        text += f"trace: {line}\n"
    for line in sub_lines:
        text += f"watch: {line}\n"
    return text


def _check(project: pathlib.Path) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = mod.check(project)
    return rc, buf.getvalue()


def _warning_line(out: str, phrase: str) -> str:
    for line in out.splitlines():
        if phrase in line:
            return line
    return ""


def _backtick(line: str) -> str:
    match = re.search(r"`([^`]*)`", line)
    return match.group(1) if match else ""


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


def _read_board(script: pathlib.Path, project: pathlib.Path,
                cwd: pathlib.Path) -> dict:
    proc = _run_tokens(
        [sys.executable, str(script), "read", "--project-root", str(project)],
        cwd)
    if proc.returncode != 0:
        raise AssertionError(f"board read failed: {proc.stderr[:200]}")
    return json.loads(proc.stdout)


def _fixture(root: pathlib.Path, *, project_name: str = "it's my project",
             edges: tuple = (("x.", "y.", "informs"),),
             subscriptions: tuple = (("x.*", "session"),),
             wired: bool = False):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / project_name).resolve()
    project.mkdir(parents=True)
    edge_lines = tuple(
        f"link --a {src}1 --b {dst}1 --relation {rel}"
        for src, dst, rel in edges) if wired else ()
    sub_lines = tuple(
        f'subscribe --watcher producer --pattern "{pat}" --channel {chan}'
        for pat, chan in subscriptions) if wired else ()
    _configure(plugin, edges=edges, subscriptions=subscriptions,
               skill_text=_skill_text(edge_lines, sub_lines))
    return plugin, project


def _probe_exact_commands(root):
    plugin, project = _fixture(root)
    cwd = _cwd(root)
    rc, out = _check(project)
    link_line = _warning_line(out, "close-out graph edge missing")
    sub_line = _warning_line(out, "change-radar subscription missing")
    expected_link = _expected_cmd(
        plugin, project, "link", "--a", "<run-key>", "--b", "<next-run-key>",
        "--relation", "informs")
    expected_sub = _expected_cmd(
        plugin, project, "subscribe", "--watcher", "producer",
        "--pattern", "x.*", "--channel", "session")
    link_cmd = _backtick(link_line)
    sub_cmd = _backtick(sub_line)
    link_tokens = _tokens(link_cmd)
    sub_tokens = _tokens(sub_cmd)
    script = str(plugin / "hooks" / "scripts" / "blackboard.py")
    root = str(project.resolve())
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (rc == 0
          and link_cmd == expected_link
          and sub_cmd == expected_sub
          and script in link_tokens and script in sub_tokens
          and root in link_tokens and root in sub_tokens
          and "--project-root" in link_tokens
          and "--project-root" in sub_tokens
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} link={link_cmd!r} sub={sub_cmd!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_commands(root):
    plugin, project = _fixture(root)
    _, out = _check(project)
    link_cmd = _backtick(_warning_line(out, "close-out graph edge missing"))
    sub_cmd = _backtick(_warning_line(out, "change-radar subscription missing"))
    if not link_cmd or not sub_cmd:
        return False, f"missing commands: link={link_cmd!r} sub={sub_cmd!r}"
    link_concrete = (link_cmd.replace("<run-key>", "prd.acme")
                     .replace("<next-run-key>", "ux.acme"))
    cwd = _cwd(root, "other cwd")
    link_proc = _run_printed(link_concrete, cwd)
    sub_proc = _run_printed(sub_cmd, cwd)
    board = _read_board(plugin / "hooks" / "scripts" / "blackboard.py",
                        project, cwd)
    links = board.get("links", [])
    subs = board.get("subscriptions", [])
    has_link = any(item.get("a") == "prd.acme" and item.get("b") == "ux.acme"
                   and item.get("relation") == "informs" for item in links)
    has_sub = any(item.get("watcher") == "producer"
                  and item.get("pattern") == "x.*"
                  and item.get("channel") == "session" for item in subs)
    ok = (link_proc.returncode == 0 and sub_proc.returncode == 0
          and has_link and has_sub
          and not list(cwd.iterdir())
          and (project / ".metodoloji").is_dir())
    return ok, (f"link_rc={link_proc.returncode} sub_rc={sub_proc.returncode} "
                f"has_link={has_link} has_sub={has_sub} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_multiple_commands(root):
    edges = (("x.", "y.", "informs"), ("x.", "z.", "validates"))
    subs = (("x.*", "session"), ("y.*", "stop"))
    plugin, project = _fixture(
        root, project_name="it's multi project", edges=edges,
        subscriptions=subs)
    _, out = _check(project)
    link_joined = _backtick(_warning_line(out, "close-out graph edge missing"))
    sub_joined = _backtick(
        _warning_line(out, "change-radar subscription missing"))
    expected_links = [
        _expected_cmd(plugin, project, "link", "--a", "<run-key>",
                      "--b", "<next-run-key>", "--relation", rel)
        for _, _, rel in edges
    ]
    expected_subs = [
        _expected_cmd(plugin, project, "subscribe", "--watcher", "producer",
                      "--pattern", pat, "--channel", chan)
        for pat, chan in subs
    ]
    link_cmds = link_joined.split(" ; ") if link_joined else []
    sub_cmds = sub_joined.split(" ; ") if sub_joined else []
    if link_cmds != expected_links or sub_cmds != expected_subs:
        return False, (f"link_cmds={link_cmds!r} sub_cmds={sub_cmds!r}")
    cwd = _cwd(root, "multi cwd")
    concretes = [
        link_cmds[0].replace("<run-key>", "prd.one")
        .replace("<next-run-key>", "ux.one"),
        link_cmds[1].replace("<run-key>", "prd.two")
        .replace("<next-run-key>", "architecture.two"),
    ]
    procs = [_run_printed(cmd, cwd) for cmd in [*concretes, *sub_cmds]]
    board = _read_board(plugin / "hooks" / "scripts" / "blackboard.py",
                        project, cwd)
    links = {(i.get("a"), i.get("b"), i.get("relation"))
             for i in board.get("links", [])}
    subs_got = {(i.get("watcher"), i.get("pattern"), i.get("channel"))
                for i in board.get("subscriptions", [])}
    want_links = {("prd.one", "ux.one", "informs"),
                  ("prd.two", "architecture.two", "validates")}
    want_subs = {("producer", "x.*", "session"),
                 ("producer", "y.*", "stop")}
    ok = (all(p.returncode == 0 for p in procs)
          and links == want_links and subs_got == want_subs
          and not list(cwd.iterdir()))
    return ok, (f"rcs={[p.returncode for p in procs]} links={sorted(links)} "
                f"subs={sorted(subs_got)}")


def _legacy_script_copy(source: str) -> str:
    if not _BROKEN:
        return source
    pattern = re.compile(
        r"def _board_cmd\(.*?\n(?=\n\ndef activation_body)", re.S)
    replacement = (
        "def _board_cmd(project_root, *args):\n"
        "    return \" \".join(str(arg) for arg in args)\n")
    changed, count = pattern.subn(replacement, source, count=1)
    return changed if count == 1 else source


def _probe_cli_project_root(root):
    plugin = (pathlib.Path(root) / "it's my plugin cli").resolve()
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    shutil.copy2(BLACKBOARD, plugin / "hooks" / "scripts" / "blackboard.py")
    fake_script = plugin / "scripts" / "check-handoff.py"
    fake_script.write_text(
        _legacy_script_copy(SCRIPT.read_text(encoding="utf-8")),
        encoding="utf-8")
    arch = plugin / "skills" / "architecture"
    arch.mkdir(parents=True)
    real_arch = (ROOT / "skills" / "architecture" / "SKILL.md").read_text(
        encoding="utf-8")
    stripped = (real_arch.replace("link --a", "link --REMOVED")
                .replace("subscribe --watcher", "subscribe --REMOVED"))
    (arch / "SKILL.md").write_text(stripped, encoding="utf-8")
    project = (pathlib.Path(root) / "it's project cli").resolve()
    project.mkdir()
    cwd = _cwd(root, "cli cwd")
    proc = _run_tokens(
        [sys.executable, str(fake_script), "--project-root", str(project)],
        cwd)
    out = proc.stdout + proc.stderr
    link_line = _warning_line(out, "architecture: close-out graph edge missing")
    sub_line = _warning_line(
        out, "architecture: change-radar subscription missing")
    link_cmd = _backtick(link_line)
    sub_cmd = _backtick(sub_line)
    link_tokens = _tokens(link_cmd)
    sub_tokens = _tokens(sub_cmd)
    script_token = str(plugin / "hooks" / "scripts" / "blackboard.py")
    root_token = str(project.resolve())
    help_proc = _run_tokens([sys.executable, str(fake_script), "--help"], cwd)
    help_out = help_proc.stdout + help_proc.stderr
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (bool(link_cmd) and bool(sub_cmd)
          and script_token in link_tokens and script_token in sub_tokens
          and root_token in link_tokens and root_token in sub_tokens
          and "--project-root" in help_out
          and "traceability remedies" in help_out
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"arch_warn_lines={bool(link_cmd)}/{bool(sub_cmd)} "
                f"root_in_help={'traceability remedies' in help_out} "
                f"legacy={legacy} rc={proc.returncode}")


def _probe_benign_and_source(root):
    plugin, project = _fixture(root, wired=True)
    cwd = _cwd(root, "benign cwd")
    rc, out = _check(project)
    benign_ok = (
        rc == 0
        and "close-out traces the relay on the graph" in out
        and "watches its upstreams (x.*)" in out
        and "blackboard.py" not in out
        and "--project-root" not in out
        and "trace the relay with" not in out
        and "subscribe with" not in out
        and not list(cwd.iterdir())
    )
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = (
        "'link --a <run-key> --b <next-run-key>" not in source
        and "'subscribe --watcher {skill} --pattern" not in source
        and "--channel <c>'\"" not in source
        and "f\"the relay with 'link" not in source
    )
    helpers = all(token in source for token in (
        "def _board_cmd(", "def _quote_arg(", "shlex.quote(",
        "--project-root", "check(ns.project_root)"))
    ok = benign_ok and legacy_absent and helpers
    return ok, (f"benign={benign_ok} legacy_absent={legacy_absent} "
                f"helpers={helpers}")


def _probe_two_roots_deterministic(root):
    plugin, project_a = _fixture(
        root, project_name="first it's project",
        edges=(("x.", "y.", "informs"),),
        subscriptions=(("x.*", "session"),))
    project_b = (pathlib.Path(root) / "second project").resolve()
    project_b.mkdir()
    _configure(plugin, edges=(("x.", "y.", "informs"),),
               subscriptions=(("x.*", "session"),),
               skill_text=_skill_text())
    first_rc, first = _check(project_a)
    second_rc, second = _check(project_a)
    _configure(plugin, edges=(("x.", "y.", "informs"),),
               subscriptions=(("x.*", "session"),),
               skill_text=_skill_text())
    third_rc, third = _check(project_b)
    root_a = str(project_a.resolve())
    root_b = str(project_b.resolve())
    cwd = _cwd(root, "determinism cwd")
    link_a = _tokens(_backtick(
        _warning_line(first, "close-out graph edge missing")))
    sub_a = _tokens(_backtick(
        _warning_line(first, "change-radar subscription missing")))
    link_b = _tokens(_backtick(
        _warning_line(third, "close-out graph edge missing")))
    sub_b = _tokens(_backtick(
        _warning_line(third, "change-radar subscription missing")))
    tokens_equal = (
        link_a == _tokens(_backtick(
            _warning_line(second, "close-out graph edge missing")))
        and sub_a == _tokens(_backtick(
            _warning_line(second, "change-radar subscription missing"))))
    roots_isolated = (
        root_a in link_a and root_a in sub_a
        and root_b in link_b and root_b in sub_b
        and root_b not in link_a and root_a not in link_b)
    ok = (first_rc == second_rc == third_rc == 0
          and first == second
          and first != third
          and roots_isolated
          and tokens_equal
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first == second} differs={first != third} "
                f"roots_isolated={roots_isolated} tokens_equal={tokens_equal}")


PROBES = (
    _probe_exact_commands,
    _probe_execute_commands,
    _probe_multiple_commands,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e473-handoff-remedy-"))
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
    print("check_handoff_traceability_remedy_quoting_root_anchoring_accuracy="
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
