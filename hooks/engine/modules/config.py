"""Configuration constants for METODOLOJI hooks engine."""

import os
import pathlib
import re
from functools import lru_cache

from .counting import counted_list

# Runtime detection. main.py sets METODOLOJI_RUNTIME from --runtime= AFTER
# imports, so this must stay a function: a module-level constant would freeze
# the pre-flag value. (The old RUNTIME constant was removed — zero readers.)
def runtime() -> str:
    """Live runtime value (main.py may set it after import)."""
    return os.environ.get("METODOLOJI_RUNTIME", "claude")

# Gate script location — resolved inside the methodology root.
# config.py lives at <methodology-root>/hooks/engine/modules/config.py:
#   parent1 = modules/
#   parent2 = engine/
#   parent3 = hooks/
#   parent4 = <methodology-root>
_METHODOLOGY_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent.parent

def _first_existing(cands: list[pathlib.Path]) -> pathlib.Path | None:
    for c in cands:
        if c.exists():
            return c
    return None

GATE_DIR = _first_existing([
    _METHODOLOGY_ROOT / "skills" / "research-experiment" / "scripts",
])

# Shared story status reader (DRY: guard metadata, chain, and gate-record
# checks all read through this — one dialect contract, not parallel regexes).
_FIELD_STATUS_RE = re.compile(
    r"^(?:[-*]\s+)?\*?\*?Status\s*:\s*\*?\*?\s*(.+)", re.IGNORECASE | re.MULTILINE)
_TABLE_STATUS_RE = re.compile(
    r"^\s*\|\s*Status\s*\|\s*([^|\n]*)\|", re.IGNORECASE | re.MULTILINE)
# A `## Quality Record` section carries its OWN status field (the verdict of the
# embedded QR summary: `- **Status:** approved`). It is a nested record's field,
# not the story's lifecycle status, but a whole-document scan reads it as one:
# cloud-mail S-042 declares `Status: done` in its frontmatter AND
# `| Status | done |` in its table, while its Quality Record section says
# `- **Status:** approved`. The story stage read the nested value and refused a
# finished story as "Status 'approved'" while the commit gate read "done".
_NESTED_STATUS_SECTIONS_RE = re.compile(
    r"^##\s+(?:Quality\s+Record.*|Quality\s+Review.*)\s*$",
    re.IGNORECASE | re.MULTILINE)


def _status_outside_nested_sections(content: str) -> str:
    """The text before the first nested record section (whole text if none)."""
    m = _NESTED_STATUS_SECTIONS_RE.search(content)
    return content[:m.start()] if m else content


def story_status(content: str) -> str:
    """Story lifecycle status in either record dialect.

    Field form first (``- **Status:** done`` / ``Status: done`` — the
    native-draft shape, and everything previously detected), bridge
    field-table row (``| Status | done |`` — the methodology-record
    shape) as fallback; ``""`` when absent. Both dialects return the raw
    stripped-lowered value, so validity vocabulary is identical.

    A ``## Quality Record`` section is a NESTED record: its own ``Status``
    field is that record's verdict, not this story's lifecycle. It is skipped
    when the story declares a status of its own (S-042), and only consulted as
    a fallback for a file that declares none elsewhere.

    Pure in the text and asked several times per story by the metadata, chain
    and rigor readers (E-300): read once per text.
    """
    return _story_status_of(content)


@lru_cache(maxsize=256)
def _story_status_of(content: str) -> str:
    """The cached read `story_status` returns (the key is the whole text)."""
    head = _status_outside_nested_sections(content)
    for region in (head, content):
        m = _FIELD_STATUS_RE.search(region)
        if m:
            return m.group(1).strip().lower()
        m = _TABLE_STATUS_RE.search(region)
        if m:
            return m.group(1).strip().lower()
    return ""

#: The statuses at which a story CLAIMS a review, so a record of that review is
#: expected to exist. Everything earlier is a draft: a QR that is not written
#: yet is the lifecycle, not a gap.
#:
#: Four surfaces ask that question — the story stage ("completes only at review
#: or done"), the metadata check's methodology-record requirement, the commit
#: gate's draft scoping, and `sync-story-qr.py`'s "this story owns no record" —
#: and each spelled the pair `("review", "done")` inline. The reconciler did not,
#: so a story created straight from the shipped template (Status: backlog, QR
#: Record Path still a placeholder) turned `sync-story-qr.py --check` red on
#: every project that had a draft — forever, and about a record nothing had
#: claimed. The vocabulary is the lifecycle's, read here once.
REVIEWED_STATUSES = ("review", "done")


def status_expects_review(status: str) -> bool:
    """True when `status` says a review happened, so a QR record is owed."""
    return (status or "").strip().lower() in REVIEWED_STATUSES

# Rigor tier (fast-path policy). A story declares how much ceremony its risk
# justifies; absent means Tier 3 (the full historical chain) so legacy records
# keep every gate they had.
#
#   Tier 1 — trivial / docs / hotfix: QR + regression evidence only.
#   Tier 2 — feature / refactor: story record + AC metadata + unit tests; no IR/SP.
#   Tier 3 — probabilistic / security / core / ML: full E→IR→SP→S→QR→PR chain.
#
# The tier never relaxes the code guard or the QR requirement: it only decides
# which UPSTREAM planning records are required. A tier is a claim about risk,
# and the quality gate records it in the deny message so the claim is visible.
# The value token is captured whole and compared exactly: the old single-digit
# match read `Rigor Tier: 12` as Tier 1 and `2.5`/`2x` as Tier 2, so a typo
# silently bought the fast path the fallback promises it cannot (E-125).
_RIGOR_TIER_RE = re.compile(
    r"^(?:[-*]\s+)?\*{0,2}(?:Rigor\s+Tier|Tier)\*{0,2}\s*:\s*\*{0,2}\s*(\S+)",
    re.IGNORECASE | re.MULTILINE)
_RIGOR_TIER_TABLE_RE = re.compile(
    r"^\s*\|\s*(?:Rigor\s+)?Tier\s*\|\s*([^|]+?)\s*\|",
    re.IGNORECASE | re.MULTILINE)
DEFAULT_RIGOR_TIER = 3
VALID_RIGOR_TIERS = (1, 2, 3)


def story_rigor_tier(content: str) -> int:
    """The story's declared rigor tier (1-3); Tier 3 when absent/invalid.

    Supports both dialects the records use: the bullet field
    (`- **Rigor Tier:** 2`) and the generated record's bridge table row
    (`| Rigor Tier | 2 |`). Invalid values fail toward the STRICTER tier: a typo
    must never silently buy a fast path.

    Pure in the text and asked by every story reader that branches on the tier
    (E-300): read once per text.
    """
    return _rigor_tier_of(content)


@lru_cache(maxsize=256)
def _rigor_tier_of(content: str) -> int:
    """The cached read `story_rigor_tier` returns (the key is the whole text)."""
    m = _RIGOR_TIER_RE.search(content or "") or _RIGOR_TIER_TABLE_RE.search(content or "")
    if not m:
        return DEFAULT_RIGOR_TIER
    # The WHOLE value token must be 1, 2 or 3. The old single-digit match read
    # `Rigor Tier: 12` as Tier 1 and `2.5`/`2x` as Tier 2, so a typo bought the
    # fast path the fallback exists to deny (E-125).
    value = m.group(1).strip().strip("*").strip()
    return int(value) if value in ("1", "2", "3") else DEFAULT_RIGOR_TIER


def story_rigor_label(content: str) -> str:
    """A short human label for the story's tier (used in deny messages)."""
    tier = story_rigor_tier(content)
    return {
        1: "Tier 1 (trivial/doc/hotfix — QR + regression)",
        2: "Tier 2 (feature/refactor — S + AC + unit tests)",
        3: "Tier 3 (probabilistic/security/core/ML — full chain)",
    }[tier]


# Log file location
def log_file() -> str:
    # OpenHands plugin olarak her zaman .metodoloji/logs/ kullan
    return ".metodoloji/logs/hook-audit.log"


# --- Validation Bounds (MEDIUM #11 / ISSUE #70) --------------------------------
# Prevent quadratic validation loops by bounding collection sizes
MAX_STORY_COUNT = 1000            # Max stories to validate in single check
MAX_DUPLICATE_CHECK_RECORDS = 5000 # Max record files to scan for duplicate IDs

# --- Timeout Values (MEDIUM #14 / ISSUE #73) --------------------------------
# Prevent indefinite hangs on corrupted files or locked resources
# Max time for ONE gate.verify() call to complete. Must stay BELOW the
# PreToolUse hook timeout in hooks.json (10s) so a hung verify fails open
# inside the hook budget instead of being killed by the hook runner. Real
# verifies take ~2ms/record; this is only a corrupted-record safety net.
GATE_VERIFY_TIMEOUT_SECONDS = 8

# --- Scope-coverage git envelope (F1/T-09) ---------------------------------
# _check_scope_coverage runs inside quality() on the commit path, i.e. inside
# the SAME 10s PreToolUse budget. A per-call git timeout above the hook
# budget (it was 30s) means the hook runner kills the process first and the
# commit proceeds with NO gate decision (silent allow — the worst FN class).
# Envelope: the whole mirror (both git calls) must finish inside this many
# seconds; each call gets the REMAINING budget, so two hanging gits can
# never jointly exceed it. Warn-only mirror failing open is by design.
SCOPE_GIT_TIMEOUT_SECONDS = 8

# --- Gate strictness ---------------------------------------------------------
# config.toml [hooks]: quality_gate / deploy_guard / code_guard /
# stop_guard (soft|hard). quality/deploy default soft (warn-only); code
# defaults hard (code writes stay mechanical unless a project explicitly
# relaxes them, e.g. brownfield adoption). stop_guard is a backward-compat
# key only: stop() is report-only and never blocks in either mode, and no
# reader consults its value (see modules/stop.py). Read live per-call so
# config edits apply without a reload. Each key is read independently.
#
# NOTE: the shipped config.toml sets code_guard = "hard" (steady state).
# Brownfield adoption may temporarily relax it to "soft" (warn-only) until
# the first VERIFIED scope lands, then returns to hard — see KILAVUZ #7.
#
# NOTE (deliberate): this reads the plugin's own config, NOT the
# metodoloji resolve_config.py merge (plugin + {project-root} layers, plus the legacy
# per-module config.yaml bridge — see hooks/scripts/resolve_config.py). Hook
# enforcement is plugin policy, not project configuration: the layers above let
# a PROJECT override its own behavior, but a target project must never be able
# to silently relax the guard that watches it. There is currently no
# per-project or config.user.toml override for [hooks]: any softening in
# config.toml applies plugin-globally to every project and must be re-hardened
# after brownfield adoption (see config.toml header).
_HOOKS_CFG = _METHODOLOGY_ROOT / "config.toml"

# --- [hooks] section cache (Faz 1) -------------------------------------------
# hook_gate_mode()/blackboard_enabled() are called several times per hook
# invocation; re-reading + re-parsing config.toml on every call wastes
# disk I/O on the hot path. The parsed [hooks] dict is cached per process and
# invalidated by (mtime_ns, size) — a hook process is short-lived, so a stale
# read can only lag a config edit by one process lifetime. Tests that swap
# _HOOKS_CFG keep working: a changed path invalidates the cache too.
_HOOKS_CACHE: dict | None = None
_HOOKS_CACHE_KEY: tuple | None = None


# One parser for every table of config.toml: a second reader would be
# a second opinion about what the file says. Cached per (section, path,
# mtime_ns, size); switching the path (tests, a temp config) is itself a cache
# miss, so no caller has to remember to clear anything.
_SECTION_CACHE: dict[str, tuple[tuple, dict]] = {}


def _read_config_section(section: str) -> dict:
    """Parse one `[<section>]` table of config.toml (cached)."""
    global _HOOKS_CACHE, _HOOKS_CACHE_KEY
    try:
        st = _HOOKS_CFG.stat()
        key = (str(_HOOKS_CFG), st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    cached = _SECTION_CACHE.get(section)
    parsed: dict[str, str]
    if cached is not None and cached[0] == key:
        parsed = cached[1]
    else:
        parsed = {}
        try:
            text = _HOOKS_CFG.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            # Missing OR not valid UTF-8: there is no override to apply, so the
            # defaults win. That keeps the decision path ALIVE and fail-closed
            # (code_guard stays "hard") — a crash here would leave the hook with
            # NO decision, which a runner may read as an allow (E-006/E-007).
            text = ""
        header = f"[{section}]"
        inside = False
        for line in text.splitlines():
            stripped = line.strip()
            # A comment line is prose, not a setting: without this, a comment
            # that happens to contain '=' inside the table parsed as a key
            # (the freshness table's own explanatory block did exactly that).
            if stripped.startswith("#"):
                continue
            if stripped.startswith(header):
                inside = True
                continue
            if inside and stripped.startswith("[") and not stripped.startswith(header):
                break
            if inside and "=" in stripped:
                k, _, v = stripped.partition("=")
                # Strip a trailing # comment and surrounding quotes.
                parsed[k.strip()] = v.split("#", 1)[0].strip().strip('"').strip("'")
        if len(_SECTION_CACHE) >= 8:
            _SECTION_CACHE.clear()
        _SECTION_CACHE[section] = (key, parsed)
    if section == "hooks":
        # Kept in sync for the callers that reset the legacy pair to force a
        # re-read (tests, bench_consistency): the globals still describe the
        # [hooks] parse they always described.
        _HOOKS_CACHE, _HOOKS_CACHE_KEY = parsed, key
    return dict(parsed)


def _read_hooks_section() -> dict:
    """Parse the [hooks] section once per (path, mtime_ns, size)."""
    return _read_config_section("hooks")


# --- [freshness] table (E-053, plan §5.5) ------------------------------------
# The three knobs the freshness plane exposes. Defaults are the shipping
# behavior: scope-sensitive classification on, UNKNOWN warned about, and a
# bounded changed-file set.
_FRESHNESS_DEFAULTS = {"scope_digest": "true", "unknown_policy": "warn",
                       "max_digest_files": "2000"}
_VALID_FRESHNESS_KEYS = frozenset(_FRESHNESS_DEFAULTS)


def freshness_setting(key: str) -> str:
    """One `[freshness]` value, or its published default when absent."""
    value = _read_config_section("freshness").get(key, "").strip()
    return value if value else _FRESHNESS_DEFAULTS.get(key, "")

_REPRODUCE_MODES = ("off", "warn", "deny")

def reproduce_mode() -> str:
    """`[hooks] reproduce`: off | warn | deny. Unknown values fall back to off.

    Default is off: the chain gate runs on every story close, and re-running a
    multi-minute bench each time is a tax the default cannot impose on every
    project. A project that wants the check opts in by naming the mode.
    """
    val = _read_hooks_section().get("reproduce", "off").strip().lower()
    return val if val in _REPRODUCE_MODES else "off"


def _hook_gate_value(gate_key: str, *args) -> str:
    """Return the value of a [hooks] gate key: 'hard'/'soft' when set, else default.

    Default comes from _GATE_DEFAULTS (soft for quality_gate/deploy_guard,
    hard for code_guard; stop_guard has no reader). A positional default may
    be passed for backward compatibility with single-arg mocks in tests; the
    table wins when no override is given. Only the named key is read, so
    gates stay independent.
    """
    default = args[0] if args else _GATE_DEFAULTS.get(gate_key, "soft")
    val = _read_hooks_section().get(gate_key)
    if val in ("hard", "soft"):
        return val
    return default

# Per-key defaults, used only when the key is absent from config.toml:
# the commit/deploy gates are warn-only unless opted into hard, and the code
# gate defaults to hard. stop_guard is retained for backward compatibility and
# has no reader — stop is report-only whatever its value.
_GATE_DEFAULTS = {
    "quality_gate": "soft",
    "deploy_guard": "soft",
    "code_guard": "hard",
    "stop_guard": "hard",
}

# NEW: Valid [hooks] config keys (MEDIUM #9 / ISSUE #68)
_VALID_HOOKS_KEYS = frozenset({
    "quality_gate",
    "deploy_guard",
    "code_guard",
    "stop_guard",
    "blackboard",
    # Storage backend for the blackboard: "sqlite" (one WAL database,
    # transactional writes, the shipped default) or "json" (legacy snapshot +
    # event log + advisory lock file).
    "blackboard_backend",
    # Freshness plane (E-053): how a claim whose code state moved is treated.
    #   "off"  → no witness is written and no verdict is derived (pre-E-053
    #            behavior; the board keeps working, it just cannot say stale)
    #   "warn" → derived and REPORTED everywhere, writes still allowed
    #   "deny" → an APPROVED record whose scope moved no longer unlocks code
    # Read live per-call by modules/freshness.py:mode().
    "freshness",
    # Reproduce plane (retro.3): re-run an E record's Measurement Command before
    # a story closes. S-028 shipped an APPROVED contract whose value did not
    # come back on a rerun, and no gate ran the command, so nothing noticed
    # (E-098). Read live per-call by chain-gate.py.
    #   "off"  → no re-run (default: a bench can take minutes, and this gate
    #            runs on every story close)
    #   "warn" → re-run and REPORT a mismatch; the stage still completes
    #   "deny" → a record that does not reproduce blocks the story stage
    "reproduce",
})


def _validate_config_section(section: str, valid_keys: frozenset) -> tuple[bool, str]:
    """Validate one config table against its recognized keys (MEDIUM #9).

    Checks that all keys inside `[<section>]` are recognized, so a typo
    (`code_gard = "hard"`) is reported instead of silently doing nothing.
    Returns (is_valid, error_message).

    Every rejected key is accounted for (E-197): the message used to join the
    first three and stop, so a config with five typos named three of them — a
    live run on 2026-11-22 printed `line 2: 'code_gard' ...; line 3:
    'blackbord' ...; line 4: 'stop_gard' ...` and never mentioned `qualty_gate`
    or `freshnes`. The bound stays at three (the valid-key list follows once),
    but the remainder is counted, so the reader knows the list is partial.
    """
    try:
        text = _HOOKS_CFG.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # Missing OR not valid UTF-8: there is no block to police and the
        # defaults still govern (fail-closed) — nothing to report.
        return True, ""  # Config file doesn't exist yet

    header = f"[{section}]"
    inside = False
    invalid_keys = []
    line_no = 0

    for line in text.splitlines():
        line_no += 1
        stripped = line.strip()

        # Skip empty lines and comments
        if not stripped or stripped.startswith("#"):
            continue

        # Check for the section start
        if stripped.startswith(header):
            inside = True
            continue

        # Check for other sections
        if stripped.startswith("[") and not stripped.startswith(header):
            inside = False
            continue

        # Validate keys in this section
        if inside and "=" in stripped:
            key, _, _ = stripped.partition("=")
            key = key.strip()

            if key not in valid_keys:
                invalid_keys.append((line_no, key))

    if invalid_keys:
        named = counted_list([f"line {line}: '{key}'" for line, key in invalid_keys],
                             3, noun="key", sep="; ")
        return False, (f"Invalid {header} keys in {_HOOKS_CFG}: {named} "
                       f"(valid: {', '.join(sorted(valid_keys))})")

    return True, ""


def _validate_hooks_config() -> tuple[bool, str]:
    """Validate [hooks] section in config.toml (MEDIUM #9 / ISSUE #68)."""
    return _validate_config_section("hooks", _VALID_HOOKS_KEYS)


def _validate_freshness_config() -> tuple[bool, str]:
    """Validate [freshness] section in config.toml (E-053)."""
    ok, error = _validate_config_section("freshness", _VALID_FRESHNESS_KEYS)
    if not ok:
        return ok, error
    policy = freshness_setting("unknown_policy")
    if policy not in ("warn", "silent", "deny"):
        return False, (f"Invalid [freshness] unknown_policy '{policy}' in "
                       f"{_HOOKS_CFG}: valid values are warn, silent, deny")
    raw = freshness_setting("max_digest_files")
    try:
        if int(raw) < 1:
            raise ValueError(raw)
    except ValueError:
        return False, (f"Invalid [freshness] max_digest_files '{raw}' in "
                       f"{_HOOKS_CFG}: expected a positive integer")
    digest = freshness_setting("scope_digest").lower()
    if digest not in ("true", "false", "on", "off", "yes", "no"):
        return False, (f"Invalid [freshness] scope_digest '{digest}' in "
                       f"{_HOOKS_CFG}: expected true|false")
    return True, ""


def blackboard_enabled() -> bool:
    """[hooks] blackboard = on|off (default on). Read live per-call.

    off → every engine blackboard integration becomes a no-op; the CLI keeps
    working (fail-open) because skills own their writes.
    """
    return _read_hooks_section().get("blackboard", "on") != "off"


def blackboard_backend() -> str:
    """Storage backend for the blackboard: 'sqlite' (default) or 'json'.

    SQLite mode stores the board snapshot and the event log in ONE WAL database
    and wraps every read-modify-write in a transaction, removing the JSON
    snapshot + advisory lock-file + separate event-log failure modes the
    critique names. An existing JSON board is imported once on first read; set
    `[hooks] blackboard_backend = "json"` (or
    `METODOLOJI_BLACKBOARD_BACKEND=json`) to keep the legacy files.
    """
    env = os.environ.get("METODOLOJI_BLACKBOARD_BACKEND", "").strip().lower()
    if env in ("json", "sqlite"):
        return env
    val = _read_hooks_section().get("blackboard_backend", "").strip().lower()
    return val if val in ("json", "sqlite") else "sqlite"

_WORKFLOW_MODES = ("off", "soft", "hard")
_WORKFLOW_DEFAULTS = {
    "auto_adopt": "soft",
    "auto_advance": "soft",
}
_VALID_WORKFLOW_KEYS = frozenset(_WORKFLOW_DEFAULTS)


def workflow_gate_mode(key: str) -> str:
    """`[workflow] auto_adopt` / `auto_advance`: off | soft | hard (default soft).

    Read live per-call from config.toml; unknown or absent values fall back to
    the key's default ('soft').
    """
    default = _WORKFLOW_DEFAULTS.get(key, "soft")
    val = _read_config_section("workflow").get(key, "").strip().lower()
    return val if val in _WORKFLOW_MODES else default


def _validate_workflow_config() -> tuple[bool, str]:
    """Validate [workflow] section in config.toml."""
    ok, error = _validate_config_section("workflow", _VALID_WORKFLOW_KEYS)
    if not ok:
        return ok, error
    for key in sorted(_VALID_WORKFLOW_KEYS):
        raw = _read_config_section("workflow").get(key, "").strip().lower()
        if raw and raw not in _WORKFLOW_MODES:
            return False, (f"Invalid [workflow] {key} '{raw}' in "
                           f"{_HOOKS_CFG}: valid values are "
                           f"{', '.join(_WORKFLOW_MODES)}")
    return True, ""


def hook_gate_mode(gate_key: str) -> str:
    """Public per-call accessor for one [hooks] (or [workflow]) gate mode.

    Each gate key is read INDEPENDENTLY and live from config.toml —
    an import-time constant would go stale, and one gate's mode must never
    leak into the other's semantics. `workflow.<key>` delegates to
    `workflow_gate_mode(<key>)` (`off` | `soft` | `hard`, default `soft`).
    """
    if gate_key.startswith("workflow."):
        return workflow_gate_mode(gate_key.split(".", 1)[1])
    return _hook_gate_value(gate_key)

# Code classification
NON_CODE_EXTS = {
    ".md", ".markdown", ".txt", ".rst", ".json", ".jsonc", ".toml", ".yaml", ".yml",
    ".csv", ".tsv", ".log", ".lock",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp", ".avif",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".pdf", ".zip", ".gz", ".tar", ".bz2", ".xz", ".7z", ".rar",
    ".sqlite", ".db", ".sqlite3", ".parquet", ".arrow", ".npy", ".npz", ".h5",
    ".hdf5", ".pkl", ".pickle", ".feather",
    # Toolchain config: real code lives elsewhere; gating these files only
    # produces brownfield false-blocks (e.g. prisma.config.ts).
    ".config.js", ".config.ts", ".config.mjs", ".config.cjs",
}

# Basename-level toolchain config (matched against the full relative path):
# bundler/linter/formatter/ORM configs are not application code.
NON_CODE_CONFIG_RES = (
    re.compile(r"(?i)(?:^|/)(?:prisma|vite|vitest|webpack|rollup|esbuild|babel|eslint|prettier|"
               r"postcss|tailwind|jest|playwright|cypress|next|nuxt|astro)\.config\.[a-z0-9]+$"),
    re.compile(r"(?i)(?:^|/)(?:tsconfig(?:\..*)?|jsconfig(?:\..*)?|package-lock\.json|"
               r"yarn\.lock|pnpm-lock\.yaml|bun\.lockb?)$"),
)

NON_CODE_BASENAMES = {
    ".gitignore", ".gitattributes", ".gitkeep", ".ignore",
    ".dockerignore", ".editorconfig", ".npmrc", "license", "copying",
    "readme", "authors", "notice",
    # Environment templates are operator documentation, not application code:
    # the shipped `.env.example` carries the variables an operator must set.
    # Gating it produced a real false block (cloud-mail S-017): the health
    # token could not be documented because the write gate read the template
    # as product code outside every approved scope.
    ".env.example", ".env.sample", ".env.template", ".env.dist",
    ".env.defaults",
}

CODE_BASENAMES = {
    "makefile", "dockerfile", "cmakelists.txt", "rakefile", "justfile",
    "taskfile.yml", "taskfile.yaml"
}

CODE_DIRS = {"lib", "src", "tools", "bin", "core", "app"}

EXEC_CONFIG_NAME = re.compile(
    r"(?i)(?:^|/)(?:\.github/workflows/|\.gitlab-ci\.yml$|azure-pipelines\.yml$|"
    r"(?:docker-compose|compose)[^/]*\.ya?ml$|package\.json$)"
)

# Free zones — project-relative prefixes that never need experiment approval.
# NOTE: hooks/, scripts/ and skills/ are deliberately NOT here.
# Those are plugin source trees and stay protected by the experiment gate in any
# ordinary project; see PLUGIN_FREE_PREFIXES for the self-modification exemption.
FREE_PREFIXES = (
    "_metodoloji/", "scratch/", "graft/", ".git/", "tmp/", "temp/",
    "openhands/", ".metodoloji/",
)

# Plugin source trees that are free ONLY when the plugin root resolves to the
# methodology root (i.e. this repository running as its own project). Resolved
# per-call in utils.is_free(); under test it is monkeypatched via config._METHODOLOGY_ROOT.
# E-149: metodoloji/ is gone, so there is no gated plugin tree left to special-case.
# Every plugin source tree — code, kernel and the gate's own tests — is free
# in self-modification and gated in an ordinary project.
#
# opencode-plugin/ is the third runtime's source tree (the same kind of surface
# as hooks//scripts//skills/ — it just arrived later) and .githooks//.github/
# plus assets/ are this repository's own automation and launch surface. E-053's
# dogfood run of check-plugin §3b measured them as "edited files outside every
# approved scope": the check had never run inside this repo (F-05), so the
# omission was invisible. With the check live, the free zone has to name them.
PLUGIN_FREE_PREFIXES = ("hooks/", "scripts/", "skills/",
                        "opencode-plugin/", ".githooks/", ".github/", "assets/",
                        "docs/assets/")

# Root-level plugin SOURCE FILES with no tree of their own — the same class as
# the prefixes above, kept separate because a prefix tuple cannot name a file
# (test_free_prefixes_are_slashed pins that every prefix ends with `/`). The
# Hermes port (the fourth runtime) is exactly this shape: `register(ctx)` lives
# at the repo root because `plugin.yaml` loads the repository as the package, so
# its three modules have no directory to free. E-053 added the other late
# arrivals (`opencode-plugin/`, `.githooks/`, `.github/`, `assets/`) for the same
# reason; §3b caught these three as "edited files outside every approved scope".
# Conditional on the same self-modification rule as the prefixes: in an
# ordinary project a root `hermes_adapter.py` is ordinary code and stays gated.
PLUGIN_FREE_FILES = frozenset({"__init__.py", "hermes_adapter.py", "hermes_tools.py"})

INFRA_FILES = {"scripts/check-methodology.sh"}
# The gate script is DELIBERATELY not listed under its project-relative
# `skills/…` spelling (E-038): that path exists only inside the plugin
# checkout — in an ordinary project it is the dead-remedy shape itself
# (a path the agent can paste but that resolves nowhere), and in this repo
# the skills/ self-modification prefix already frees it. The gate script is
# edited at its PLUGIN root, never at a project-relative one. Removing the
# spelling also closes the E-035 Known Gap that left this policy open.

FREE_DOC_MD = re.compile(r"^docs/.*\.md$")
FREE_DOC_RAW = re.compile(r"^docs/.*/raw(/|$)")
# Case rule (E-035): these patterns carry NO `(?i)`. Free-zone membership
# follows the filesystem's own case semantics — is_free() matches them
# against a case-folded path only where the filesystem itself folds
# (os.name == "nt"). A blanket (?i) freed `DOCS/e/raw/` on a case-SENSITIVE
# host (a different directory — fail-open) while the prefix tuples gated
# `SCRATCH/` on a case-INSENSITIVE one (the same directory — fail-closed).

# Archive limits
ARCHIVE_MAX_FILE = 512 * 1024 * 1024
ARCHIVE_MAX_COMPRESSED = 64 * 1024 * 1024
ARCHIVE_MAX_MEMBERS = 200_000
ARCHIVE_MAX_UNCOMPRESSED = 2 * 1024 * 1024 * 1024
# Per-member cap: without it a single 2GB member passes the total check.
ARCHIVE_MAX_MEMBER = 256 * 1024 * 1024

TAR_ARG_OPTS = frozenset({
    "-C", "--directory", "-f", "--file", "--exclude", "--owner", "--group",
    "--transform", "--to-command", "--strip-components", "--index-file",
    "--record-size", "--blocking-factor", "--use-compress-program",
    "--newer", "--newer-mtime", "--listed-incremental", "--files-from",
    "--checkpoint", "--checkpoint-action", "--warning", "--level",
})

# Secret protection
_BMD_DIR = re.compile(r"(?i)(?:^|[\\/~\s\"'=])\.metodoloji(?=[\\/\s\"'*?\[\]]|$)")
_AGENT_ZONES = ("scratch/", "tmp/", "temp/")
# Secret access needs an access context (assignment, env read, file open),
# not a bare substring — "secret_env" alone appears in ordinary prose.
_KEY_ACCESS_IN_CONTENT = re.compile(
    r"(?i)(?:"
    r"gate-key|jev-key|"               # key filenames — specific enough bare
    r"metodoloji_gate_key|gate_token|"        # exact key/token identifiers
    r"\.metodoloji[\\/]+[^\s\"']*(?:key|secret|token)|"  # key path under state dir
    r"(?:load_secret|secret_file|secret_env)\s*[(=:\[]"  # call/assign/open context
    r")"
)


# NEW: Validate config on module load (MEDIUM #9 / ISSUE #68)
# Checks the [hooks] and [freshness] tables for invalid keys/values at import
# time. Both are gated policy (the second one decides how a claim whose code
# state moved is treated), so a typo must be visible rather than silent.
_config_valid, _config_error = _validate_hooks_config()
if _config_valid:
    _config_valid, _config_error = _validate_freshness_config()
if _config_valid:
    _config_valid, _config_error = _validate_workflow_config()
if not _config_valid:
    import sys
    sys.stderr.write(f"metodoloji: config error: {_config_error}\n")
    # Note: We don't raise here (fail-open) but log the error so deployment tools can catch it
