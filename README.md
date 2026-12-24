<p align="center">
  <img src="docs/assets/readme/hero-banner.jpg" alt="metodoloji v0.3.85 — Mechanical approval gates for coding agents" width="100%" />
</p>

# metodoloji

![version](https://img.shields.io/badge/version-0.5.77-00E5FF?style=flat-square&labelColor=080C14) ![license](https://img.shields.io/badge/license-MIT-10B981?style=flat-square&labelColor=080C14) ![python](https://img.shields.io/badge/python-3.11%2B-38BDF8?style=flat-square&labelColor=080C14) ![tests](https://img.shields.io/badge/tests-2%2C881-10B981?style=flat-square&labelColor=080C14) ![runtimes](https://img.shields.io/badge/runtimes-Claude%20Code%20%7C%20OpenHands%20%7C%20OpenCode%20%7C%20Hermes-64748B?style=flat-square&labelColor=080C14)

**Mechanical approval gates for coding agents — enforced at the runtime hook boundary.**

`metodoloji` replaces prompt-only reminders with deterministic runtime hooks across **Claude Code `[CC]`**, **OpenHands**, **OpenCode (v2)**, and **Hermes Agent**. It ships **49 skills**, **42 customization TOMLs**, a **6-stage record chain** (`E → IR → SP → S → QR → PR`), a **SQLite WAL blackboard**, and a declared workflow engine.

---

## How `metodoloji` works

<p align="center">
  <img src="docs/assets/readme/how-it-works.jpg" alt="How metodoloji Gates Every Step" width="100%" />
</p>

- **Edit code (`guard`):** Writing product code (`src/`, `lib/`) is blocked (`DENY`) until an experiment record (`E-*`, created via `{metodoloji-root}/scripts/create-record.py`) passes a `--broken`-controlled bench and gets signed (`APPROVED` + `GATE-OK-...`). Closed-set deterministic claims use `contract` records; non-measured wiring uses `STRUCT` declarations.
- **Commit (`quality`):** `git commit` checks Story (`S`) and Quality Review (`QR`) coherence (plus `IR`/`SP` for Tier 3).
- **Deploy (`deploy`):** Deploy commands check Production Readiness (`PR`) and rollback readiness.
- **Session end (`Stop`):** Report-only summary of open work and writes—never blocks your exit.

---

## The 6-stage record chain & rigor tiers

<p align="center">
  <img src="docs/assets/readme/record-chain.jpg" alt="The 6-Stage Record Chain and Rigor Tiers" width="100%" />
</p>

| Rigor Tier | Intended Work | Required Chain |
|---|---|---|
| **Tier 1** | Trivial fix, docs, hotfix | `E (policy bypass) → S → QR` + regression evidence |
| **Tier 2** | Feature or refactor | `E → S → QR` + Story AC metadata + unit tests |
| **Tier 3** | Probabilistic, security, core, ML | Full `E → IR → SP → S → QR → PR` *(default fallback if absent)* |

---

## Architecture & cross-session memory

<p align="center">
  <img src="docs/assets/readme/architecture.jpg" alt="One Engine, Four Runtimes and Persistent Memory" width="100%" />
</p>

- **One shared engine, four runtimes:** `[CC]` & OpenHands read `hooks/hooks.json`; OpenCode uses `opencode-plugin/` ([`docs/OPENCODE.md`](docs/OPENCODE.md)); Hermes Agent uses `plugin.yaml` + `hermes_adapter.py` ([`docs/HERMES.md`](docs/HERMES.md)).
- **Clean project isolation:** Methodology records live in your project's `docs/` folder, `freshness.py` checks `t2` SHA-256 content digests so stale approvals cannot be replayed, and your machine-local HMAC gate key stays in `~/.metodoloji/` outside any repo.
- **Persistent memory:** `.metodoloji/blackboard.sqlite` (SQLite WAL; or `"json"` backend if configured) carries active focus, graph links, and handoffs across closed terminals. Open any interactive HTML guide in a browser: [`chain`](docs/assets/readme/chain-guide.html) · [`blackboard`](docs/assets/readme/blackboard-guide.html) · [`handoff`](docs/assets/readme/handoff-guide.html) · [`hook-engine`](docs/assets/readme/hook-engine-guide.html) · [`freshness`](docs/assets/readme/freshness-guide.html) · [`workflow`](docs/assets/readme/workflow-guide.html) · [`canvas`](docs/assets/readme/canvas-guide.html) · [`integrity`](docs/assets/readme/integrity-guide.html) · [`radar`](docs/assets/readme/radar-guide.html) · [`skills`](docs/assets/readme/skills-guide.html).

---

## Autonomous resume — never track where you left off

`metodoloji` can operate autonomously across sessions because it records everything as you go—record chain state in `docs/`, plus active focus, graph links, and waiting handoffs in `.metodoloji/blackboard.sqlite`. You never have to remember what finished, what was blocked, or what comes next.

When you return to a project, run `/metodoloji:help` or just ask in plain language (for example, *"continue with the next right step"*). The `help` skill reads the saved state via `hooks/scripts/orient.py` (records, sprint status, open plans, stale verdicts, and waiting handoffs), computes the `NEXT` step, and continues straight from where the project left off.

---

## Quick start

**Requirements:** Python `3.11+`, Git `2.x`, POSIX `sh` (Git Bash on Windows), and one supported runtime.

<details open>
<summary><strong>1. Claude Code <code>[CC]</code></strong></summary>

```bash
/plugin marketplace add https://github.com/metodoloji/metodoloji
/plugin install metodoloji@metodoloji
```

</details>

<details>
<summary><strong>2. OpenHands</strong></summary>

```python
from openhands.sdk.plugin import install_plugin
install_plugin("github:metodoloji/metodoloji")
```

</details>

<details>
<summary><strong>3. OpenCode (v2)</strong></summary>

```jsonc
// opencode.jsonc — point METODOLOJI_PLUGIN_ROOT to your checkout
{ "plugins": ["./opencode-plugin"] }
```

</details>

<details>
<summary><strong>4. Hermes Agent</strong></summary>

```bash
hermes plugins install metodoloji/metodoloji
hermes plugins enable metodoloji
```

</details>

### Set up your project once, then prompt normally

```text
/metodoloji:init          # Install docs/ record skeleton (never overwrites existing files)
/metodoloji:gate-setup    # Create machine-local HMAC key outside the repo
/metodoloji:audit         # Check plugin health, bridge wiring, and gate modes
```

| Command | Purpose |
|---|---|
| `/metodoloji:init` | Install or repair `docs/` record templates |
| `/metodoloji:gate-setup` | Generate machine-local HMAC key (`0600`, never committed or shared) |
| `/metodoloji:verify` | Verify one record: `VERIFIED`, `FORGED`, `REJECTED`, or `ADVISORY-BLOCK` |
| `/metodoloji:audit` | Check plugin integrity, bridges, chain gaps, and gate modes |
| `/metodoloji:add <source>` | Analyze a repo URL, docs site, or PDF/Markdown into `docs/research/external/` |
| `/metodoloji:help` *(skill)* | Read saved state via `orient.py`, show the `NEXT` step, and resume where you left off |

> **Two rules:** Never inspect or `cat` the gate key (the guard blocks key references—fix key issues with `/metodoloji:gate-setup`), and expect `FORGED` on a teammate's record because each machine signs with its own local key.

---

## Verify your install

Every check runs offline with no credentials:

```bash
python -m pytest -q                       # 2,800+ tests: hook engine, bridges, skills
sh scripts/check-plugin.sh                # plugin structure audit
sh scripts/check-custom.sh                # bridge TOML static audit
sh scripts/check-methodology.sh           # record format audit
sh scripts/check-techdebt.sh              # tech-debt inventory audit
python scripts/check-handoff.py           # handoff wiring lint
python3 {metodoloji-root}/scripts/check-triggers.py          # trigger collision audit
python3 {metodoloji-root}/scripts/external-context.py check --project-root . --strict
```

The seven checks above (pytest plus the six audits) are the local gate every change must clear before landing. Negative gate checks run via `{metodoloji-root}/scripts/check-plugin.sh --negtest` and `{metodoloji-root}/scripts/check-custom.sh --negtest`.

> **Jev review (off by default):** Opt-in per project (`[jev] enabled = false`), advisory-only, and never on a hook path (`hooks/scripts/jev_runtime.py`). Once a project lists a surface, its owning skill's call site is required — an advisory answer, never a gate. See [`docs/JEV.md`](docs/JEV.md).

---

## Layout, docs & contributing

```text
metodoloji/
├── hooks/engine/        # shared Python hook engine & 26 gate/policy modules
├── hooks/hooks.json     # generated dispatch manifest ({metodoloji-root}/scripts/sync-hooks-json.py --write)
├── hooks/workflow/      # deterministic workflow state machine & builtin specs
├── skills/              # 49 skills + 42 customization TOMLs
├── templates/           # record templates (_template_E..PR, STRUCT, README, external-context)
├── commands/            # /metodoloji:init, gate-setup, verify, audit, add
├── opencode-plugin/     # OpenCode v2 TypeScript bridge
├── plugin.yaml          # Hermes Agent manifest (+ __init__.py, hermes_adapter.py, hermes_tools.py)
├── scripts/             # static audits, record CLI, bench harness, release tools
└── docs/                # runtime guides, design notes, README visual assets
```

- **Interactive HTML guides:** [`chain`](docs/assets/readme/chain-guide.html) · [`blackboard`](docs/assets/readme/blackboard-guide.html) · [`handoff`](docs/assets/readme/handoff-guide.html) · [`hook-engine`](docs/assets/readme/hook-engine-guide.html) · [`freshness`](docs/assets/readme/freshness-guide.html) · [`workflow`](docs/assets/readme/workflow-guide.html) · [`canvas`](docs/assets/readme/canvas-guide.html) · [`integrity`](docs/assets/readme/integrity-guide.html) · [`radar`](docs/assets/readme/radar-guide.html) · [`skills`](docs/assets/readme/skills-guide.html)
- **Guides:** [`docs/HERMES.md`](docs/HERMES.md) · [`docs/OPENCODE.md`](docs/OPENCODE.md) · [`docs/JEV.md`](docs/JEV.md) · [`docs/design/experiment-integrity.md`](docs/design/experiment-integrity.md) · [`docs/design/structural-scope.md`](docs/design/structural-scope.md) · [`docs/development/README.md`](docs/development/README.md) · [`SECURITY.md`](SECURITY.md)
- **Contributing:** Open an experiment (with a `--broken` control bench) or `STRUCT` declaration, implement inside verified scope, and clear all seven local checks. Source content and shipped docs are strictly English.
- **License:** MIT — see [LICENSE](LICENSE).
