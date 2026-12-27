#!/usr/bin/env python3
"""bench_workflow_cli_compound_completions — every CLI mutation in a compound command?

    python3 scripts/bench/bench_workflow_cli_compound_completions.py --samples docs/experiments/E-544/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_cli_compound_completions.py --broken   # rule-7 control

Probes:
  1. a compound `status && complete analyze && complete map` announces the full chain starting at analyze, not only the last mutation's map
  2. two runs completed by one compound command announce both workflow completions
  3. a successful complete followed by a refused complete (separated by `;`) still cascades and announces the successful run while the refused run stays unchanged
  4. a hidden-stdout compound command completing two stages of one run derives both state rows and announces the full chain
  5. a hidden-stdout compound command completing two different runs announces both completions
  6. compound `--stage=value` completions with trailing status reads announce every completed stage from its own arguments

`--broken` copies the plugin and restores the pre-E-544 single-result helpers:
`_workflow_cli_records` returns only the primary payload and
`_workflow_cli_state_rows` returns only the old single last-stage row.

The metric is `workflow_cli_compound_completions_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]

_BROKEN = False

_RECORDS_NEW = '''def _workflow_cli_records(tool_output, command: str = "") -> list[dict]:
    """Every mutation result object paired with its invocation, in order (E-544).

    A compound command can complete several stages or runs, and each
    workflow.py invocation prints its own JSON object. Pair objects with the
    parsed invocations when their counts agree and keep only mutation verbs;
    fall back to the primary mutation payload so malformed or noisy output
    stays fail-open. Returns [] when no workflow result was parsed.
    """
    try:
        primary = _workflow_cli_payload(tool_output, command)
        if not isinstance(primary, dict) or not primary:
            return []
        text = command_output_text(tool_output).strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            single = parsed if isinstance(parsed, dict) else None
        except ValueError:
            single = None
        runs: list[dict] = []
        mutation_runs: list[dict] = []
        if command:
            try:
                from .workflow_cmd import MUTATION_VERBS, invocations
                runs = invocations(command)
            except Exception:
                runs = []
            mutation_runs = [run for run in runs
                             if run.get("verb") in MUTATION_VERBS]
        if single is not None:
            run = mutation_runs[-1] if mutation_runs else {}
            completed = single.get("completed")
            if isinstance(completed, list) and completed:
                completed_set = {str(s) for s in completed}
                for candidate in reversed(mutation_runs):
                    candidate_args = [str(a) for a
                                      in (candidate.get("args") or [])]
                    if _workflow_option_value(
                            candidate_args, "--stage") in completed_set:
                        run = candidate
                        break
            return [{
                "verb": str(run.get("verb") or ""),
                "args": [str(a) for a in (run.get("args") or [])],
                "data": single,
            }]
        objects = _json_objects(text)
        if not objects:
            return []
        if runs and len(runs) == len(objects):
            records: list[dict] = []
            for run, data in zip(runs, objects):
                verb = str(run.get("verb") or "")
                if verb not in MUTATION_VERBS:
                    continue
                records.append({
                    "verb": verb,
                    "args": [str(a) for a in (run.get("args") or [])],
                    "data": data,
                })
            if records:
                return records
        mutation_objects = [obj for obj in objects
                            if _looks_like_cli_mutation(obj)]
        if not mutation_objects:
            return [{"verb": "", "args": [], "data": primary}]
        if len(mutation_objects) == len(mutation_runs):
            return [{
                "verb": str(run.get("verb") or ""),
                "args": [str(a) for a in (run.get("args") or [])],
                "data": data,
            } for run, data in zip(mutation_runs, mutation_objects)]
        return [{"verb": "", "args": [], "data": data}
                for data in mutation_objects]
    except Exception:
        return []'''
_RECORDS_OLD = '''def _workflow_cli_records(tool_output, command: str = "") -> list[dict]:
    payload = _workflow_cli_payload(tool_output, command)
    if not payload:
        return []
    return [{"verb": "", "args": [], "data": payload}]
'''
_STATE_ROWS_NEW = '''def _workflow_cli_state_rows(root: str, command: str) -> list[dict]:
    """Every transition row the CLI reached when stdout was hidden (E-544).

    Derive one row per `complete` invocation from the run state captured
    before reconciliation cascades. A compound hidden command that completes
    several stages or runs reports every step; intermediate rows point at the
    next invocation stage, and only the last step of a run carries the store's
    final next/status. Fail-open: any missing piece is skipped.
    """
    try:
        from .workflow_cmd import invocations
        runs = invocations(command)
    except Exception:
        return []
    entries: list[tuple[str, str]] = []
    for run in runs:
        if run.get("verb") != "complete":
            continue
        args = [str(arg) for arg in (run.get("args") or [])]
        slug = _workflow_option_value(args, "--slug")
        stage = _workflow_option_value(args, "--stage")
        if slug and stage:
            entries.append((slug, stage))
    if not entries:
        return []
    states: dict[str, dict] = {}
    valid: list[tuple[int, str, str]] = []
    for index, (slug, stage) in enumerate(entries):
        if slug not in states:
            try:
                plugin_root = str(pathlib.Path(__file__).resolve().parents[3])
                if plugin_root not in sys.path:
                    sys.path.insert(0, plugin_root)
                from hooks.workflow import store
                state = store.read_state(str(root), slug)
            except Exception:
                state = {}
            states[slug] = state if isinstance(state, dict) else {}
        state = states[slug]
        completed = [str(s) for s in (state.get("completed") or [])]
        if not state or stage not in completed:
            continue
        valid.append((index, slug, stage))
    by_slug: dict[str, list[tuple[int, str, str]]] = {}
    for item in valid:
        by_slug.setdefault(item[1], []).append(item)
    later_stage: dict[int, str] = {}
    last_indexes: set[int] = set()
    for slug_items in by_slug.values():
        last_indexes.add(slug_items[-1][0])
        for earlier, later in zip(slug_items, slug_items[1:]):
            later_stage[earlier[0]] = later[2]
    rows: list[dict] = []
    for index, slug, stage in valid:
        state = states[slug]
        if index in last_indexes:
            nxt = state.get("current")
            row_status = str(state.get("status") or "")
        else:
            nxt = later_stage.get(index)
            row_status = "active"
        rows.append({
            "slug": slug,
            "stage": stage,
            "next": nxt,
            "status": row_status,
        })
    return rows'''
_STATE_ROWS_OLD = '''def _workflow_cli_state_rows(root: str, command: str) -> list[dict]:
    row = _workflow_cli_state_row(root, command)
    return [row] if row else []
'''

_SEO_TOKENS = ("- ISSUE-001 broken\n"
               "MAP: src/app.py — demo\n"
               "FIX: fix A (score: 9)\n"
               "APPLIED: shipped\n"
               "RESULT: 100 — PASS\n")


def _env(root: pathlib.Path) -> dict:
    home = pathlib.Path(root) / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "HOME": str(home)}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR", "HOOK_TYPE",
                "METODOLOJI_RUNTIME", "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    return env


def _project(root: pathlib.Path, name: str) -> pathlib.Path:
    path = (pathlib.Path(root) / name).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _caller(root: pathlib.Path) -> pathlib.Path:
    path = (pathlib.Path(root) / "caller it's cwd").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_file(path: pathlib.Path, text: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _copy_plugin(dest: pathlib.Path, *, broken: bool) -> pathlib.Path:
    plugin = pathlib.Path(dest).resolve()
    hooks = plugin / "hooks"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    shutil.copytree(ROOT / "hooks" / "engine", hooks / "engine", ignore=ignore)
    shutil.copytree(ROOT / "hooks" / "workflow", hooks / "workflow", ignore=ignore)
    scripts = hooks / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "hooks" / "scripts").glob("*.py"):
        shutil.copy2(path, scripts / path.name)
    for config_name in ("config.toml", "config.user.toml"):
        config_path = ROOT / config_name
        if config_path.is_file():
            shutil.copy2(config_path, plugin / config_name)
    manifest = ROOT / ".claude-plugin" / "plugin.json"
    if manifest.is_file():
        target = plugin / ".claude-plugin" / "plugin.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest, target)
    if broken:
        audit = hooks / "engine" / "modules" / "audit.py"
        text = audit.read_text(encoding="utf-8")
        if (_RECORDS_NEW not in text
                or _STATE_ROWS_NEW not in text):
            raise AssertionError("audit compound CLI helpers changed; update the bench control")
        text = text.replace(_RECORDS_NEW, _RECORDS_OLD, 1)
        text = text.replace(_STATE_ROWS_NEW, _STATE_ROWS_OLD, 1)
        audit.write_text(text, encoding="utf-8")
    return plugin


def _plugin_for(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return ROOT
    return _copy_plugin(pathlib.Path(root) / "plugin it's broken", broken=True)


def _workflow(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "scripts" / "workflow.py"),
         *args, "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(root), env=env)


def _audit(plugin: pathlib.Path, root: pathlib.Path, payload: dict):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"),
         "audit", "--runtime=claude"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(_caller(root)), env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _ctx(data: dict) -> str:
    hso = data.get("hookSpecificOutput") or {}
    return str(hso.get("additionalContext") or "")


def _sys(data: dict) -> str:
    return str(data.get("systemMessage") or "")


def _status(plugin: pathlib.Path, root: pathlib.Path, slug: str) -> dict:
    proc = _workflow(plugin, root, "status", "--slug", slug)
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return {}


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _project_arg(project: pathlib.Path) -> str:
    return shlex.quote(str(project))


def _prepare_seo(plugin: pathlib.Path, project: pathlib.Path) -> None:
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", _SEO_TOKENS)


def _set_cfg(project: pathlib.Path) -> None:
    _write_file(project / "docs" / "config.toml",
                '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n')


def _artifact_spec(run_id: str, stage_paths: dict | None = None) -> dict:
    if stage_paths is None:
        return {
            "id": run_id,
            "title": "Compound completion spec",
            "start": "one",
            "stages": [
                {"id": "one", "title": "One",
                 "evidence": {"kind": "artifact", "path": "go.md",
                              "contains": ["GO"], "min": 1},
                 "next": [{"to": "done"}]},
                {"id": "done", "title": "Done", "terminal": True},
            ],
        }
    stages = []
    names = list(stage_paths)
    for index, stage in enumerate(names):
        ev_path, token = stage_paths[stage]
        target = names[index + 1] if index + 1 < len(names) else "done"
        stages.append({
            "id": stage, "title": stage.title(),
            "evidence": {"kind": "artifact", "path": ev_path,
                         "contains": [token], "min": 1},
            "next": [{"to": target}],
        })
    stages.append({"id": "done", "title": "Done", "terminal": True})
    return {"id": run_id, "title": "Compound multi-stage spec",
            "start": names[0], "stages": stages}


def _create_run(plugin: pathlib.Path, project: pathlib.Path, slug: str,
                spec: dict) -> None:
    spec_path = project / f"{slug}.spec.json"
    _write_file(spec_path, json.dumps(spec))
    proc = _workflow(plugin, project, "create", "--spec", str(spec_path),
                     "--slug", slug)
    if proc.returncode != 0:
        raise AssertionError(proc.stdout + proc.stderr)


def _probe_compound_two_stages_announce_full_chain(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound stages project")
    _prepare_seo(plugin, project)
    script = _script(plugin)
    p = _project_arg(project)
    status = _workflow(plugin, project, "status", "--slug", "seo")
    first = _workflow(plugin, project, "complete", "--slug", "seo",
                      "--stage", "analyze")
    second = _workflow(plugin, project, "complete", "--slug", "seo",
                       "--stage", "map")
    cmd = (f"python3 {script} --project-root {p} status --slug seo && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage map")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": status.stdout + first.stdout + second.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (first.returncode == 0 and second.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and "seo: plan -> apply" in _ctx(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"status={state.get('status')} sys={_sys(data)!r}")


def _probe_compound_two_runs_both_announced(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound two runs project")
    _set_cfg(project)
    _create_run(plugin, project, "alpha", _artifact_spec("alpha"))
    _create_run(plugin, project, "beta", _artifact_spec("beta"))
    _write_file(project / "go.md", "GO\n")
    script = _script(plugin)
    p = _project_arg(project)
    first = _workflow(plugin, project, "complete", "--slug", "alpha",
                      "--stage", "one")
    second = _workflow(plugin, project, "complete", "--slug", "beta",
                       "--stage", "one")
    cmd = (f"python3 {script} --project-root {p} complete --slug alpha "
           f"--stage one && python3 {script} --project-root {p} complete "
           f"--slug beta --stage one")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": first.stdout + second.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    alpha = _status(plugin, project, "alpha")
    beta = _status(plugin, project, "beta")
    expected_a = "workflow 'alpha' completed (one -> completed)"
    expected_b = "workflow 'beta' completed (one -> completed)"
    ok = (first.returncode == 0 and second.returncode == 0
          and hook_proc.returncode == 0
          and alpha.get("status") == "completed"
          and beta.get("status") == "completed"
          and expected_a in _sys(data)
          and expected_b in _sys(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"alpha={alpha.get('status')} beta={beta.get('status')} "
                f"sys={_sys(data)!r}")


def _probe_success_then_refusal_announces_success(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound success refusal project")
    _set_cfg(project)
    _create_run(plugin, project, "alpha", _artifact_spec(
        "alpha", {"one": ("go.md", "GO"), "middle": ("go.md", "GO2")}))
    _create_run(plugin, project, "beta", _artifact_spec(
        "beta", {"one": ("missing.md", "MISS")}))
    _write_file(project / "go.md", "GO\nGO2\n")
    script = _script(plugin)
    p = _project_arg(project)
    success = _workflow(plugin, project, "complete", "--slug", "alpha",
                        "--stage", "one")
    refused = _workflow(plugin, project, "complete", "--slug", "beta",
                        "--stage", "one")
    cmd = (f"python3 {script} --project-root {p} complete --slug alpha "
           f"--stage one ; python3 {script} --project-root {p} complete "
           f"--slug beta --stage one")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": success.stdout + refused.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    alpha = _status(plugin, project, "alpha")
    beta = _status(plugin, project, "beta")
    expected = "workflow 'alpha' completed (one -> middle -> completed)"
    ok = (success.returncode == 0 and refused.returncode != 0
          and hook_proc.returncode == 0
          and alpha.get("status") == "completed"
          and beta.get("status") == "active"
          and beta.get("current") == "one"
          and expected in _sys(data)
          and "workflow 'beta' completed" not in _sys(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"alpha={alpha.get('status')} beta={beta.get('current')},{beta.get('status')} "
                f"sys={_sys(data)!r}")


def _probe_hidden_compound_same_run_full_chain(root):
    plugin = _plugin_for(root)
    project = _project(root, "hidden compound same run project")
    _prepare_seo(plugin, project)
    script = _script(plugin)
    p = _project_arg(project)
    for stage in ("analyze", "map"):
        proc = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", stage)
        if proc.returncode != 0:
            raise AssertionError(proc.stdout + proc.stderr)
    cmd = (f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze > a.out && python3 {script} --project-root {p} "
           f"complete --slug seo --stage map > b.out")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"exit_code": 0, "stdout": ""},
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and "seo: plan -> apply" in _ctx(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"status={state.get('status')} sys={_sys(data)!r}")


def _probe_hidden_compound_two_runs_both_announced(root):
    plugin = _plugin_for(root)
    project = _project(root, "hidden compound two runs project")
    _set_cfg(project)
    _create_run(plugin, project, "alpha", _artifact_spec("alpha"))
    _create_run(plugin, project, "beta", _artifact_spec("beta"))
    _write_file(project / "go.md", "GO\n")
    for slug in ("alpha", "beta"):
        proc = _workflow(plugin, project, "complete", "--slug", slug,
                         "--stage", "one")
        if proc.returncode != 0:
            raise AssertionError(proc.stdout + proc.stderr)
    script = _script(plugin)
    p = _project_arg(project)
    cmd = (f"python3 {script} --project-root {p} complete --slug alpha "
           f"--stage one > a.out && python3 {script} --project-root {p} "
           f"complete --slug beta --stage one > b.out")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"output": {"exit": 0, "output": ""}},
    }
    hook_proc, data = _audit(plugin, project, payload)
    alpha = _status(plugin, project, "alpha")
    beta = _status(plugin, project, "beta")
    expected_a = "workflow 'alpha' completed (one -> completed)"
    expected_b = "workflow 'beta' completed (one -> completed)"
    ok = (hook_proc.returncode == 0
          and alpha.get("status") == "completed"
          and beta.get("status") == "completed"
          and expected_a in _sys(data)
          and expected_b in _sys(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"alpha={alpha.get('status')} beta={beta.get('status')} "
                f"sys={_sys(data)!r}")


def _probe_equals_stage_forms_with_trailing_status(root):
    plugin = _plugin_for(root)
    project = _project(root, "equals stage project")
    _prepare_seo(plugin, project)
    script = _script(plugin)
    p = _project_arg(project)
    status1 = _workflow(plugin, project, "status", "--slug", "seo")
    first = _workflow(plugin, project, "complete", "--slug", "seo",
                      "--stage=analyze")
    second = _workflow(plugin, project, "complete", "--slug", "seo",
                       "--stage=map")
    status2 = _workflow(plugin, project, "status", "--slug", "seo")
    cmd = (f"python3 {script} --project-root {p} status --slug seo && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage=analyze && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage=map && "
           f"python3 {script} --project-root {p} status --slug seo")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": (status1.stdout + first.stdout + second.stdout
                          + status2.stdout),
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (first.returncode == 0 and second.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and "seo: plan -> apply" in _ctx(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"status={state.get('status')} sys={_sys(data)!r}")


PROBES = (
    _probe_compound_two_stages_announce_full_chain,
    _probe_compound_two_runs_both_announced,
    _probe_success_then_refusal_announces_success,
    _probe_hidden_compound_same_run_full_chain,
    _probe_hidden_compound_two_runs_both_announced,
    _probe_equals_stage_forms_with_trailing_status,
)

PROBE_NAMES = (
    "a compound `status && complete analyze && complete map` announces the full chain starting at analyze, not only the last mutation's map",
    "two runs completed by one compound command announce both workflow completions",
    "a successful complete followed by a refused complete (separated by `;`) still cascades and announces the successful run while the refused run stays unchanged",
    "a hidden-stdout compound command completing two stages of one run derives both state rows and announces the full chain",
    "a hidden-stdout compound command completing two different runs announces both completions",
    "compound `--stage=value` completions with trailing status reads announce every completed stage from its own arguments",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e544-compound-completions-"))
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
    print("workflow_cli_compound_completions_accuracy="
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
