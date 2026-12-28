#!/usr/bin/env python3
"""bench_opencode_spawn_windows_hide — does every OpenCode bridge spawn hide its console?

    python3 scripts/bench/bench_opencode_spawn_windows_hide.py --samples docs/experiments/E-579/raw/samples.jsonl
    python3 scripts/bench/bench_opencode_spawn_windows_hide.py --broken   # rule-7 control

On Windows, `child_process.spawnSync` without `windowsHide: true` opens a new
console window for a console-subsystem child when the parent has no console
(desktop launcher, mintty, detached process). The OpenCode bridge spawns the
Python engine on every tool call and session event, so each unguarded spawn
flashes a window over the user's desktop and steals focus.

Probes (closed set — the three `spawnSync` calls in runtime.ts are enumerated
by scanning the shipped TypeScript sources, never hand-listed):
  1. every child-process call in opencode-plugin/src/runtime.ts passes an
     options object with `windowsHide: true` (exactly three call sites)
  2. the `resolvePython` interpreter probe call passes `windowsHide: true`
  3. the `spawnEngine` call passes `windowsHide: true`
  4. the `runPluginScript` call passes `windowsHide: true`
  5. every child-process spawn/exec call in every shipped `opencode-plugin/**/*.ts`
     file passes `windowsHide: true` and no call sets `shell: true`
  6. runtime.ts still imports only Node builtins and still exports
     `discoverRoot`, `resolvePython`, `spawnEngine`, `runPluginScript`, `TIMEOUTS`

`--broken` strips the `windowsHide: true` option lines from runtime.ts (the
pre-E-579 source) and runs the same probes over that copy.

The metric is `opencode_spawn_windows_hide_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]

_BROKEN = False

_CALL_RE = re.compile(r"\b(spawn|spawnSync|exec|execSync|execFile|execFileSync)\s*\(")
_WINDOWS_HIDE_TRUE = re.compile(r"\bwindowsHide\s*:\s*true\b")
_SHELL_TRUE = re.compile(r"\bshell\s*:\s*true\b")
_EXPORT_RE = re.compile(r"\bexport\s+(?:function|const|interface|type)\s+([A-Za-z_][A-Za-z0-9_]*)")
_BUILTIN_IMPORT_RE = re.compile(r"""from\s+["'](node:[a-z_/]+)["']""")
_ANY_IMPORT_RE = re.compile(r"""\bfrom\s+["']([^"']+)["']""")

_REQUIRED_EXPORTS = {"discoverRoot", "resolvePython", "spawnEngine", "runPluginScript", "TIMEOUTS"}


def _strip_comments(src: str) -> str:
    """Blank out // and /* */ comments while keeping string literals verbatim."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = src[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    out.append(src[i + 1])
                    i += 2
                    continue
                i += 1
                if c == quote:
                    break
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _call_end(src: str, start: int) -> int:
    """Index just past the `)` matching the `(` at `start`, string-aware."""
    depth = 0
    i, n = start, len(src)
    while i < n:
        ch = src[i]
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                if src[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _split_args(body: str) -> list[str]:
    """Split the text between the call parens at top-level commas."""
    args: list[str] = []
    depth = 0
    start = 0
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                if body[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if body[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(body[start:i].strip())
            start = i + 1
        i += 1
    tail = body[start:].strip()
    if tail:
        args.append(tail)
    return args


def _calls(src: str) -> list[dict]:
    """Every child-process call in one source file with its top-level args."""
    clean = _strip_comments(src)
    found: list[dict] = []
    for match in _CALL_RE.finditer(clean):
        open_idx = match.end() - 1
        end = _call_end(clean, open_idx)
        body = clean[open_idx + 1:end - 1]
        found.append({
            "name": match.group(1),
            "args": _split_args(body),
            "body": body,
        })
    return found


def _options_arg(call: dict) -> str | None:
    """The object-literal argument of a spawn/exec call, if any."""
    for arg in call["args"]:
        if arg.startswith("{"):
            return arg
    return None


def _guarded(call: dict) -> tuple[bool, str]:
    """True when the call passes windowsHide:true and never uses a shell."""
    options = _options_arg(call)
    if options is None:
        return False, "no options object passed"
    if not _WINDOWS_HIDE_TRUE.search(options):
        return False, "options object has no `windowsHide: true`"
    if _SHELL_TRUE.search(options):
        return False, "options object sets `shell: true`"
    return True, "windowsHide: true"


def _plugin_sources(root: pathlib.Path) -> dict[str, str]:
    """Every shipped .ts file of the plugin, plus the broken-arm rewrite."""
    sources: dict[str, str] = {}
    base = root / "opencode-plugin"
    for path in sorted(base.rglob("*.ts")):
        if "node_modules" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if _BROKEN and path == base / "src" / "runtime.ts":
            text = "".join(
                line for line in text.splitlines(keepends=True)
                if not re.match(r"^\s*windowsHide\s*:\s*true,?\s*$", line)
            )
        sources[path.relative_to(base).as_posix()] = text
    return sources


def _runtime_sources(root: pathlib.Path) -> dict[str, str]:
    sources = _plugin_sources(root)
    return {k: v for k, v in sources.items() if k == "src/runtime.ts"}


def _classify(call: dict) -> str:
    body = call["body"]
    if "import sys" in body:
        return "resolvePython"
    if "--runtime=" in body:
        return "spawnEngine"
    if "scriptRel" in body:
        return "runPluginScript"
    return ""


def _probe_runtime_calls_guarded(root: pathlib.Path) -> tuple[bool, str]:
    sources = _runtime_sources(root)
    if "src/runtime.ts" not in sources:
        return False, "opencode-plugin/src/runtime.ts missing"
    calls = _calls(sources["src/runtime.ts"])
    if len(calls) != 3:
        return False, f"expected 3 child-process calls, scanned {len(calls)}"
    bad = []
    for call in calls:
        ok, detail = _guarded(call)
        if not ok:
            bad.append(f"{_classify(call) or call['name']}: {detail}")
    if bad:
        return False, "; ".join(bad)
    return True, f"{len(calls)}/{len(calls)} calls pass windowsHide: true"


def _probe_named_site_guarded(root: pathlib.Path, site: str) -> tuple[bool, str]:
    sources = _runtime_sources(root)
    if "src/runtime.ts" not in sources:
        return False, "opencode-plugin/src/runtime.ts missing"
    calls = _calls(sources["src/runtime.ts"])
    for call in calls:
        if _classify(call) == site:
            ok, detail = _guarded(call)
            return ok, f"{site}: {detail}"
    return False, f"{site}: call site not found"


def _probe_resolve_python_guarded(root: pathlib.Path) -> tuple[bool, str]:
    return _probe_named_site_guarded(root, "resolvePython")


def _probe_spawn_engine_guarded(root: pathlib.Path) -> tuple[bool, str]:
    return _probe_named_site_guarded(root, "spawnEngine")


def _probe_run_plugin_script_guarded(root: pathlib.Path) -> tuple[bool, str]:
    return _probe_named_site_guarded(root, "runPluginScript")


def _probe_all_plugin_calls_guarded(root: pathlib.Path) -> tuple[bool, str]:
    sources = _plugin_sources(root)
    if not sources:
        return False, "no TypeScript sources found under opencode-plugin/"
    total, bad = 0, []
    for rel, text in sources.items():
        for call in _calls(text):
            total += 1
            ok, detail = _guarded(call)
            if not ok:
                bad.append(f"{rel}: {call['name']} {detail}")
    if not total:
        return False, "no child-process calls found; probe scanned nothing"
    if bad:
        return False, "; ".join(bad[:4])
    return True, f"{total}/{total} child-process calls across {len(sources)} files pass windowsHide: true"


def _probe_runtime_module_shape(root: pathlib.Path) -> tuple[bool, str]:
    sources = _runtime_sources(root)
    if "src/runtime.ts" not in sources:
        return False, "opencode-plugin/src/runtime.ts missing"
    text = sources["src/runtime.ts"]
    imports = _ANY_IMPORT_RE.findall(text)
    external = [name for name in imports if not name.startswith("node:")]
    if external:
        return False, f"unexpected external imports: {external}"
    exports = set(_EXPORT_RE.findall(text))
    missing = sorted(_REQUIRED_EXPORTS - exports)
    if missing:
        return False, f"missing exports: {missing}"
    return True, f"{len(imports)} builtin import(s), {len(_REQUIRED_EXPORTS)} exports present"


PROBE_NAMES = (
    "every child-process call in opencode-plugin/src/runtime.ts passes windowsHide: true (exactly three call sites)",
    "the resolvePython interpreter probe call passes windowsHide: true",
    "the spawnEngine call passes windowsHide: true",
    "the runPluginScript call passes windowsHide: true",
    "every child-process call in every shipped opencode-plugin/**/*.ts passes windowsHide: true and none sets shell: true",
    "runtime.ts imports only Node builtins and still exports discoverRoot, resolvePython, spawnEngine, runPluginScript and TIMEOUTS",
)

PROBES = (
    _probe_runtime_calls_guarded,
    _probe_resolve_python_guarded,
    _probe_spawn_engine_guarded,
    _probe_run_plugin_script_guarded,
    _probe_all_plugin_calls_guarded,
    _probe_runtime_module_shape,
)


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", default="", help="write per-probe JSONL samples here")
    args = ap.parse_args()
    _BROKEN = args.broken

    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        try:
            ok, detail = probe(ROOT)
        except Exception as exc:  # a crashed probe is a failed check, never a pass
            ok, detail = False, f"probe crashed: {type(exc).__name__}: {exc}"
        records.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "broken" if _BROKEN else "product"})

    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    passed = sum(1 for record in records if record["ok"])
    total = len(records)
    for record in records:
        print(f"  {'ok  ' if record['ok'] else 'FAIL'}  {record['check']}: {record['detail']}")
    print(f"opencode_spawn_windows_hide_accuracy={passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
