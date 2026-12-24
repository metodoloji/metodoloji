#!/usr/bin/env python3
"""bench_brain_missing_file_refusal_remedy_quoting_root_anchoring — do missing-file remedies run from another cwd?

    python3 scripts/bench/bench_brain_missing_file_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-493/raw/samples.jsonl
    python3 scripts/bench/bench_brain_missing_file_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. brain.py missing --file and missing --extra refusals on spaced/apostrophe paths print exact quoted anchored brain.py commands carrying resolved existing paths, preserving `"<CSV path>"`, `"<JSON overlay>"`, `"<category>"`, and `"<PATH>"` placeholders, leaving stdout and the caller cwd empty
  2. executing the printed missing-file and missing-extra remedies from another spaced cwd after substituting the placeholders returns the selected categories and rows while leaving caller cwds empty
  3. a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted brain.py path, and those commands execute from another spaced cwd
  4. clean categories, list --all, show, and html --out commands stay command-free while the live source carries shlex, the quoting helpers, the quoted missing-file remedies, and drops the old bare error-only lines
  5. repeated missing-file and missing-extra refusals across two spaced/apostrophe roots are byte-identical, anchor each remedy at its own paths and quoted script path, and leave caller cwds empty

`--broken` restores the pre-fix bare error-only refusal messages with no
anchored command.

The metric is `brain_missing_file_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "brainstorming" / "scripts" / "brain.py"

THRESHOLD = (
    "brain_missing_file_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "brain.py missing --file and missing --extra refusals on spaced/apostrophe paths print exact quoted anchored brain.py commands carrying resolved existing paths and preserve placeholder tokens with empty stdout and caller cwds",
    "executing the printed missing-file and missing-extra remedies from another spaced cwd after substituting placeholders returns the selected categories and rows while leaving caller cwds empty",
    "a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted brain.py path and executes them from another spaced cwd",
    "clean categories, list --all, show, and html --out commands stay command-free while the live source keeps quoting helpers and quoted missing-file remedies and drops old bare error-only lines",
    "repeated missing-file and missing-extra refusals across two spaced/apostrophe roots are byte-identical, anchor each remedy at its own paths and quoted script path, and leave caller cwds empty",
)

CSV = (
    "category,technique_name,description,detail\n"
    "it's wild,Yes And Building,Build on every idea,\n"
    "structured,SCAMPER Method,Seven transformation lenses,\n"
)

EXTRA = json.dumps([
    {"category": "domain-specific", "technique_name": "Regulatory Inversion",
     "description": "Start from the compliance constraint."},
])

REQUIRED_TOKENS = (
    "import shlex",
    "def _quote_arg(",
    "def _remedy_command(",
    "def _missing_file_command(",
    '_quote_arg(str(Path(__file__).resolve()))',
    'parts += ["--file", \'"<CSV path>"\']',
    'parts += ["--extra", \'"<JSON overlay>"\']',
    'remedy = _missing_file_command(args, "file")',
    'remedy = _missing_file_command(args, "extra")',
)

LEGACY_BARE = (
    'print(f"error: technique file not found: {args.file}", file=sys.stderr)',
    'print(f"error: --extra file not found: {args.extra}", file=sys.stderr)',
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


def _fixture_files(project: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    project.mkdir(parents=True, exist_ok=True)
    csv_path = project / "brain methods.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    extra_path = project / "extra methods.json"
    extra_path.write_text(EXTRA, encoding="utf-8")
    return csv_path, extra_path


def _build_plugin_copy(root: pathlib.Path) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    copied = plugin / "skills" / "brainstorming" / "scripts" / "brain.py"
    copied.parent.mkdir(parents=True)
    source = SCRIPT.read_text(encoding="utf-8")
    if _BROKEN:
        for old, new in (
            ('        remedy = _missing_file_command(args, "file")\n'
             '        print(f"error: technique file not found: {args.file} — run `{remedy}`",\n'
             '              file=sys.stderr)\n',
             '        print(f"error: technique file not found: {args.file}", file=sys.stderr)\n'),
            ('            remedy = _missing_file_command(args, "extra")\n'
             '            print(f"error: --extra file not found: {args.extra} — run `{remedy}`",\n'
             '                  file=sys.stderr)\n',
             '            print(f"error: --extra file not found: {args.extra}", file=sys.stderr)\n'),
        ):
            if old not in source:
                raise AssertionError("could not rewrite copied script for --broken")
            source = source.replace(old, new, 1)
    copied.write_text(source, encoding="utf-8")
    return copied


def _active_script(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    return _build_plugin_copy(root)


def _run(script: pathlib.Path, argv: list[str], cwd: pathlib.Path,
         env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=env if env is not None else _env())


def _sq(text: str) -> str:
    return shlex.quote(str(text))


def _arg(text: str) -> str:
    if re.fullmatch(r'"[^"\n]*"', text):
        return text
    return _sq(text)


def _expected_cmd(script: pathlib.Path, csv_token: str,
                  extra_token: str | None, *args: str) -> str:
    parts = [
        "python3", _sq(str(script.resolve())),
        "--file", _arg(csv_token),
    ]
    if extra_token is not None:
        parts += ["--extra", _arg(extra_token)]
    parts += [_arg(arg) for arg in args]
    return " ".join(parts)


def _commands(stderr: str) -> list[str]:
    return re.findall(r"`(python3 [^`\n]+?)`", stderr)


def _run_printed(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_exact_refusal(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "exact cwd")
    csv_path, extra_path = _fixture_files(project)
    missing_csv = project / "missing it's.csv"
    missing_extra = project / "missing it's.json"
    file_ref = _run(script, ["--file", str(missing_csv), "--extra",
                             str(extra_path), "--json", "list"], cwd)
    extra_ref = _run(script, ["--file", str(csv_path), "--extra",
                              str(missing_extra), "--json", "html"], cwd)
    file_cmds = _commands(file_ref.stderr)
    extra_cmds = _commands(extra_ref.stderr)
    expected_file = _expected_cmd(
        script, '"<CSV path>"', str(extra_path.resolve()),
        "--json", "list", "--category", '"<category>"')
    expected_extra = _expected_cmd(
        script, str(csv_path.resolve()), '"<JSON overlay>"',
        "--json", "html", "--out", '"<PATH>"')
    ok = (file_ref.returncode == 2 and extra_ref.returncode == 2
          and file_ref.stdout == "" and extra_ref.stdout == ""
          and file_cmds == [expected_file]
          and extra_cmds == [expected_extra]
          and '"<CSV path>"' in expected_file
          and '"<JSON overlay>"' in expected_extra
          and "— run `" in file_ref.stderr
          and "— run `" in extra_ref.stderr
          and not list(cwd.iterdir()))
    return ok, (f"file_rc={file_ref.returncode} extra_rc={extra_ref.returncode} "
                f"file_cmds={file_cmds!r} extra_cmds={extra_cmds!r} "
                f"expected_file={expected_file!r} "
                f"expected_extra={expected_extra!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_commands(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    csv_path, extra_path = _fixture_files(project)
    missing_csv = project / "missing it's.csv"
    missing_extra = project / "missing it's.json"
    file_ref = _run(script, ["--file", str(missing_csv), "--extra",
                             str(extra_path), "list"], cwd)
    extra_ref = _run(script, ["--file", str(csv_path), "--extra",
                              str(missing_extra), "categories"], cwd)
    file_cmds = _commands(file_ref.stderr)
    extra_cmds = _commands(extra_ref.stderr)
    if len(file_cmds) != 1 or len(extra_cmds) != 1:
        return False, f"file_cmds={file_cmds!r} extra_cmds={extra_cmds!r}"
    run_cwd = _cwd(root, "other call cwd")
    file_cmd = file_cmds[0].replace(
        '"<CSV path>"', _sq(str(csv_path.resolve()))).replace(
        '"<category>"', _sq("it's wild"))
    extra_cmd = extra_cmds[0].replace(
        '"<JSON overlay>"', _sq(str(extra_path.resolve())))
    file_run = _run_printed(file_cmd, run_cwd)
    extra_run = _run_printed(extra_cmd, run_cwd)
    expected_list = "it's wild\tYes And Building\tBuild on every idea\n"
    ok = (file_run.returncode == 0 and extra_run.returncode == 0
          and file_run.stdout == expected_list
          and "domain-specific\t1" in extra_run.stdout
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"file_rc={file_run.returncode} extra_rc={extra_run.returncode} "
                f"file_out={file_run.stdout!r} extra_out={extra_run.stdout!r} "
                f"run_cwd_empty={not list(run_cwd.iterdir())}")


def _probe_copied_plugin(root):
    plugin = _build_plugin_copy(root)
    project = (pathlib.Path(root) / "copy it's project").resolve()
    cwd = _cwd(root, "copy cwd")
    csv_path, extra_path = _fixture_files(project)
    missing_csv = project / "missing it's.csv"
    missing_extra = project / "missing it's.json"
    file_ref = _run(plugin, ["--file", str(missing_csv), "categories"], cwd)
    extra_ref = _run(plugin, ["--file", str(csv_path), "--extra",
                              str(missing_extra), "show", "Yes And Building"], cwd)
    file_cmds = _commands(file_ref.stderr)
    extra_cmds = _commands(extra_ref.stderr)
    expected_file = _expected_cmd(
        plugin, '"<CSV path>"', None, "categories")
    expected_extra = _expected_cmd(
        plugin, str(csv_path.resolve()), '"<JSON overlay>"',
        "show", "Yes And Building")
    copy_tokens = shlex.split(file_cmds[0]) if len(file_cmds) == 1 else []
    ok = (file_ref.returncode == 2 and extra_ref.returncode == 2
          and file_cmds == [expected_file]
          and extra_cmds == [expected_extra]
          and str(plugin.resolve()) in copy_tokens)
    if ok:
        run_cwd = _cwd(root, "copy call cwd")
        file_run = _run_printed(
            file_cmds[0].replace('"<CSV path>"', _sq(str(csv_path.resolve()))),
            run_cwd)
        extra_run = _run_printed(
            extra_cmds[0].replace('"<JSON overlay>"', _sq(str(extra_path.resolve()))),
            run_cwd)
        ok = (file_run.returncode == 0 and extra_run.returncode == 0
              and "structured\t1" in file_run.stdout
              and "Yes And Building" in extra_run.stdout
              and not list(run_cwd.iterdir()))
    ok = ok and not list(cwd.iterdir())
    return ok, (f"file_rc={file_ref.returncode} extra_rc={extra_ref.returncode} "
                f"file_cmds={file_cmds!r} extra_cmds={extra_cmds!r} "
                f"expected_file={expected_file!r} "
                f"expected_extra={expected_extra!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_benign_and_source(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "benign it's project").resolve()
    cwd = _cwd(root, "benign cwd")
    csv_path, extra_path = _fixture_files(project)
    out_html = project / "page it's.html"
    cats = _run(script, ["--file", str(csv_path), "categories"], cwd)
    lst = _run(script, ["--file", str(csv_path), "list", "--all"], cwd)
    show = _run(script, ["--file", str(csv_path), "show", "SCAMPER Method"], cwd)
    html = _run(script, ["--file", str(csv_path), "--extra", str(extra_path),
                         "html", "--out", str(out_html)], cwd)
    outputs = (cats.stdout + cats.stderr + lst.stdout + lst.stderr
               + show.stdout + show.stderr + html.stdout + html.stderr)
    benign = (cats.returncode == lst.returncode == show.returncode
              == html.returncode == 0
              and "`" not in outputs
              and "python3" not in outputs
              and "--file" not in outputs
              and out_html.is_file()
              and not list(cwd.iterdir()))
    source = SCRIPT.read_text(encoding="utf-8")
    has_tokens = all(token in source for token in REQUIRED_TOKENS)
    legacy_absent = not any(line in source for line in LEGACY_BARE)
    ok = benign and has_tokens and legacy_absent
    return ok, (f"benign={benign} has_tokens={has_tokens} "
                f"legacy_absent={legacy_absent}")


def _probe_two_roots_deterministic(root):
    script = _active_script(root)
    cwd = _cwd(root, "determinism cwd")
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    csv_a, extra_a = _fixture_files(project_a)
    csv_b, extra_b = _fixture_files(project_b)
    missing_a = project_a / "missing it's.csv"
    missing_b = project_b / "missing it's.csv"
    first = _run(script, ["--file", str(missing_a), "--extra", str(extra_a),
                          "categories"], cwd)
    second = _run(script, ["--file", str(missing_a), "--extra", str(extra_a),
                           "categories"], cwd)
    third = _run(script, ["--file", str(missing_b), "--extra", str(extra_b),
                          "categories"], cwd)
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(first_out)
    cmd_b = _commands(third_out)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    extra_token_a = str(extra_a.resolve())
    extra_token_b = str(extra_b.resolve())
    script_token = str(script.resolve())
    isolated = (extra_token_a in tokens_a and extra_token_b not in tokens_a
                and extra_token_b in tokens_b and extra_token_a not in tokens_b
                and str(project_a) not in tokens_b
                and str(project_b) not in tokens_a)
    quoted = script_token in tokens_a and script_token in tokens_b
    ok = (first.returncode == second.returncode == third.returncode == 2
          and first_out == second_out
          and first_out != third_out
          and isolated and quoted
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"quoted={quoted} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_refusal,
    _probe_execute_commands,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e493-brain-missing-"))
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
    print("brain_missing_file_refusal_remedy_quoting_root_anchoring_accuracy="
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
