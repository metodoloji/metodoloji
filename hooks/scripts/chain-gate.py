#!/usr/bin/env python3
"""chain-gate.py — the chain spec's command-evidence dispatcher.

The workflow kernel owns ORDER; the gates own VERDICTS. This script is the one
place where the two meet, and it holds no rule of its own: for a stage it asks
the subsystem the hooks and audits already trust, and returns that answer as an
exit code.

    experiment                the story's declared basis: E refs run_experiment.py
                              --verify (HMAC + trust ring), STRUCT refs resolve
                              to a valid declaration, Test refs name a real test
    implementation-readiness  create-record.py --check
    sprint-planning           create-record.py --check
    story                     guard._validate_story_metadata + chain check
    quality-review            QR Status: APPROVED + sync-story-qr.py --check
    production-readiness      create-record.py --check

Exit codes match the kernel's `command` evidence contract:
    0 = the stage's evidence holds
    1 = it does not (the reason is printed)
    2 = cannot establish it — a missing tool or record, never a silent pass

A run is identified by its slug (`S-005`: one run per story), and every record
is resolved from it: story → sprint → IR. Nothing is project-global, so one
story's completion cannot be proven by another story's record.

Usage:
    chain-gate.py --stage story --slug S-005 --project-root .
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import shlex
import subprocess
import sys

_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

STAGES = ("experiment", "implementation-readiness", "sprint-planning",
          "story", "quality-review", "production-readiness")

_RECORD_DIRS = {
    "experiment": ("docs/experiments",),
    "ir": ("docs/development",),
    "sp": ("docs/development",),
    "story": ("docs/development/stories",),
    "qr": ("docs/quality", "docs/development"),
    "pr": ("docs/development",),
}
_PREFIX = {"experiment": "E", "ir": "IR", "sp": "SP", "story": "S",
           "qr": "QR", "pr": "PR"}

_SLUG = ""


def _say(msg: str) -> int:
    print(msg)
    return 1


_EXCERPT_LIMIT = 300

# A re-run is a real measurement, not a lint: the plugin-wide 120 s command
# timeout would kill a legitimate load bench. Default 5 min, overridable.
_DEFAULT_REPRODUCE_TIMEOUT = 300
_DEFAULT_REPRODUCE_TIMEOUT_MIN = 60
_MAX_REPRODUCE_TIMEOUT = 3600


def _excerpt(text: str, limit: int = _EXCERPT_LIMIT) -> str:
    """A tool's fault output, cut on LINE boundaries and counted (E-194).

    Both failure paths used `out[:300]`. A schema check that listed twelve
    defects printed five and a half of them: the live message ended
    `… missing or placeholder field 'Experime` — cut mid-word, with no sign
    that seven more defects followed. The gate then blocked the stage while
    hiding most of the reason, so each rerun revealed the next few. Lines are
    now kept whole while they fit inside the bound, and what was dropped is
    named (`… (+7 more lines)`); a first line too long to fit falls back to the
    shared cutter, which marks the elision and never halves a token.
    """
    lines = str(text).strip("\n").splitlines()
    kept: list[str] = []
    used = 0
    for line in lines:
        cost = len(line) + (1 if kept else 0)
        if used + cost > limit:
            break
        kept.append(line)
        used += cost
    if not kept:
        from hooks.engine.modules.utils import brief_text
        return brief_text(lines[0] if lines else "", limit)
    body = "\n".join(kept)
    hidden = len(lines) - len(kept)
    if hidden:
        # Its own line, so every kept line stays verbatim and can be quoted.
        body += f"\n… (+{hidden} more line{'' if hidden == 1 else 's'})"
    return body


def _cannot(msg: str) -> int:
    print(msg)
    return 2


def _record(root: pathlib.Path, kind: str, record_id: str) -> pathlib.Path | None:
    """A record by id, wherever its owner files it (`E-108` → docs/experiments/).

    Identity resolves through the state module's one id reader, so a
    title-slug record (`E-056-gate-heading-guard.md`, a shape the record
    inventory accepts) and a differently padded spelling (`SP-9` vs
    `SP-009.md`) name the file they mean. The literal `<id>.md` path this
    replaces reported a record that exists as "not found", and the chain gate
    read that as a broken chain. Two files claiming one id stay unresolved:
    an ambiguous id is not an anchor.
    """
    prefix = _PREFIX[kind]
    rid = record_id if re.match(rf"^{prefix}-\d", record_id) else (
        f"{prefix}-{record_id}")
    from hooks.engine.modules import state
    matches = state.record_files(root, rid, _RECORD_DIRS[kind])
    return matches[0] if len(matches) == 1 else None


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _status(path: pathlib.Path) -> str:
    """A STORY's lifecycle status, through the engine's single reader.

    This used to be a fourth status reader of its own: it looked for a bold
    `**Status:**` bullet anywhere in the file, preferring it over the table row
    and never seeing the frontmatter. On cloud-mail S-042 the first such bullet
    is inside the nested `## Quality Record` section (`Status: approved`), so
    this stage refused a story that declares `Status: done` twice (frontmatter
    and metadata table) while the commit gate read `done`. One question, two
    answers — the config reader is the answer, and it now skips nested record
    sections so both surfaces read the story's own declaration.
    """
    from hooks.engine.modules.config import story_status
    return story_status(_read(path))


def _run(argv: list[str], timeout: int = 120) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 2, f"cannot run {pathlib.Path(argv[0]).name}: {exc}"
    return proc.returncode, (proc.stdout or proc.stderr or "").strip()


# Statuses that CONTRADICT the stage a record gates. Each stage here is named
# after a record's own readiness verdict, and `create-record.py --check` only
# asks whether the Status word is in the schema's vocabulary — so the stage
# named `implementation-readiness` accepted an IR whose Status read NOT-READY
# (a live record: cloud-mail IR-003), and would have accepted BLOCKED too. The
# gate answered "the record parses", never "the record says ready".
#
# Only a status that declares the stage FAILED refuses. A draft status is
# admitted on purpose: `preparing` is a PR being assembled and `planned` is a
# sprint that has not opened, and both are the normal state while the run that
# reads them is working. Refusing drafts would deny every done story in both
# live projects over a release that ships later — the deploy gate owns the act,
# this stage owns the record.
_RECORD_CONTRADICTIONS = {
    "ir": {"NOT-READY", "BLOCKED"},
    "sp": {"CANCELLED"},
    "pr": {"ROLLED-BACK"},
}


def _check(root: pathlib.Path, kind: str, paths: list[pathlib.Path]) -> int:
    """Ask create-record.py about each record's schema, then read its verdict."""
    from hooks.engine.modules.config import story_status
    checker = _ROOT / "scripts" / "create-record.py"
    contradictions = _RECORD_CONTRADICTIONS.get(kind, set())
    for path in paths:
        rc, out = _run([sys.executable, str(checker), "--check", str(path)])
        if rc != 0:
            return _say(f"{path.name}: schema check failed — {_excerpt(out)}")
        verdict = story_status(_read(path)).upper()
        if verdict in contradictions:
            return _say(f"{path.name}: Status '{verdict}' — this stage completes "
                        f"on a record that does not contradict it. "
                        f"Resolve the record (or the reason it is "
                        f"{verdict.lower()}) before continuing the chain.")
    print(f"{kind}: {len(paths)} record(s) pass the schema check")
    return 0


# --- the run's identity -------------------------------------------------------

def _story(root: pathlib.Path) -> pathlib.Path | None:
    """The S record this run is about: its slug, or the project's only story."""
    if re.match(r"^S-\d+(?:-\d+)*$", _SLUG):
        return _record(root, "story", _SLUG)
    stories = sorted((root / "docs" / "development" / "stories").glob("S-*.md"))
    return stories[0] if len(stories) == 1 else None


def _sprint(root: pathlib.Path) -> pathlib.Path | None:
    story = _story(root)
    if story is None:
        return None
    m = re.search(r"\bSP-(\d+(?:-\d+)*)\b", _read(story))
    return _record(root, "sp", f"SP-{m.group(1)}") if m else None


# --- stage gates --------------------------------------------------------------

def _gate_experiment(root: pathlib.Path) -> int:
    """Resolve the story's declared basis wherever the story declares it.

    The story template offers four claims, and only one of them is an E record:
    `Experiment: E-NNN` (measured), `Experiment: STRUCT-NNN` (declared, no
    measurable claim), `Test: path::name` (a specification decided by a named
    test), and `[HYPOTHESIS]` (no code permission). Reading only the
    frontmatter `experiment_refs` made the other three invisible at the chain's
    first stage: a legitimate STRUCT-only story failed as "no measured basis",
    and an AC-level E reference was ignored in favour of a frontmatter list
    that might not name it. The gate now uses the same parsers and resolvers as
    the write/story gates, so a basis that can close a story can also enter the
    chain — and a malformed one fails here, not three stages later.

    Tier 1 is the one documented exception: a trivial/doc/hotfix story has no
    measured basis by policy (`config.story_rigor_tier`, README "Rigor tiers").
    The tier is read from the story itself, so a run's `--flag tier=1` cannot
    loosen a Tier 3 story's gate. Tier 1 exempts the RECORD, never the approval
    a code write needs.
    """
    from hooks.engine.modules import guard, story_records
    from hooks.engine.modules.config import story_rigor_tier
    story = _story(root)
    if story is None:
        return _cannot(f"no story record for '{_SLUG}' — the run has no identity")
    text = _read(story)

    e_ids: set[str] = set()
    struct_ids: set[str] = set()
    tests: list[str] = []
    for ac in guard._parse_ac_metadata(text):
        ref = (ac.get("experiment") or "").strip()
        if ref.startswith("E-"):
            e_ids.add(ref)
        elif ref.startswith("STRUCT-"):
            struct_ids.add(ref)
        if ac.get("test"):
            tests.append(str(ac["test"]).strip())
    for r in story_records._parse_experiment_refs(text):
        rid = str(r.get("id", "")).strip()
        if rid.startswith("E-"):
            e_ids.add(rid)
        elif rid.startswith("STRUCT-"):
            struct_ids.add(rid)

    if not e_ids and not struct_ids and not tests:
        if story_rigor_tier(text) == 1:
            print(f"experiment: {story.name} declares Rigor Tier 1 — no "
                  f"experiment reference required")
            return 0
        return _say(f"{story.name} declares no measured, declared or "
                    f"test-decided basis — a story with no basis has no chain "
                    f"to enter (Rigor Tier 1 is the only exception)")

    for sid in sorted(struct_ids):
        reason = guard._structural_declaration_reason(sid, str(root))
        if reason:
            return _say(f"{reason}")

    verifier = (_ROOT / "skills" / "research-experiment" / "scripts"
                / "run_experiment.py")
    for rid in sorted(e_ids):
        path = _record(root, "experiment", rid)
        if path is None:
            return _say(f"{rid}: record not found under docs/experiments/")
        rc, out = _run([sys.executable, str(verifier), "--verify",
                        "--record", str(path), "--project-root", str(root)])
        if rc != 0:
            # rc 3 is "no gate key here" — name it instead of calling it forged.
            label = {1: "not verified", 2: "advisory-blocked",
                     3: "cannot verify (no gate key on this machine)"}.get(rc, f"rc {rc}")
            return _say(f"{rid}: {label} — {_excerpt(out)}")

    if tests:
        problem = guard._dangling_test_problem(text, str(root))
        if problem:
            return _say(problem)

    parts = []
    if e_ids:
        parts.append(f"{len(e_ids)} approved experiment reference(s) verify")
    if struct_ids:
        parts.append(f"{len(struct_ids)} structural declaration(s) resolve")
    if tests:
        parts.append(f"{len(tests)} test-decided specification(s) resolve")
    print("experiment: " + ", ".join(parts))
    return 0


_READINESS_INPUT_RE = re.compile(
    r"^\s*-\s*\*\*Readiness input:?\*\*:?\s*(.+?)\s*$", re.MULTILINE)


def _gate_ir(root: pathlib.Path) -> int:
    """The IR the run's sprint names — a story run borrows its sprint's gate.

    The sprint's `Readiness input` FIELD is the declaration; a body mention is
    prose. Scanning the whole document for the first `IR-NNN` let a note about
    a superseded record decide which readiness the chain borrows — the reverse
    ordering of the live SP-003 (`Readiness input: IR-004 … supersedes IR-003`)
    would have gated the run on the NOT-READY record it replaced. The verdict
    is then read for real: a NOT-READY IR is not implementation readiness.
    """
    sprint = _sprint(root)
    if sprint is None:
        return _cannot(f"no sprint record reachable from '{_SLUG}'")
    sprint_text = _read(sprint)
    field = _READINESS_INPUT_RE.search(sprint_text)
    m = re.search(r"\bIR-(\d+(?:-\d+)*)\b",
                  field.group(1) if field else sprint_text)
    if not m:
        return _say(f"{sprint.name} names no IR — sprint planning started "
                    f"without Gate 1")
    path = _record(root, "ir", f"IR-{m.group(1)}")
    if path is None:
        return _say(f"IR record not found: IR-{m.group(1)}")
    return _check(root, "ir", [path])


def _gate_sp(root: pathlib.Path) -> int:
    sprint = _sprint(root)
    if sprint is None:
        return _cannot(f"no sprint record reachable from '{_SLUG}'")
    return _check(root, "sp", [sprint])


def _gate_story(root: pathlib.Path) -> int:
    from hooks.engine.modules import freshness, guard, story_quality
    story = _story(root)
    if story is None:
        return _cannot(f"no story record for '{_SLUG}' — expected "
                       f"docs/development/stories/{_SLUG}.md")
    text = _read(story)
    ok, why = guard._validate_story_metadata(text)
    if not ok:
        return _say(f"{story.name}: metadata — {why}")
    from hooks.engine.modules.config import status_expects_review
    status = _status(story)
    if not status_expects_review(status):
        return _say(f"{story.name}: Status '{status}' — a story stage completes "
                    f"only at review or done")
    # One frozen read operation: chain validation and the QR approval row read
    # the same story/record trees, so the batch-scoped record globs and chain
    # texts answer from one snapshot instead of re-listing per ask (E-305,
    # E-307). The gate itself stays read-only; a later call sees a new tree.
    with freshness.batch():
        ok, why = story_quality._validate_methodology_chain(
            text, story.relative_to(root).as_posix(), str(root))
        if not ok:
            return _say(f"{story.name}: chain — {why}")
        approval = story_quality._check_qr_approval(
            str(root), "chain", story=story.name)
        if approval.get("decision") != "allow":
            return _say(approval["reason"])
    rc = _reproduce_check(root, text, story)
    if rc != 0:
        return rc
    print(f"story: {story.name} metadata and chain hold")
    return 0


def _story_e_refs(text: str) -> list[str]:
    """The E records a story's ACs and frontmatter name, in order."""
    from hooks.engine.modules import guard, story_records
    found: list[str] = []
    for ac in guard._parse_ac_metadata(text):
        ref = (ac.get("experiment") or "").strip()
        if ref.startswith("E-") and ref not in found:
            found.append(ref)
    for r in story_records._parse_experiment_refs(text):
        rid = str(r.get("id", "")).strip()
        if rid.startswith("E-") and rid not in found:
            found.append(rid)
    return found


def _reproduce_check(root: pathlib.Path, text: str, story: pathlib.Path) -> int:
    """Re-run each declared E record's command before the story closes.

    An APPROVED record only says the number was produced under control; it says
    nothing about whether the number is still true of this code. S-028 closed a
    story on a contract whose value came back different on a rerun, and no gate
    ran the command, so nothing noticed (E-098).

    Off by default: a bench can take minutes and this gate runs on every story
    close. `warn` reports and lets the stage complete; `deny` blocks it.
    """
    from hooks.engine.modules.config import reproduce_mode
    mode = reproduce_mode()
    if mode == "off":
        return 0
    refs = _story_e_refs(text)
    if not refs:
        return 0
    verifier = (_ROOT / "skills" / "research-experiment" / "scripts"
                / "run_experiment.py")
    failures: list[str] = []
    for rid in refs:
        path = _record(root, "experiment", rid)
        if path is None:
            continue        # the experiment stage owns existence; not this gate's call
        rc, out = _run([sys.executable, str(verifier), "--reproduce",
                        "--record", str(path), "--project-root", str(root)],
                       timeout=_reproduce_timeout())
        # rc 2 = no measurement command to re-run: a record that was never
        # re-runnable, which is a finding but not a wrong number.
        if rc == 1:
            failures.append(f"{rid}: {_excerpt(out)}")
        elif rc == 2:
            print(f"reproduce: {rid} has no re-runnable command — skipped")
    if not failures:
        print(f"reproduce: {len(refs)} record(s) still yield their recorded value")
        return 0
    detail = "; ".join(failures)
    if mode == "warn":
        print(f"reproduce: WARN — {detail}")
        return 0
    return _say(f"{story.name}: reproduce failed — {detail}")


def _reproduce_timeout() -> int:
    """Seconds a re-run may take: METODOLOJI_REPRODUCE_TIMEOUT, clamped."""
    raw = os.environ.get("METODOLOJI_REPRODUCE_TIMEOUT", "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = _DEFAULT_REPRODUCE_TIMEOUT
    return max(_DEFAULT_REPRODUCE_TIMEOUT_MIN, min(value, _MAX_REPRODUCE_TIMEOUT))


_SYNC_MODULE: dict[str, object] = {}


def _sync_module():
    """The QR reconciler, loaded by path (its filename is hyphenated)."""
    if "mod" not in _SYNC_MODULE:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "sync_story_qr", _ROOT / "scripts" / "sync-story-qr.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _SYNC_MODULE["mod"] = mod
    return _SYNC_MODULE["mod"]


def _qr_for_story(root: pathlib.Path, story: pathlib.Path) -> pathlib.Path | None:
    """The OPERATIVE QR record for this story — one resolver for every surface.

    A story is covered by whatever the QR records declare in any live shape
    (`| Story |`, `- **Story:**`, `- **Stories:** …`, a `# QR-011 — S-001, …`
    heading), and several records may cover one story because a re-review is a
    new record (`QR-001` REJECTED -> `QR-002` APPROVED naming it in
    `- **Previous:**`, likewise QR-014/015 and QR-016/017). Which of them speaks
    is a real rule — supersede, then approval, then lineage — so it lives in ONE
    place: `sync-story-qr.py`'s `qr_ownership`, the same reader that decides
    which record's table `--apply` repairs.

    Duplicating the rule here is what let this gate answer `QR-010` for S-006
    while the syncer answered `QR-011`: two surfaces, one question, two verdicts.
    """
    from hooks.engine.modules import story_quality
    rel = story.relative_to(root).as_posix()
    index, _ = _sync_module().qr_ownership(root)
    aliases = story_quality._unit_declaration_aliases(
        str(root), _read(story), rel)
    # Ask by every name the unit answers to: a mirror record's native file name
    # is not the key its QR was indexed under (`| Story | S-046 |` owning the
    # native S-045 is the E-032 pair, and the syncer indexes the record's file,
    # not the native's).
    by_alias = {key.lower(): value for key, value in index.items()}
    for alias in [story.name, *sorted(aliases)]:
        resolved = by_alias.get(alias.lower(), "")
        if resolved and (root / resolved).is_file():
            return root / resolved
    # The syncer indexes `docs/quality`; a record placed under `docs/development`
    # is still a QR record, so fall back to the coverage scan over unit aliases.
    for path in sorted((root / "docs" / "development").glob("QR-*.md")):
        if path.name.startswith("_"):
            continue
        if any(story_quality._record_covers_story(_read(path), path, alias, alias)
               for alias in aliases):
            return path
    return None


def _gate_qr(root: pathlib.Path) -> int:
    story = _story(root)
    if story is None:
        return _cannot(f"no story record for '{_SLUG}'")
    path = _qr_for_story(root, story)
    if path is None:
        return _say(f"no QR record declares {story.stem} — quality has no record")
    from hooks.engine.modules import story_quality
    status = story_quality._qr_status(_read(path))
    if not story_quality._qr_is_approved(_read(path)):
        return _say(f"{path.name}: Status '{status}' — a quality stage completes "
                    f"only on APPROVED")
    # Scoped to THIS run: the project-wide `--check` also reports every other
    # story's drift, which would block a clean story on a neighbour's defect.
    rows = [r for r in _sync_module().compute_sync_rows(root)
            if r["story"] == story.name]
    # Only the verdict-bearing signals: a stale embedded table or a corrupt
    # record. `dangling`/`repair` are path hygiene, which the syncer's own
    # `--check` already reports; failing a reviewed story over its QR PATH would
    # turn this gate into a lint pass.
    bad = [r for r in rows if r["needs_sync"] or r["unreadable"]]
    if bad:
        row = bad[0]
        why = ("record is not readable" if row["unreadable"]
               else f"{row['pending']} pending row(s) under an APPROVED QR")
        from hooks.engine.modules.utils import plugin_project_cmd
        return _say(f"{story.name}: {why}; run "
                    f"`{plugin_project_cmd('scripts/sync-story-qr.py', root, '--apply')}`")
    # An approval must cover the unit it approves: a QR that records item-level
    # evidence but omits a DoD item the story declares approved that item
    # unverified. Not mechanically fixable like the drift above, so it names the
    # missing ids instead of pointing at `--apply`.
    uncovered = [r for r in rows if r.get("uncovered")]
    if uncovered:
        row = uncovered[0]
        return _say(f"{story.name}: {row['qr']} approves the story but records "
                    f"no evidence for {', '.join(row['uncovered'])} — add the "
                    f"missing DoD item(s) to the QR or drop the claim")
    print(f"quality-review: {path.name} APPROVED and its table is coherent")
    return 0


def _gate_pr(root: pathlib.Path) -> int:
    """A PR record that DECLARES this story — or the story is Tier 1/2.

    The deploy guard skips the PR requirement for Tier 1/2
    (`story_quality._find_done_stories_without_pr`, `min_tier=3`), so demanding
    it here made the same policy unreachable the experiment stage did: a Tier 1
    release that declared `deploy=true` reached this stage and could not clear
    it without a record the tier says it does not need.

    Coverage is the declaration vocabulary, not a substring of the body. Two
    live disagreements came from `story.stem in text`: a PR that declared only
    the native `Story key` (`1-3-…`) denied S-003 here while the deploy gate
    counted the same unit covered, and a PR that merely printed a range
    (`S-001…S-006`) in a status table passed S-001, which no record declares.
    """
    from hooks.engine.modules import story_quality
    from hooks.engine.modules.config import story_rigor_tier
    story = _story(root)
    if story is None:
        return _cannot(f"no story record for '{_SLUG}'")
    tier = story_rigor_tier(_read(story))
    if tier < 3:
        print(f"production-readiness: {story.name} declares Rigor Tier {tier} — "
              f"no PR record required")
        return 0
    rel = story.relative_to(root).as_posix()
    aliases = story_quality._unit_declaration_aliases(
        str(root), _read(story), rel)
    for path in sorted((root / "docs" / "development").glob("PR-*.md")):
        if path.name.startswith("_"):
            continue
        text = _read(path)
        if any(story_quality._record_covers_story(text, path, alias, alias)
               for alias in aliases):
            return _check(root, "pr", [path])
    return _say(f"no PR record declares {story.stem} — production readiness has "
                f"no record")


_GATES = {
    "experiment": _gate_experiment,
    "implementation-readiness": _gate_ir,
    "sprint-planning": _gate_sp,
    "story": _gate_story,
    "quality-review": _gate_qr,
    "production-readiness": _gate_pr,
}

_USAGE_VALUE_FLAGS = ("--stage", "--slug", "--project-root")
_USAGE_PLACEHOLDERS = {
    "--stage": "<stage>",
    "--slug": "<slug>",
    "--project-root": "<project-root>",
}


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-527).

    argparse printed a bare `usage: chain-gate.py` block plus required,
    invalid-choice, expected-one-argument or unrecognized-argument errors with
    no script path and no fillable invocation, so a caller in another cwd had
    to rebuild every flag. Keep supplied flags in order, replace missing,
    blank, dangling or invalid values with quoted placeholders, resolve
    supplied --project-root (or emit a placeholder), anchor at this script's
    absolute path and drop the bare usage block.
    """
    value_flags = set(_USAGE_VALUE_FLAGS)
    choices = {"--stage": tuple(STAGES)}
    parts: list[str] = []
    stage_seen = False
    root_seen = False
    root_value: str | None = None
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        flag = ""
        value: str | None = None
        if token in value_flags:
            flag = token
            if (index + 1 < len(raw_argv)
                    and (not raw_argv[index + 1].startswith("-")
                         or raw_argv[index + 1] == "-")):
                value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
        elif token.startswith("--") and "=" in token:
            name, candidate = token.split("=", 1)
            if name in value_flags:
                flag = name
                value = candidate
            index += 1
        else:
            index += 1
        if not flag:
            continue
        if flag == "--stage":
            stage_seen = True
        if flag == "--project-root":
            root_seen = True
            root_value = value
            continue
        if value is None or not value.strip():
            rendered = _USAGE_PLACEHOLDERS[flag]
        elif flag in choices and value not in choices[flag]:
            rendered = _USAGE_PLACEHOLDERS[flag]
        else:
            rendered = value
        parts += [flag, rendered]
    if not stage_seen:
        parts += ["--stage", _USAGE_PLACEHOLDERS["--stage"]]
    if root_seen and root_value is not None and root_value.strip():
        root_text = str(pathlib.Path(root_value).resolve())
    else:
        root_text = _USAGE_PLACEHOLDERS["--project-root"]
    parts += ["--project-root", root_text]
    return " ".join(
        ["python3", shlex.quote(str(pathlib.Path(__file__).resolve()))]
        + [shlex.quote(part) for part in parts])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-527)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        command = _usage_remedy(type(self)._raw_argv)
        print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


def main(argv=None) -> int:
    global _SLUG
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _AnchoredParser._raw_argv = raw_argv
    ap = _AnchoredParser(description="Chain stage gate (dispatches to the owners)")
    ap.add_argument("--stage", required=True, choices=STAGES)
    ap.add_argument("--slug", default="", help="the run's story id, e.g. S-005")
    ap.add_argument("--project-root", default=".")
    args = ap.parse_args(raw_argv)
    _SLUG = args.slug.strip()
    root = pathlib.Path(args.project_root).resolve()
    if not root.is_dir():
        return _cannot(f"project root does not exist: {root}")
    try:
        return _GATES[args.stage](root)
    except ImportError as exc:
        return _cannot(f"cannot reach the stage's owner: {exc}")


if __name__ == "__main__":
    sys.exit(main())
