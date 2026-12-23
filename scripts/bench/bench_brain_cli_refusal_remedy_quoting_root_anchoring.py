#!/usr/bin/env python3
"""bench_brain_cli_refusal_remedy_quoting_root_anchoring — do brain CLI refusal remedies run from another cwd?

    python3 scripts/bench/bench_brain_cli_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-490/raw/samples.jsonl
    python3 scripts/bench/bench_brain_cli_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. brain.py list and html refusals on spaced/apostrophe file, overlay, and cwd paths print exact quoted anchored brain.py commands carrying the resolved --file/--extra paths, preserving the `"<category>"` and `"<PATH>"` placeholders and dropping the old bare wording, with the caller cwd empty
  2. executing the printed list --category, list --all, and html --out remedies from another spaced cwd returns the selected category rows and writes the selection page while leaving the caller cwd empty
  3. a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted brain.py path, and the list and html commands execute from another spaced cwd
  4. clean categories, list --all, show, and html --out commands stay command-free while the live source carries shlex, _quote_arg, _remedy_command, the quoted remedies, and drops the old bare refusals
  5. repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each remedy at its own resolved --file path and quoted script path, and leave caller cwds empty

`--broken` restores the pre-fix refusal messages and a raw unquoted command
join (absolute script path, file path, and args) so spaced or apostrophe paths
split into wrong arguments.

The metric is `brain_cli_refusal_remedy_quoting_root_anchoring_accuracy`.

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

THRESHOLD = "brain_cli_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "brain.py list and html refusals on spaced/apostrophe file, overlay, and cwd paths print exact quoted anchored brain.py commands carrying the resolved --file/--extra paths and preserving placeholder tokens and empty caller cwds",
    "executing printed list --category, list --all, and html --out remedies from another spaced cwd returns selected rows and writes the selection page while leaving caller cwds empty",
    "a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted brain.py path and executes the list and html commands from another spaced cwd",
    "clean categories, list --all, show, and html --out commands stay command-free while the live source keeps quoting helpers and drops the old bare refusals",
    "repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each remedy at its own resolved file path and quoted script path, and leave caller cwds empty",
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
    '_quote_arg(str(Path(__file__).resolve()))',
    '_remedy_command(args, "list", "--category", \'"<category>"\')',
    '_remedy_command(args, "list", "--all")',
    '_remedy_command(args, "html", "--out", \'"<PATH>"\')',
)

LEGACY_BARE = (
    "Use `categories` for the cheap map, or `random` to draw blind.",
    '"never prints the catalog to stdout (which would defeat the point).",',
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
        pattern = re.compile(r"def _quote_arg\(.*?(?=\ndef main\()", re.S)
        replacement = (
            'def _remedy_command(args, *argv):\n'
            '    return " ".join(["python3", str(Path(__file__).resolve()), '
            '"--file", str(args.file.resolve()), *argv])\n\n\n')
        source, count = pattern.subn(replacement, source, count=1)
        if count != 1:
            raise AssertionError("could not rewrite copied script for --broken")
        list_new = re.compile(
            r"            by_category = _remedy_command\(.*?            return 2\n",
            re.S)
        list_old = (
            '            print(\n'
            '                "error: `list` needs --category (one or more) — or --all '
            'to dump the whole "\n'
            '                "catalog on purpose. Use `categories` for the cheap '
            'map, or `random` to draw blind.",\n'
            '                file=sys.stderr,\n'
            '            )\n'
            '            return 2\n')
        source, count = list_new.subn(lambda _m: list_old, source, count=1)
        if count != 1:
            raise AssertionError("could not rewrite list refusal for --broken")
        html_new = re.compile(
            r"            write_page = _remedy_command\(.*?            return 2\n",
            re.S)
        html_old = (
            '            print(\n'
            '                "error: `html` needs --out PATH — it writes the selection '
            'page to a file and "\n'
            '                "never prints the catalog to stdout (which would defeat '
            'the point).",\n'
            '                file=sys.stderr,\n'
            '            )\n'
            '            return 2\n')
        source, count = html_new.subn(lambda _m: html_old, source, count=1)
        if count != 1:
            raise AssertionError("could not rewrite html refusal for --broken")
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


def _expected_cmd(script: pathlib.Path, csv_path: pathlib.Path,
                  extra_path: pathlib.Path | None, *args: str) -> str:
    parts = [
        "python3", _sq(str(script.resolve())),
        "--file", _sq(str(csv_path.resolve())),
    ]
    if extra_path is not None:
        parts += ["--extra", _sq(str(extra_path.resolve()))]
    parts += [
        _sq(arg) if not re.fullmatch(r'"[^"\n]*"', arg) else arg
        for arg in args
    ]
    return " ".join(parts)


def _commands(stderr: str) -> list[str]:
    return [m for m in re.findall(r"`(python3 [^`\n]+?)`", stderr)]


def _first_line(stderr: str) -> str:
    for line in stderr.splitlines():
        if line.startswith("error:"):
            return line
    return ""


def _probe_exact_refusal(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "exact cwd")
    csv_path, extra_path = _fixture_files(project)
    lst = _run(script, ["--file", str(csv_path), "--extra", str(extra_path),
                        "--json", "list"], cwd)
    html = _run(script, ["--file", str(csv_path), "--json", "html"], cwd)
    list_cmds = _commands(lst.stderr)
    html_cmds = _commands(html.stderr)
    expected_list = _expected_cmd(
        script, csv_path, extra_path, "--json", "list", "--category",
        '"<category>"')
    expected_all = _expected_cmd(
        script, csv_path, extra_path, "--json", "list", "--all")
    expected_html = _expected_cmd(
        script, csv_path, None, "--json", "html", "--out", '"<PATH>"')
    bare_absent = all(
        phrase not in lst.stderr and phrase not in html.stderr
        for phrase in LEGACY_BARE)
    ok = (lst.returncode == 2 and html.returncode == 2
          and lst.stdout == "" and html.stdout == ""
          and list_cmds == [expected_list, expected_all]
          and html_cmds == [expected_html]
          and '"<category>"' in expected_list
          and '"<PATH>"' in expected_html
          and bare_absent
          and not list(cwd.iterdir()))
    return ok, (f"rc={lst.returncode}/{html.returncode} "
                f"list_cmds={list_cmds!r} html_cmds={html_cmds!r} "
                f"expected_list={expected_list!r} "
                f"expected_all={expected_all!r} "
                f"expected_html={expected_html!r} "
                f"bare_absent={bare_absent} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_refusal(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    other = _cwd(root, "other call cwd")
    csv_path, _ = _fixture_files(project)
    category = "it's wild"
    out_path = project / "browse it's page.html"
    lst = _run(script, ["--file", str(csv_path), "list"], cwd)
    html = _run(script, ["--file", str(csv_path), "html"], cwd)
    list_cmds = _commands(lst.stderr)
    html_cmds = _commands(html.stderr)
    if len(list_cmds) != 2 or len(html_cmds) != 1:
        return False, f"cmds missing: list={list_cmds!r} html={html_cmds!r}"

    def run_printed(command: str) -> subprocess.CompletedProcess:
        tokens = shlex.split(command)
        tokens[0] = sys.executable
        return subprocess.run(
            tokens, capture_output=True, text=True, encoding="utf-8",
            timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())

    filtered = run_printed(
        list_cmds[0].replace('"<category>"', _sq(category)))
    all_rows = run_printed(list_cmds[1])
    page = run_printed(html_cmds[0].replace('"<PATH>"', _sq(str(out_path))))
    ok = (filtered.returncode == 0 and all_rows.returncode == 0
          and page.returncode == 0
          and "Yes And Building" in filtered.stdout
          and "SCAMPER Method" not in filtered.stdout
          and "SCAMPER Method" in all_rows.stdout
          and out_path.is_file()
          and "Metodoloji Brainstorming Selection"
          in out_path.read_text(encoding="utf-8")
          and not list(other.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"rc={filtered.returncode}/{all_rows.returncode}/{page.returncode} "
                f"filtered={filtered.stdout[:120]!r} "
                f"all_rows={all_rows.stdout[:120]!r} "
                f"page={out_path.is_file()} "
                f"cwd_empty={not list(other.iterdir())}")


def _probe_copied_plugin(root):
    copied = _build_plugin_copy(root)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    cwd = _cwd(root, "copied cwd")
    other = _cwd(root, "copied call cwd")
    csv_path, extra_path = _fixture_files(project)
    lst = _run(copied, ["--file", str(csv_path), "--extra", str(extra_path),
                        "list"], cwd)
    html = _run(copied, ["--file", str(csv_path), "html"], cwd)
    list_cmds = _commands(lst.stderr)
    html_cmds = _commands(html.stderr)
    expected_list = _expected_cmd(
        copied, csv_path, extra_path, "list", "--category", '"<category>"')
    expected_all = _expected_cmd(
        copied, csv_path, extra_path, "list", "--all")
    expected_html = _expected_cmd(
        copied, csv_path, None, "html", "--out", '"<PATH>"')
    quoted = _sq(str(copied.resolve()))
    executes = False
    if list_cmds and html_cmds:
        out_path = project / "copied it's page.html"
        list_tokens = shlex.split(
            list_cmds[0].replace('"<category>"', _sq("structured")))
        all_tokens = shlex.split(list_cmds[1])
        html_tokens = shlex.split(
            html_cmds[0].replace('"<PATH>"', _sq(str(out_path))))
        for tokens in (list_tokens, all_tokens, html_tokens):
            tokens[0] = sys.executable
        filtered = subprocess.run(
            list_tokens, capture_output=True, text=True, encoding="utf-8",
            timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())
        all_rows = subprocess.run(
            all_tokens, capture_output=True, text=True, encoding="utf-8",
            timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())
        page = subprocess.run(
            html_tokens, capture_output=True, text=True, encoding="utf-8",
            timeout=120, stdin=subprocess.DEVNULL, cwd=str(other), env=_env())
        executes = (filtered.returncode == 0 and all_rows.returncode == 0
                    and page.returncode == 0
                    and "SCAMPER Method" in filtered.stdout
                    and "Yes And Building" not in filtered.stdout
                    and "Yes And Building" in all_rows.stdout
                    and out_path.is_file())
    ok = (list_cmds == [expected_list, expected_all]
          and html_cmds == [expected_html]
          and quoted in expected_list
          and quoted in expected_all
          and quoted in expected_html
          and executes
          and not list(other.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"list_cmds={list_cmds!r} html_cmds={html_cmds!r} "
                f"quoted={quoted!r} executes={executes} "
                f"cwd_empty={not list(other.iterdir())}")


def _probe_benign_and_source(root):
    script = _active_script(root)
    project = (pathlib.Path(root) / "benign it's project").resolve()
    cwd = _cwd(root, "benign cwd")
    csv_path, extra_path = _fixture_files(project)
    out_path = project / "benign it's page.html"
    samples = [
        _run(script, ["--file", str(csv_path), "categories"], cwd),
        _run(script, ["--file", str(csv_path), "--extra", str(extra_path),
                      "list", "--all"], cwd),
        _run(script, ["--file", str(csv_path), "show", "SCAMPER Method"], cwd),
        _run(script, ["--file", str(csv_path), "html", "--out",
                      str(out_path)], cwd),
    ]
    benign = all(p.returncode == 0 for p in samples) and all(
        "python3" not in p.stdout + p.stderr
        and "brain.py" not in p.stdout + p.stderr
        and "`" not in p.stdout + p.stderr
        and "--file" not in p.stdout + p.stderr
        and "--out" not in p.stdout + p.stderr
        for p in samples)
    source = script.read_text(encoding="utf-8")
    missing = [token for token in REQUIRED_TOKENS if token not in source]
    legacy_absent = all(phrase not in source for phrase in LEGACY_BARE)
    ok = (benign and not missing and legacy_absent
          and not list(cwd.iterdir()))
    return ok, (f"benign={benign} missing={missing} "
                f"legacy_absent={legacy_absent} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _active_script(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    csv_a, _ = _fixture_files(project_a)
    csv_b, _ = _fixture_files(project_b)
    a1 = _run(script, ["--file", str(csv_a), "list"], cwd)
    a2 = _run(script, ["--file", str(csv_a), "list"], cwd)
    b = _run(script, ["--file", str(csv_b), "list"], cwd)
    cmd_a = _commands(a1.stderr)
    cmd_a2 = _commands(a2.stderr)
    cmd_b = _commands(b.stderr)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 2 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 2 else []
    file_a = str(csv_a.resolve())
    file_b = str(csv_b.resolve())
    script_text = str(script.resolve())
    isolated = (file_a in tokens_a and file_b not in tokens_a
                and file_b in tokens_b and file_a not in tokens_b
                and script_text in tokens_a and script_text in tokens_b)
    ok = (a1.returncode == a2.returncode == b.returncode == 2
          and a1.stderr == a2.stderr
          and a1.stderr != b.stderr
          and cmd_a == cmd_a2
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={a1.stderr == a2.stderr} "
                f"differs={a1.stderr != b.stderr} isolated={isolated} "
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e490-brain-remedy-"))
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
    print("brain_cli_refusal_remedy_quoting_root_anchoring_accuracy="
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
