#!/usr/bin/env python3
"""bench_check_handoff_wiring_remedy_quoting_root_anchoring — do check-handoff wiring remedies run from another cwd?

    python3 scripts/bench/bench_check_handoff_wiring_remedy_quoting_root_anchoring.py --samples docs/experiments/E-474/raw/samples.jsonl
    python3 scripts/bench/bench_check_handoff_wiring_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-handoff on a fixture with a missing peek, a missing post, and an unstamped shared namespace prints exact quoted anchored blackboard.py handoffs/handoff commands carrying the spaced/apostrophe plugin script path and resolved project root, with legacy bare wording absent and the caller cwd empty
  2. executing the printed peek, post, and sender-stamped handoff commands from another spaced cwd reads the diagnosed board, posts both hand-off signals to the diagnosed channel, keeps the sender stamp, and leaves the caller cwd empty
  3. multiple missing post targets each print their own quoted anchored command; executing all of them from another spaced cwd writes one signal per target channel and leaves the caller cwd empty
  4. check-handoff.py --project-root forwards a spaced/apostrophe root into the copied plugin's wiring errors, anchors its own quoted blackboard.py path, and keeps the remedy-root --help wording
  5. a fully wired fixture emits command-free benign output while the live source carries the anchored wiring remedies and drops the legacy bare strings
  6. repeated checks against two different spaced/apostrophe project roots are byte-identical, anchor each error at its own root, and leave caller cwds empty

`--broken` restores the pre-fix wiring remedy shape: bare
`handoffs --skill <skill>`, `handoff --to <next>`, and `--sender <skill>`
option snippets with no anchored blackboard.py path, no diagnosed
--project-root, and no quoting; the copied CLI script emits the same bare
snippets.

The metric is `check_handoff_wiring_remedy_quoting_root_anchoring_accuracy`.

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

_spec = importlib.util.spec_from_file_location("check_handoff_e474", SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

THRESHOLD = (
    "check_handoff_wiring_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "check-handoff on a fixture with a missing peek, a missing post, and an unstamped shared namespace prints exact quoted anchored blackboard.py handoffs/handoff commands carrying the spaced/apostrophe plugin script path and resolved project root, with legacy bare wording absent and the caller cwd empty",
    "executing the printed peek, post, and sender-stamped handoff commands from another spaced cwd reads the diagnosed board, posts both hand-off signals to the diagnosed channel, keeps the sender stamp, and leaves the caller cwd empty",
    "multiple missing post targets each print their own quoted anchored command; executing all of them from another spaced cwd writes one signal per target channel and leaves the caller cwd empty",
    "check-handoff.py --project-root forwards a spaced/apostrophe root into the copied plugin's wiring errors, anchors its own quoted blackboard.py path, and keeps the remedy-root --help wording",
    "a fully wired fixture emits command-free benign output while the live source carries the anchored wiring remedies and drops the legacy bare strings",
    "repeated checks against two different spaced/apostrophe project roots are byte-identical, anchor each error at its own root, and leave caller cwds empty",
)

LEGACY_OUTPUT = (
    "missing peek 'handoffs --skill",
    "missing post 'handoff --to",
    "without '--sender",
)

_BROKEN = False
_ORIG_BOARD_CMD = mod._board_cmd
_ATTRS = (
    "PLUGIN", "SKILLS", "EXPECTED_POSTS", "PEEK_EXEMPT", "FORWARDERS",
    "DIGEST_FIRST", "EXPECTED_LINKS", "EXPECTED_SUBSCRIPTIONS",
    "SHARED_NAMESPACES",
)
_ORIG_ATTRS = {name: getattr(mod, name) for name in _ATTRS}


def _legacy_board_cmd(project_root, *args):
    """Pre-fix wiring remedy: bare options, no script, no root, no quoting."""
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


def _configure(plugin: pathlib.Path, *, expected_posts: dict,
               peek_exempt: dict, shared: dict,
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
    mod.DIGEST_FIRST = ()
    mod.EXPECTED_LINKS = {}
    mod.EXPECTED_SUBSCRIPTIONS = {}
    mod.SHARED_NAMESPACES = shared
    mod._board_cmd = _legacy_board_cmd if _BROKEN else _ORIG_BOARD_CMD


def _fixture(root: pathlib.Path, *, project_name: str = "it's my project"):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / project_name).resolve()
    project.mkdir(parents=True)
    _configure(
        plugin,
        expected_posts={"lagger": ["next"], "producer": ["next"],
                        "next": []},
        peek_exempt={"next": "terminal"},
        shared={"story.": ["owner", "producer"]},
        skill_texts={
            "lagger": "stub activation without peek or post\n",
            "producer": ("peek: handoffs --skill producer\n"
                         "close: handoff --to next --from-key story.x\n"),
            "next": "terminal skill, consumes the baton\n",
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


def _lines(out: str, phrase: str) -> list[str]:
    return [line for line in out.splitlines() if phrase in line]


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


def _probe_exact_commands(root):
    plugin, project = _fixture(root)
    cwd = _cwd(root)
    rc, out = _check(project)
    peek_line = _line(out, "lagger: missing peek")
    post_line = _line(out, "lagger: missing post to next")
    sender_line = _line(out, "producer: writes the shared 'story.' namespace")
    peek_cmd = _backtick(peek_line)
    post_cmd = _backtick(post_line)
    sender_cmd = _backtick(sender_line)
    expected_peek = _expected_cmd(
        plugin, project, "handoffs", "--skill", "lagger")
    expected_post = _expected_cmd(
        plugin, project, "handoff", "--to", "next",
        "--from-key", "<run-key>")
    expected_sender = _expected_cmd(
        plugin, project, "handoff", "--to", "<next>",
        "--from-key", "<run-key>", "--sender", "producer")
    script = str(plugin / "hooks" / "scripts" / "blackboard.py")
    project_root = str(project.resolve())
    tokens = [_tokens(peek_cmd), _tokens(post_cmd), _tokens(sender_cmd)]
    anchored = all(
        script in each and project_root in each
        and "--project-root" in each for each in tokens)
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (rc == 1
          and peek_cmd == expected_peek
          and post_cmd == expected_post
          and sender_cmd == expected_sender
          and anchored
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} peek={peek_cmd!r} post={post_cmd!r} "
                f"sender={sender_cmd!r} anchored={anchored} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_commands(root):
    plugin, project = _fixture(root)
    _, out = _check(project)
    peek_cmd = _backtick(_line(out, "lagger: missing peek"))
    post_cmd = _backtick(_line(out, "lagger: missing post to next"))
    sender_cmd = _backtick(
        _line(out, "producer: writes the shared 'story.' namespace"))
    if not (peek_cmd and post_cmd and sender_cmd):
        return False, (f"missing commands: peek={peek_cmd!r} "
                       f"post={post_cmd!r} sender={sender_cmd!r}")
    post_concrete = post_cmd.replace("<run-key>", "story.lag")
    sender_concrete = (sender_cmd.replace("<run-key>", "story.snd")
                       .replace("<next>", "next"))
    cwd = _cwd(root, "other cwd")
    peek_proc = _run_printed(peek_cmd, cwd)
    post_proc = _run_printed(post_concrete, cwd)
    sender_proc = _run_printed(sender_concrete, cwd)
    peek_payload = json.loads(peek_proc.stdout or "{}")
    board = _read_board(plugin / "hooks" / "scripts" / "blackboard.py",
                        project, cwd)
    alerts = [a for a in board.get("alerts", [])
              if a.get("channel") == "handoff.next"
              and a.get("kind") == "handoff"]
    lag = next((a for a in alerts if a.get("text", "").startswith("story.lag")), None)
    snd = next((a for a in alerts if a.get("text", "").startswith("story.snd")), None)
    ok = (peek_proc.returncode == 0
          and peek_payload.get("skill") == "lagger"
          and peek_payload.get("handoffs") == []
          and post_proc.returncode == 0 and sender_proc.returncode == 0
          and lag is not None and snd is not None
          and snd.get("sender") == "producer"
          and lag.get("sender") in (None, "")
          and not list(cwd.iterdir())
          and (project / ".metodoloji").is_dir())
    return ok, (f"peek_rc={peek_proc.returncode} "
                f"post_rc={post_proc.returncode} "
                f"sender_rc={sender_proc.returncode} "
                f"alerts={[(a.get('text'), a.get('sender')) for a in alerts]} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_multiple_posts(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "multi it's project").resolve()
    project.mkdir()
    _configure(
        plugin,
        expected_posts={"lagger": ["next", "later"], "next": [], "later": []},
        peek_exempt={"next": "terminal", "later": "terminal"},
        shared={},
        skill_texts={
            "lagger": "stub activation without peek or post\n",
            "next": "terminal skill\n",
            "later": "terminal skill\n",
        })
    _, out = _check(project)
    lines = _lines(out, "lagger: missing post to ")
    cmds = [_backtick(line) for line in lines]
    expected = [
        _expected_cmd(plugin, project, "handoff", "--to", target,
                      "--from-key", "<run-key>")
        for target in ("next", "later")
    ]
    if len(cmds) != 2 or sorted(cmds) != sorted(expected):
        return False, f"cmds={cmds!r} expected={expected!r}"
    cwd = _cwd(root, "multi cwd")
    procs = [
        _run_printed(cmds[0].replace("<run-key>", "story.one"), cwd),
        _run_printed(cmds[1].replace("<run-key>", "story.two"), cwd),
    ]
    board = _read_board(plugin / "hooks" / "scripts" / "blackboard.py",
                        project, cwd)
    channels = sorted({a.get("channel") for a in board.get("alerts", [])
                       if a.get("kind") == "handoff"})
    ok = (all(p.returncode == 0 for p in procs)
          and channels == ["handoff.later", "handoff.next"]
          and not list(cwd.iterdir()))
    return ok, (f"rcs={[p.returncode for p in procs]} "
                f"channels={channels} cwd_empty={not list(cwd.iterdir())}")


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
    plugin = (pathlib.Path(root) / "it's plugin cli").resolve()
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    shutil.copy2(BLACKBOARD, plugin / "hooks" / "scripts" / "blackboard.py")
    fake_script = plugin / "scripts" / "check-handoff.py"
    fake_script.write_text(
        _legacy_script_copy(SCRIPT.read_text(encoding="utf-8")),
        encoding="utf-8")
    dev = plugin / "skills" / "dev-story"
    dev.mkdir(parents=True)
    (dev / "SKILL.md").write_text("stub without wiring commands\n",
                                  encoding="utf-8")
    project = (pathlib.Path(root) / "it's project cli").resolve()
    project.mkdir()
    cwd = _cwd(root, "cli cwd")
    proc = _run_tokens(
        [sys.executable, str(fake_script), "--project-root", str(project)],
        cwd)
    out = proc.stdout + proc.stderr
    peek_cmd = _backtick(_line(out, "dev-story: missing peek"))
    post_cmd = _backtick(_line(out, "dev-story: missing post to code-review"))
    sender_cmd = _backtick(
        _line(out, "dev-story: writes the shared 'story.' namespace"))
    script_token = str(plugin / "hooks" / "scripts" / "blackboard.py")
    root_token = str(project.resolve())
    cmds = [_tokens(cmd) for cmd in (peek_cmd, post_cmd, sender_cmd)]
    anchored = all(script_token in tokens and root_token in tokens
                   and "--project-root" in tokens for tokens in cmds)
    help_proc = _run_tokens([sys.executable, str(fake_script), "--help"], cwd)
    help_out = help_proc.stdout + help_proc.stderr
    legacy = [phrase for phrase in LEGACY_OUTPUT if phrase in out]
    ok = (bool(peek_cmd) and bool(post_cmd) and bool(sender_cmd)
          and anchored
          and "--project-root" in help_out
          and "traceability remedies" in help_out
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"dev_errors={bool(peek_cmd)}/{bool(post_cmd)}/{bool(sender_cmd)} "
                f"anchored={anchored} root_in_help={'--project-root' in help_out} "
                f"legacy={legacy} rc={proc.returncode}")


def _probe_benign_and_source(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "it's benign project").resolve()
    project.mkdir()
    _configure(
        plugin,
        expected_posts={"producer": ["next"], "next": []},
        peek_exempt={"next": "terminal"},
        shared={"x.": ["owner", "producer"]},
        skill_texts={
            "producer": ("peek: handoffs --skill producer\n"
                         "close: handoff --to next --from-key story.x "
                         "--sender producer\n"),
            "next": "terminal skill, consumes the baton\n",
        })
    cwd = _cwd(root, "benign cwd")
    rc, out = _check(project)
    benign_ok = (
        rc == 0
        and "[ERROR]" not in out
        and "posts handoff --to next" in out
        and "stamps --sender for the shared 'x.' namespace" in out
        and "blackboard.py" not in out
        and "--project-root" not in out
        and "`" not in out
        and not list(cwd.iterdir())
    )
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = (
        "missing peek 'handoffs --skill" not in source
        and "missing post 'handoff --to" not in source
        and "without '--sender {skill}'" not in source
    )
    helpers = all(token in source for token in (
        "def _board_cmd(", "missing peek — run",
        "stamp the close-out with",
        "check_sender_attribution(project_root)"))
    ok = benign_ok and legacy_absent and helpers
    return ok, (f"benign={benign_ok} legacy_absent={legacy_absent} "
                f"helpers={helpers}")


def _probe_two_roots_deterministic(root):
    plugin, project_a = _fixture(
        root, project_name="first it's project")
    project_b = (pathlib.Path(root) / "second project").resolve()
    project_b.mkdir()
    first_rc, first = _check(project_a)
    second_rc, second = _check(project_a)
    third_rc, third = _check(project_b)
    root_a = str(project_a.resolve())
    root_b = str(project_b.resolve())
    commands_a = [_tokens(_backtick(_line(first, phrase))) for phrase in (
        "lagger: missing peek", "lagger: missing post to next",
        "producer: writes the shared")]
    commands_b = [_tokens(_backtick(_line(third, phrase))) for phrase in (
        "lagger: missing peek", "lagger: missing post to next",
        "producer: writes the shared")]
    repeat_commands = [_tokens(_backtick(_line(second, phrase))) for phrase in (
        "lagger: missing peek", "lagger: missing post to next",
        "producer: writes the shared")]
    roots_isolated = (
        all(root_a in tokens and root_b not in tokens for tokens in commands_a)
        and all(root_b in tokens and root_a not in tokens for tokens in commands_b))
    tokens_equal = commands_a == repeat_commands
    cwd = _cwd(root, "determinism cwd")
    ok = (first_rc == second_rc == third_rc == 1
          and first == second
          and first != third
          and roots_isolated
          and tokens_equal
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first == second} differs={first != third} "
                f"roots_isolated={roots_isolated} "
                f"tokens_equal={tokens_equal}")


PROBES = (
    _probe_exact_commands,
    _probe_execute_commands,
    _probe_multiple_posts,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e474-handoff-wiring-"))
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
    print("check_handoff_wiring_remedy_quoting_root_anchoring_accuracy="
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
