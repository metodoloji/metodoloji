#!/usr/bin/env python3
"""bench_deferred_work_quoting_remedy_root_anchoring — do deferred-work remedies survive spaced roots?

    python3 scripts/bench/bench_deferred_work_quoting_remedy_root_anchoring.py --samples docs/experiments/E-476/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_work_quoting_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check, migrate dry-run, migrate residual, close and add remedies on a spaced/apostrophe project print exact quoted anchored deferred-work.py and skeleton.py commands preserving placeholder tokens, with the caller cwd empty
  2. executing the printed migrate, residual-check, skeleton-install, close and add commands from another spaced cwd acts on the diagnosed project and leaves the caller cwd empty
  3. a copied plugin at a spaced/apostrophe path prints exact quoted anchored commands carrying its own quoted deferred-work.py and skeleton.py paths, and those commands execute from another spaced cwd
  4. every close/add refusal on spaced/apostrophe roots emits exact quoted commands that shlex.parse cleanly, with legacy bare flag wording absent
  5. clean check/add/close successes stay command-free while the live source carries the quoting helpers and drops the raw joins
  6. repeated runs across two spaced/apostrophe roots are byte-identical, anchor every command at its own root, and leave caller cwds empty

`--broken` restores the pre-fix unquoted raw joins: absolute script paths and
resolved project roots are concatenated as bare strings, so spaced or
apostrophe roots split into wrong arguments; the copied plugin emits the same
unquoted commands.

The metric is `deferred_work_quoting_remedy_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "code-review" / "scripts" / "deferred-work.py"
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
LEDGER_REL = "docs/development/native/deferred-work.md"

THRESHOLD = "deferred_work_quoting_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check, migrate dry-run, migrate residual, close and add remedies on a spaced/apostrophe project print exact quoted anchored deferred-work.py and skeleton.py commands preserving placeholder tokens, with the caller cwd empty",
    "executing the printed migrate, residual-check, skeleton-install, close and add commands from another spaced cwd acts on the diagnosed project and leaves the caller cwd empty",
    "a copied plugin at a spaced/apostrophe path prints exact quoted anchored commands carrying its own quoted deferred-work.py and skeleton.py paths, and those commands execute from another spaced cwd",
    "every close/add refusal on spaced/apostrophe roots emits exact quoted commands that shlex.parse cleanly, with legacy bare flag wording absent",
    "clean check/add/close successes stay command-free while the live source carries the quoting helpers and drops the raw joins",
    "repeated runs across two spaced/apostrophe roots are byte-identical, anchor every command at its own root, and leave caller cwds empty",
)

LEGACY_PHRASES = (
    "`--migrate --write`",
    "`--check`",
    "`--add`",
    "`--close`",
    "`run init`",
    "pass --write to apply",
    "run `--migrate",
)

CANONICAL = """# Deferred Work

### DW-1: a finding
origin: code review of S-001, 2026-11-03
location: src/a.py:10
severity: high
reason: needs a follow-up
status: open
"""

CLOSED = """# Deferred Work

### DW-1: a finding
origin: code review of S-001, 2026-11-03
location: src/a.py:10
severity: high
reason: needs a follow-up
status: done 2026-12-01
resolution: already fixed
"""

LEGACY = """# Deferred work

## Deferred from: code review of S-001 (2026-11-03)

- 16-subscription cap unmeasured; a 17th watch evicts the oldest (`hooks/engine/modules/blackboard.py:109`). Pre-existing cap.
"""

MIXED_DUP = """# Deferred work

### DW-1: first
origin: review, 2026-11-01
status: open

### DW-1: duplicate
origin: review, 2026-11-02
status: open

## Deferred from: code review (2026-11-03)

- legacy item to migrate
"""

_BROKEN = False


def _load(script: pathlib.Path = SCRIPT):
    spec = importlib.util.spec_from_file_location("deferred_work_e476", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _legacy_rooted(root: pathlib.Path, *args: str) -> str:
    return " ".join(["python3", str(SCRIPT), *args,
                     "--project-root", str(pathlib.Path(root).resolve())])


def _legacy_skeleton(root: pathlib.Path) -> str:
    return " ".join(["python3", str(SKELETON), "--install",
                     "--project-root", str(pathlib.Path(root).resolve())])


def _install_control(dw, script: pathlib.Path = SCRIPT,
                     skeleton: pathlib.Path = SKELETON) -> None:
    if not _BROKEN:
        return
    def legacy_rooted(root, *args):
        return " ".join(["python3", str(script), *args,
                         "--project-root", str(pathlib.Path(root).resolve())])
    def legacy_skeleton(root):
        return " ".join(["python3", str(skeleton), "--install",
                         "--project-root", str(pathlib.Path(root).resolve())])
    dw._rooted = legacy_rooted
    dw._skeleton_install = legacy_skeleton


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


def _ledger(project: pathlib.Path, text: str) -> pathlib.Path:
    path = project / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _call(dw, argv: list[str], *, cwd=None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    if cwd is not None:
        os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = dw.main(list(argv))
    finally:
        os.chdir(old)
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 [^`\n]+?)`", text)]


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _quote_arg(arg: str) -> str:
    text = str(arg)
    if re.fullmatch(r'"[^"\n]*"', text):
        return text
    return shlex.quote(text)


def _expected_cmd(script: pathlib.Path, project: pathlib.Path,
                  *args: str) -> str:
    return " ".join([
        "python3", shlex.quote(str(script)),
        *[_quote_arg(arg) for arg in args],
        "--project-root", shlex.quote(str(project.resolve())),
    ])


def _run_tokens(tokens: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    if not tokens:
        raise ValueError("empty command tokens")
    return subprocess.run(tokens, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run_printed(command: str, cwd: pathlib.Path,
                 subs: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if not tokens:
        raise ValueError(f"unparseable command: {command!r}")
    if subs:
        tokens = [subs.get(token, token) for token in tokens]
    if tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return _run_tokens(tokens, cwd)


def _tokens(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _build_plugin_copy(root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    scripts = plugin / "skills" / "code-review" / "scripts"
    scripts.mkdir(parents=True)
    copied = scripts / "deferred-work.py"
    source = SCRIPT.read_text(encoding="utf-8")
    if _BROKEN:
        pattern = re.compile(r"def _quote_arg\(.*?(?=\n\n_LEGACY_HEADING)", re.S)
        replacement = (
            'def _rooted(root, *args):\n'
            '    return " ".join(["python3", str(_SELF), *args, '
            '"--project-root", str(pathlib.Path(root).resolve())])\n\n\n'
            'def _skeleton_install(root):\n'
            '    return " ".join(["python3", str(_SKELETON), "--install", '
            '"--project-root", str(pathlib.Path(root).resolve())])\n')
        source, count = pattern.subn(replacement, source, count=1)
        if count != 1:
            raise AssertionError("could not rewrite copied script for --broken")
    copied.write_text(source, encoding="utf-8")
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    skeleton = plugin / "hooks" / "scripts" / "skeleton.py"
    shutil.copy2(SKELETON, skeleton)
    shutil.copytree(
        ROOT / "templates", plugin / "templates",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return copied, skeleton, plugin


def _probe_exact_commands(root):
    dw = _load()
    _install_control(dw)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "first cwd")
    _ledger(project, LEGACY)
    rc, out, _ = _call(dw, ["--check", "--project-root", str(project)], cwd=cwd)
    migrate = _first(out)
    expected_migrate = _expected_cmd(
        SCRIPT, project, "--migrate", "--write")
    rc_dry, out_dry, _ = _call(
        dw, ["--migrate", "--project-root", str(project)], cwd=cwd)
    apply_cmd = _first(out_dry)
    expected_apply = _expected_cmd(
        SCRIPT, project, "--migrate", "--write")

    residual_project = (pathlib.Path(root) / "second it's project").resolve()
    _ledger(residual_project, MIXED_DUP)
    rc_mig, out_mig, _ = _call(
        dw, ["--migrate", "--write", "--project-root", str(residual_project)],
        cwd=cwd)
    check_cmd = _first(out_mig)
    expected_check = _expected_cmd(
        SCRIPT, residual_project, "--check")

    _ledger(project, CANONICAL)
    rc_res, out_res, err_res = _call(
        dw, ["--close", "--id", "1", "--project-root", str(project)], cwd=cwd)
    close_cmd = _first(out_res + err_res)
    expected_close = _expected_cmd(
        SCRIPT, project, "--close", "--id", "DW-1",
        "--resolution", '"<outcome>"')

    rc_add, out_add, err_add = _call(
        dw, ["--add", "--project-root", str(project)], cwd=cwd)
    add_cmd = _first(err_add)
    expected_add = _expected_cmd(
        SCRIPT, project, "--add", "--title", '"<title>"',
        "--origin", '"<origin>"')

    missing = (pathlib.Path(root) / "third it's project").resolve()
    rc_missing, out_missing, _ = _call(
        dw, ["--add", "--title", "t", "--origin", "o",
             "--project-root", str(missing)], cwd=cwd)
    skeleton_cmd = _first(out_missing)
    expected_skeleton = " ".join([
        "python3", shlex.quote(str(SKELETON)), "--install",
        "--project-root", shlex.quote(str(missing))])

    token_sets = [_tokens(cmd) for cmd in (
        migrate, apply_cmd, check_cmd, close_cmd, add_cmd, skeleton_cmd)]
    roots_ok = all(
        str(project) in tokens or str(residual_project) in tokens
        or str(missing) in tokens or str(SKELETON) in tokens
        for tokens in token_sets)
    ok = (rc == 0 and rc_dry == 0 and rc_mig == 1 and rc_res == 1
          and rc_add == 1 and rc_missing == 1
          and migrate == expected_migrate
          and apply_cmd == expected_apply
          and check_cmd == expected_check
          and close_cmd == expected_close
          and add_cmd == expected_add
          and skeleton_cmd == expected_skeleton
          and roots_ok
          and not list(cwd.iterdir()))
    return ok, (f"migrate={migrate!r} apply={apply_cmd!r} "
                f"check={check_cmd!r} close={close_cmd!r} add={add_cmd!r} "
                f"skeleton={skeleton_cmd!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_commands(root):
    dw = _load()
    _install_control(dw)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    ledger = _ledger(project, LEGACY)
    _, out, _ = _call(dw, ["--check", "--project-root", str(project)], cwd=cwd)
    migrate = _first(out)
    _, dry, _ = _call(dw, ["--migrate", "--project-root", str(project)], cwd=cwd)
    apply_cmd = _first(dry)
    proc_migrate = _run_printed(apply_cmd, cwd)
    migrated_text = ledger.read_text(encoding="utf-8")
    migrated_ok = (proc_migrate.returncode == 0
                   and "### DW-1:" in migrated_text
                   and "## Deferred from:" not in migrated_text)

    residual_project = (pathlib.Path(root) / "resid it's project").resolve()
    _ledger(residual_project, MIXED_DUP)
    _, out_mig, _ = _call(
        dw, ["--migrate", "--write", "--project-root", str(residual_project)],
        cwd=cwd)
    check_cmd = _first(out_mig)
    proc_check = _run_printed(check_cmd, cwd)
    residual_ok = (proc_check.returncode == 1
                   and "duplicate" in proc_check.stdout)

    missing = (pathlib.Path(root) / "miss it's project").resolve()
    _, out_missing, _ = _call(
        dw, ["--close", "--id", "1", "--resolution", "fixed",
             "--project-root", str(missing)], cwd=cwd)
    skeleton_cmd = _first(out_missing)
    proc_skeleton = _run_printed(skeleton_cmd, cwd)
    skeleton_ok = (proc_skeleton.returncode == 0
                   and (missing / LEDGER_REL).is_file()
                   and (missing / ".metodoloji" / "initialized").is_file())

    _ledger(project, CANONICAL)
    _, out_close, err_close = _call(
        dw, ["--close", "--id", "1", "--project-root", str(project)], cwd=cwd)
    close_cmd = _first(out_close + err_close)
    proc_close = _run_printed(
        close_cmd, cwd, {"<outcome>": "shipped fix"})
    closed_text = ledger.read_text(encoding="utf-8")
    close_ok = (proc_close.returncode == 0
                and "resolution: shipped fix" in closed_text)

    _, out_add, err_add = _call(
        dw, ["--add", "--project-root", str(project)], cwd=cwd)
    add_cmd = _first(err_add)
    proc_add = _run_printed(
        add_cmd, cwd, {"<title>": "new finding",
                       "<origin>": "review, 2026-12-23"})
    after_add = ledger.read_text(encoding="utf-8")
    add_ok = (proc_add.returncode == 0
              and "### DW-2: new finding" in after_add)
    ok = (migrated_ok and residual_ok and skeleton_ok and close_ok and add_ok
          and not list(cwd.iterdir()))
    return ok, (f"migrate={proc_migrate.returncode} check={proc_check.returncode} "
                f"skeleton={proc_skeleton.returncode} "
                f"close={proc_close.returncode} add={proc_add.returncode} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin(root):
    copied, skeleton, plugin = _build_plugin_copy(root)
    project = (pathlib.Path(root) / "copy it's project").resolve()
    cwd = _cwd(root, "copy cwd")
    _ledger(project, LEGACY)
    proc_check = _run_tokens(
        [sys.executable, str(copied), "--check", "--project-root", str(project)],
        cwd)
    migrate = _first(proc_check.stdout)
    expected_migrate = _expected_cmd(copied, project, "--migrate", "--write")
    proc_migrate = _run_printed(migrate, cwd) if migrate == expected_migrate else None
    migrated_ok = (proc_migrate is not None and proc_migrate.returncode == 0
                   and "### DW-1:" in (project / LEDGER_REL).read_text(encoding="utf-8"))

    missing = (pathlib.Path(root) / "copy miss it's project").resolve()
    proc_missing = _run_tokens(
        [sys.executable, str(copied), "--add", "--title", "t",
         "--origin", "o", "--project-root", str(missing)], cwd)
    skeleton_cmd = _first(proc_missing.stdout + proc_missing.stderr)
    expected_skeleton = " ".join([
        "python3", shlex.quote(str(skeleton)), "--install",
        "--project-root", shlex.quote(str(missing))])
    proc_skeleton = (_run_printed(skeleton_cmd, cwd)
                     if skeleton_cmd == expected_skeleton else None)
    skeleton_ok = (proc_skeleton is not None
                   and proc_skeleton.returncode == 0
                   and (missing / LEDGER_REL).is_file())
    tokens = [_tokens(migrate), _tokens(skeleton_cmd)]
    paths_ok = (str(copied) in tokens[0] and str(project) in tokens[0]
                and str(skeleton) in tokens[1] and str(missing) in tokens[1])
    ok = (proc_check.returncode == 0 and migrate == expected_migrate
          and migrated_ok and skeleton_cmd == expected_skeleton
          and skeleton_ok and paths_ok and not list(cwd.iterdir()))
    return ok, (f"migrate={migrate!r} expected={expected_migrate!r} "
                f"skeleton={skeleton_cmd!r} expected_skel={expected_skeleton!r} "
                f"paths_ok={paths_ok} cwd_empty={not list(cwd.iterdir())}")


def _probe_refusals(root):
    dw = _load()
    _install_control(dw)
    project = (pathlib.Path(root) / "refuse it's project").resolve()
    cwd = _cwd(root, "refusal cwd")
    _ledger(project, CANONICAL)
    outputs = []
    expected = []

    rc, out, err = _call(
        dw, ["--close", "--project-root", str(project)], cwd=cwd)
    outputs.append((rc, out + err))
    expected.append(_expected_cmd(
        SCRIPT, project, "--close", "--id", "DW-<n>",
        "--resolution", '"<outcome>"'))

    rc, out, err = _call(
        dw, ["--close", "--id", "1", "--project-root", str(project)], cwd=cwd)
    outputs.append((rc, out + err))
    expected.append(_expected_cmd(
        SCRIPT, project, "--close", "--id", "DW-1",
        "--resolution", '"<outcome>"'))

    _ledger(project, CANONICAL)
    rc, out, err = _call(
        dw, ["--close", "--id", "1", "--resolution", "keep",
             "--decision", "keep-open", "--project-root", str(project)], cwd=cwd)
    outputs.append((rc, out + err))
    expected.append(_expected_cmd(
        SCRIPT, project, "--close", "--id", "DW-1",
        "--resolution", '"<outcome>"'))

    _ledger(project, CLOSED)
    rc, out, err = _call(
        dw, ["--close", "--id", "1", "--resolution", "different",
             "--project-root", str(project)], cwd=cwd)
    outputs.append((rc, out + err))
    expected.append(_expected_cmd(
        SCRIPT, project, "--add", "--title", '"<title>"',
        "--origin", '"<origin>"'))

    _ledger(project, CANONICAL)
    rc, out, err = _call(
        dw, ["--add", "--project-root", str(project)], cwd=cwd)
    outputs.append((rc, out + err))
    expected.append(_expected_cmd(
        SCRIPT, project, "--add", "--title", '"<title>"',
        "--origin", '"<origin>"'))

    exact = True
    parsed = True
    for (rc, text), want in zip(outputs, expected):
        cmd = _first(text)
        exact = exact and rc == 1 and cmd == want
        parsed = parsed and len(_tokens(cmd)) >= 7
    legacy = [phrase for _, text in outputs for phrase in LEGACY_PHRASES
              if phrase in text]
    ok = exact and parsed and not legacy and not list(cwd.iterdir())
    return ok, (f"exact={exact} parsed={parsed} legacy={legacy} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_benign_and_source(root):
    dw = _load()
    _install_control(dw)
    project = (pathlib.Path(root) / "benign it's project").resolve()
    cwd = _cwd(root, "benign cwd")
    _ledger(project, CANONICAL)
    _, check_out, _ = _call(
        dw, ["--check", "--project-root", str(project)], cwd=cwd)
    _, add_out, _ = _call(
        dw, ["--add", "--title", "second thing", "--origin", "review, 2026-12-23",
             "--project-root", str(project)], cwd=cwd)
    _, close_out, _ = _call(
        dw, ["--close", "--id", "1", "--resolution", "fixed",
             "--project-root", str(project)], cwd=cwd)
    benign_ok = (
        not _commands(check_out) and not _commands(add_out)
        and not _commands(close_out)
        and "`" not in check_out and "`" not in add_out and "`" not in close_out
        and "python3" not in check_out and "python3" not in add_out
        and "python3" not in close_out
        and not list(cwd.iterdir()))
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = (
        '["python3", str(_SELF), *args' not in source
        and '["python3", str(_SKELETON), "--install"' not in source)
    helpers = all(token in source for token in (
        "import shlex", "def _quote_arg(", "shlex.quote(str(_SELF))",
        "shlex.quote(str(_SKELETON))",
        "shlex.quote(str(pathlib.Path(root).resolve()))",
        "[_quote_arg(arg) for arg in args]"))
    ok = benign_ok and legacy_absent and helpers
    return ok, (f"benign={benign_ok} legacy_absent={legacy_absent} "
                f"helpers={helpers}")


def _probe_two_roots_deterministic(root):
    dw = _load()
    _install_control(dw)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    _ledger(project_a, LEGACY)
    _ledger(project_b, LEGACY)
    first_rc, first, _ = _call(
        dw, ["--check", "--project-root", str(project_a)], cwd=cwd)
    second_rc, second, _ = _call(
        dw, ["--check", "--project-root", str(project_a)], cwd=cwd)
    third_rc, third, _ = _call(
        dw, ["--check", "--project-root", str(project_b)], cwd=cwd)
    tokens_a = _tokens(_first(first))
    tokens_b = _tokens(_first(third))
    tokens_repeat = _tokens(_first(second))
    roots_isolated = (
        str(project_a) in tokens_a and str(project_b) not in tokens_a
        and str(project_b) in tokens_b and str(project_a) not in tokens_b)
    tokens_equal = tokens_a == tokens_repeat
    ok = (first_rc == second_rc == third_rc == 0
          and first == second and first != third
          and roots_isolated and tokens_equal
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first == second} differs={first != third} "
                f"roots_isolated={roots_isolated} tokens_equal={tokens_equal} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_commands,
    _probe_execute_commands,
    _probe_copied_plugin,
    _probe_refusals,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e476-dw-quote-"))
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
    print("deferred_work_quoting_remedy_root_anchoring_accuracy="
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
