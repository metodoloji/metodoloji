<div align="center">
  <h1>metodoloji</h1>
  <p><strong>Mechanical approval gates for coding agents, enforced at the runtime hook boundary.</strong></p>
  <p><code>v0.6.80</code> | MIT License | Python 3.11+ | Claude Code, OpenHands, OpenCode (v2), Hermes Agent</p>
  <p><a href="https://metodoloji.github.io/metodoloji/">Landing page</a> | <a href="https://metodoloji.github.io/metodoloji/#gates">Gate simulator</a> | <a href="https://metodoloji.github.io/metodoloji/#chain">Record chain</a> | <a href="https://metodoloji.github.io/metodoloji/#session">Session replay</a> | <a href="https://metodoloji.github.io/metodoloji/#evidence">Evidence</a> | <a href="https://metodoloji.github.io/metodoloji/#skills">Skills</a> | <a href="https://github.com/metodoloji/metodoloji">GitHub</a></p>
</div>

<h2>What it is</h2>

<p><code>metodoloji</code> replaces prompt-only reminders with deterministic runtime hooks across Claude Code, OpenHands, OpenCode (v2) and Hermes Agent. The hook answers ALLOW or DENY before the tool call runs, so a skipped suggestion is still a blocked action. The same plugin ships <strong>49 skills</strong>, <strong>42 customization TOMLs</strong>, a 6-stage record chain (<code>E → IR → SP → S → QR → PR</code>), a SQLite WAL blackboard and a declared workflow engine. It runs offline and needs no credentials.</p>

<table>
  <tr><th>Fact</th><th>Value</th></tr>
  <tr><td>License</td><td>MIT, see <a href="LICENSE">LICENSE</a></td></tr>
  <tr><td>Python</td><td>3.11 or newer, standard library only</td></tr>
  <tr><td>Runtimes</td><td>Claude Code <code>[CC]</code>, OpenHands, OpenCode (v2), Hermes Agent</td></tr>
  <tr><td>Record corpus</td><td>632 experiments (610 approved, 17 rejected, 5 draft) and 499 measurement benches, as generated for the landing page at the time of writing</td></tr>
  <tr><td>Live site</td><td><a href="https://metodoloji.github.io/metodoloji/">https://metodoloji.github.io/metodoloji/</a></td></tr>
  <tr><td>Guides on the site</td><td><a href="https://metodoloji.github.io/metodoloji/guides/chain-guide.html">chain</a>, <a href="https://metodoloji.github.io/metodoloji/guides/blackboard-guide.html">blackboard</a>, <a href="https://metodoloji.github.io/metodoloji/guides/handoff-guide.html">handoff</a>, <a href="https://metodoloji.github.io/metodoloji/guides/workflow-guide.html">workflow</a>, <a href="https://metodoloji.github.io/metodoloji/guides/skills-guide.html">skills</a></td></tr>
</table>

<h2>Three gates, every action passes one</h2>

<p>Each gate is a runtime hook that reads the record chain and returns a decision envelope. The decision comes from the hook, not from the agent.</p>

<table>
  <tr><th>Gate</th><th>Hook event</th><th>What it checks</th></tr>
  <tr><td><strong>Write code</strong> (<code>guard</code>)</td><td><code>PreToolUse</code> on write and edit tools</td><td>Product code writes need an APPROVED experiment record whose Code Scope covers the path and whose witness is still fresh. Measurement benches under <code>scripts/bench/</code> may be staged under an undecided record. Non-measured wiring is covered by a <code>STRUCT</code> declaration instead of a fake experiment.</td></tr>
  <tr><td><strong>Commit</strong> (<code>quality</code>)</td><td><code>PreToolUse</code> on <code>git commit</code></td><td>Story (<code>S</code>) and Quality Review (<code>QR</code>) coherence, plus Implementation Readiness (<code>IR</code>) and Sprint Planning (<code>SP</code>) for Tier 3 work.</td></tr>
  <tr><td><strong>Deploy</strong> (<code>deploy</code>)</td><td><code>PreToolUse</code> on deploy commands</td><td>Production Readiness (<code>PR</code>) and rollback readiness.</td></tr>
  <tr><td><strong>Session end</strong> (<code>Stop</code>)</td><td><code>Stop</code></td><td>Report-only summary of open work and writes. It never blocks your exit and no production code reads <code>stop_guard</code>.</td></tr>
  <tr><td><strong>Session start</strong></td><td><code>SessionStart</code></td><td>Announces the active roots on one line: <code>METODOLOJI active. {metodoloji-root} = PATH; {project-root} = PATH</code>.</td></tr>
</table>

<p>A denial names its remedy. Experiment records are created with <code>python3 {metodoloji-root}/scripts/create-record.py</code>, measured with a bench that also fails on broken code (<code>--broken</code>), and signed with a <code>GATE-OK-...</code> token.</p>

<h2>Six records, one chain of trust</h2>

<p>Each stage answers one question and links to the stage before it. Rigor tiers scale the ceremony to the risk of the change; a story that declares no tier is treated as Tier 3.</p>

<table>
  <tr><th>Stage</th><th>Record</th><th>Question it answers</th></tr>
  <tr><td>1</td><td>Experiment (<code>E</code>)</td><td>Is the claim measured, falsifiable and signed, with a control arm that fails on the old code?</td></tr>
  <tr><td>2</td><td>Implementation Readiness (<code>IR</code>)</td><td>Is the scope clear enough to plan?</td></tr>
  <tr><td>3</td><td>Sprint Planning (<code>SP</code>)</td><td>Which stories are in this slice and in what order?</td></tr>
  <tr><td>4</td><td>Story (<code>S</code>)</td><td>What changes, what is the acceptance criterion, and which verified scope does it cover?</td></tr>
  <tr><td>5</td><td>Quality Review (<code>QR</code>)</td><td>Do tests and evidence back the acceptance criterion?</td></tr>
  <tr><td>6</td><td>Production Readiness (<code>PR</code>)</td><td>Can this ship, and how does it roll back?</td></tr>
</table>

<table>
  <tr><th>Rigor tier</th><th>Intended work</th><th>Required chain</th></tr>
  <tr><td><strong>Tier 1</strong></td><td>Trivial fix, docs, hotfix</td><td><code>E</code> (policy bypass) → <code>S</code> → <code>QR</code> plus regression evidence. <code>IR</code>, <code>SP</code> and <code>PR</code> are not required.</td></tr>
  <tr><td><strong>Tier 2</strong></td><td>Feature or refactor</td><td><code>E</code> → <code>S</code> → <code>QR</code> plus Story AC metadata and unit tests.</td></tr>
  <tr><td><strong>Tier 3</strong></td><td>Probabilistic, security, core, ML</td><td>Full <code>E → IR → SP → S → QR → PR</code>. This is the default when the tier is absent.</td></tr>
</table>

<p>A record can be an <strong>experiment</strong> (sampled measurement with statistics) or a <strong>contract</strong> (deterministic test over a closed input set; the gate writes a contract note instead of sampling statistics, and the Uncertainty line reads <code>none (contract ...)</code>). Non-measured wiring such as package manifests, CI workflows and layout shells uses a <strong>STRUCT</strong> declaration under <code>docs/development/structural/</code> rather than a made-up hypothesis.</p>

<h2>Three properties that keep the gate honest</h2>

<ul>
  <li><strong>Freshness, not memory:</strong> an approval is dated to the code it measured. <code>hooks/engine/modules/freshness.py</code> checks <code>t2</code> SHA-256 content digests, so an approval goes stale when the code moves and the write is denied until it is re-measured. The <code>[hooks] freshness</code> key selects <code>off</code>, <code>warn</code> or <code>deny</code>.</li>
  <li><strong>The key stays off the repo:</strong> the HMAC gate key lives at <code>~/.metodoloji/gate-key</code> with <code>0600</code> permissions and is never committed or shared. Peer keys in <code>~/.metodoloji/gate-keys/</code> form the trust ring. A teammate's record verifies as <code>FORGED</code> on your machine because it was signed with another key.</li>
  <li><strong>Memory survives the terminal:</strong> <code>.metodoloji/blackboard.sqlite</code> (SQLite WAL, or the <code>json</code> backend if configured) carries active focus, graph links and waiting handoffs across sessions. Focus, links and handoffs are read back by <code>hooks/scripts/orient.py</code>, which computes the <code>NEXT</code> step.</li>
</ul>

<p>The chain is enforced by <code>hooks/engine/modules/record_chain_gate.py</code> and the story rules in <code>story_records.py</code> and <code>story_quality.py</code>. The integrity audit behind the signed tokens is in <a href="docs/design/experiment-integrity.md"><code>docs/design/experiment-integrity.md</code></a>, and the structural-scope category is in <a href="docs/design/structural-scope.md"><code>docs/design/structural-scope.md</code></a>.</p>

<h2>Autonomous resume</h2>

<p>You never have to remember what finished, what was blocked or what comes next. When you return to a project, run <code>/metodoloji:help</code> or ask in plain language (for example, "continue with the next right step"). The <code>help</code> skill reads the saved state through <code>hooks/scripts/orient.py</code>: record chain, sprint status, open plans, stale verdicts and waiting handoffs. It computes the <code>NEXT</code> step and continues from where the project left off.</p>

<h2>One engine, four runtimes</h2>

<p>Every decision comes from one shared Python hook engine at <code>hooks/engine/main.py</code> and its 28 gate and policy modules. The runtime adapters only translate their host's events to the engine's JSON contract, so gate rules are not reimplemented per runtime.</p>

<table>
  <tr><th>Runtime</th><th>Entry point</th><th>Notes</th></tr>
  <tr><td>Claude Code <code>[CC]</code></td><td><code>hooks/hooks.json</code></td><td>Dispatch manifest generated by <code>python3 scripts/sync-hooks-json.py --write</code>; ships <code>SessionStart</code>, <code>PreToolUse</code>, <code>PostToolUse</code> and <code>Stop</code> hooks.</td></tr>
  <tr><td>OpenHands</td><td><code>hooks/hooks.json</code></td><td>Same hook manifest and engine.</td></tr>
  <tr><td>OpenCode (v2)</td><td><code>opencode-plugin/</code></td><td>Thin TypeScript bridge that calls the engine as a subprocess. See <a href="docs/OPENCODE.md"><code>docs/OPENCODE.md</code></a>.</td></tr>
  <tr><td>Hermes Agent</td><td><code>plugin.yaml</code>, <code>__init__.py</code>, <code>hermes_adapter.py</code>, <code>hermes_tools.py</code></td><td>Binds to the Hermes plugin contract over <code>pre_tool_call</code> and ships five deterministic tools (orient, init, verify, key, audit). See <a href="docs/HERMES.md"><code>docs/HERMES.md</code></a>.</td></tr>
</table>

<p>Shared supporting modules include the blackboard and its diagnostics, archive, canvas, fold, chain and handoff parts, plus the workflow command and the plan, reconciler, mirror, state, audit and stop modules. The workflow engine lives in <code>hooks/workflow/</code> with builtin specs in <code>hooks/workflow/builtin/</code> (<code>methodology-chain.json</code>, <code>seo-visibility.json</code>) and command line entry points <code>hooks/scripts/workflow.py</code> and <code>hooks/scripts/chain-gate.py</code>.</p>

<h2>Configuration</h2>

<p>Four config layers are read in order, later wins: plugin <code>config.toml</code>, plugin <code>config.user.toml</code> (gitignored), project <code>docs/config.toml</code>, project <code>docs/config.user.toml</code>. A legacy project copy at <code>metodoloji-output/config.toml</code> is read-only fallback below all four. Hooks read their keys live on every call.</p>

<table>
  <tr><th>Key in <code>[hooks]</code></th><th>Values</th><th>Shipped value</th><th>Effect</th></tr>
  <tr><td><code>code_guard</code></td><td><code>hard</code>, <code>soft</code></td><td><code>hard</code></td><td>Unapproved product code writes are denied at <code>hard</code> and warn-only at <code>soft</code>. For brownfield adoption, set <code>soft</code> temporarily, then tighten back to <code>hard</code>.</td></tr>
  <tr><td><code>quality_gate</code></td><td><code>hard</code>, <code>soft</code></td><td><code>hard</code></td><td>Commit gate denies on missing chain records at <code>hard</code>; warns only at <code>soft</code>.</td></tr>
  <tr><td><code>deploy_guard</code></td><td><code>hard</code>, <code>soft</code></td><td><code>hard</code></td><td>Deploy gate denies on missing <code>PR</code> at <code>hard</code>; warns only at <code>soft</code>.</td></tr>
  <tr><td><code>freshness</code></td><td><code>off</code>, <code>warn</code>, <code>deny</code></td><td><code>warn</code></td><td>How a claim whose code state moved is treated. <code>warn</code> reports <code>STALE</code> and <code>UNKNOWN</code> while still allowing writes; <code>deny</code> blocks an approval whose scope moved.</td></tr>
  <tr><td><code>reproduce</code></td><td><code>off</code>, <code>warn</code>, <code>deny</code></td><td><code>off</code></td><td>When enabled, the story stage re-runs each declared experiment's Measurement Command.</td></tr>
</table>

<p>The workflow engine has its own <code>[workflow]</code> modes (<code>auto_adopt</code>, <code>auto_advance</code>), each <code>off</code>, <code>soft</code> or <code>hard</code> with a default of <code>soft</code>. <code>stop_guard</code> is retained for backward compatibility only; session end is report-only in every mode.</p>

<h2>49 skills, one command surface</h2>

<p>The skills are grouped by role in the <a href="https://metodoloji.github.io/metodoloji/#skills">skills explorer</a> and in <code>skills/</code>: Deliver (record chain, planning, stories and reviews), Discovery (hardening an idea before code exists), Review (failure hunting and editorial passes), Setup (init, gate setup, verify, audit, help) and Tools (docs, context, workflow building and evaluation). Skills use the shared source format plus their customization TOMLs; <code>metodoloji</code> ships 42 customization TOMLs.</p>

<table>
  <tr><th>Command</th><th>Purpose</th></tr>
  <tr><td><code>/metodoloji:init</code></td><td>Install or repair the <code>docs/</code> record skeleton from <code>templates/</code>. One-time and idempotent; never overwrites existing files.</td></tr>
  <tr><td><code>/metodoloji:gate-setup</code></td><td>Generate the machine-local HMAC key at <code>~/.metodoloji/gate-key</code> with <code>0600</code> permissions. Never committed or shared.</td></tr>
  <tr><td><code>/metodoloji:verify</code></td><td>Verify one record and return <code>VERIFIED</code>, <code>FORGED</code>, <code>REJECTED</code> or <code>ADVISORY-BLOCK</code>.</td></tr>
  <tr><td><code>/metodoloji:audit</code></td><td>Check plugin integrity, bridge TOMLs, chain gaps and gate modes.</td></tr>
  <tr><td><code>/metodoloji:add &lt;source&gt;</code></td><td>Analyze a repository URL, docs site or PDF/Markdown source into <code>docs/research/external/&lt;slug&gt;/context.md</code>.</td></tr>
  <tr><td><code>/metodoloji:help</code> (skill)</td><td>Read saved state through <code>orient.py</code>, show the <code>NEXT</code> step and resume where the project left off.</td></tr>
</table>

<p>Setup runs once per project, then you prompt normally:</p>

<pre><code>/metodoloji:init          # install docs/ record skeleton (never overwrites existing files)
/metodoloji:gate-setup    # create the machine-local HMAC key outside the repo
/metodoloji:audit         # check plugin health, bridge wiring and gate modes</code></pre>

<p>Two rules. Never inspect or <code>cat</code> the gate key: the guard blocks key references, and key issues are fixed with <code>/metodoloji:gate-setup</code>. Expect <code>FORGED</code> on a teammate's record because each machine signs with its own local key.</p>

<h2>Install</h2>

<p><strong>Requirements:</strong> Python 3.11+, Git 2.x, POSIX <code>sh</code> (Git Bash on Windows) and one supported runtime.</p>

<details open>
<summary><strong>1. Claude Code <code>[CC]</code></strong></summary>

<pre><code>/plugin marketplace add https://github.com/metodoloji/metodoloji
/plugin install metodoloji@metodoloji</code></pre>

</details>

<details>
<summary><strong>2. OpenHands</strong></summary>

<pre><code>from openhands.sdk.plugin import install_plugin
install_plugin("github:metodoloji/metodoloji")</code></pre>

</details>

<details>
<summary><strong>3. OpenCode (v2)</strong></summary>

<pre><code>// opencode.jsonc: point METODOLOJI_PLUGIN_ROOT at your checkout
{ "plugins": ["./opencode-plugin"] }</code></pre>

<p>From Git: <code>opencode plugin add 'github:metodoloji/metodoloji#main::path:opencode-plugin'</code>. The Git install includes only <code>opencode-plugin/</code>, so point <code>METODOLOJI_PLUGIN_ROOT</code> at a metodoloji checkout; otherwise the guard fails closed. Details are in <a href="docs/OPENCODE.md"><code>docs/OPENCODE.md</code></a>.</p>

</details>

<details>
<summary><strong>4. Hermes Agent</strong></summary>

<pre><code>hermes plugins install metodoloji/metodoloji
hermes plugins enable metodoloji</code></pre>

<p>Verify the registrations with <code>hermes plugins doctor ~/.hermes/plugins/metodoloji</code>, then start a new session or restart the gateway. Details are in <a href="docs/HERMES.md"><code>docs/HERMES.md</code></a>.</p>

</details>

<h2>Landing page and interactive guides</h2>

<p>The landing page at <a href="https://metodoloji.github.io/metodoloji/">https://metodoloji.github.io/metodoloji/</a> is static and dependency-free. It holds a gate simulator for the write, commit and deploy paths, a record chain explorer that opens stages by tier, a session replay from an empty project to a shipped change, charts generated from repository records, a skills explorer and install tabs. Every number on the page comes from <code>site/assets/data.js</code>, which is generated by <code>python3 scripts/build-landing-data.py</code>; <code>python3 scripts/build-landing-data.py --check</code> verifies that the file is current. The page follows the repository's own gate discipline and its cleanup records are approved experiment records.</p>

<p>Five interactive guides are hosted on the site and use the same theme tokens as the landing page (<code>site/assets/guides.css</code>):</p>

<table>
  <tr><th>Guide</th><th>On the site</th></tr>
  <tr><td>Record chain</td><td><a href="https://metodoloji.github.io/metodoloji/guides/chain-guide.html">chain-guide.html</a></td></tr>
  <tr><td>Blackboard</td><td><a href="https://metodoloji.github.io/metodoloji/guides/blackboard-guide.html">blackboard-guide.html</a></td></tr>
  <tr><td>Handoff</td><td><a href="https://metodoloji.github.io/metodoloji/guides/handoff-guide.html">handoff-guide.html</a></td></tr>
  <tr><td>Workflow</td><td><a href="https://metodoloji.github.io/metodoloji/guides/workflow-guide.html">workflow-guide.html</a></td></tr>
  <tr><td>Skills</td><td><a href="https://metodoloji.github.io/metodoloji/guides/skills-guide.html">skills-guide.html</a></td></tr>
</table>

<p>Five more guides live in the repository under <code>docs/assets/readme/</code>: <a href="docs/assets/readme/hook-engine-guide.html">hook engine</a>, <a href="docs/assets/readme/freshness-guide.html">freshness</a>, <a href="docs/assets/readme/canvas-guide.html">canvas</a>, <a href="docs/assets/readme/integrity-guide.html">integrity</a> and <a href="docs/assets/readme/radar-guide.html">radar</a>. All ten guides are single-sourced in <code>docs/assets/readme/</code>. The Pages workflow runs <code>python3 scripts/build-guides.py</code>, which copies the five site guides into <code>site/guides/</code> and links <code>site/assets/guides.css</code> into each head so their colours, fonts and radii follow the landing page theme.</p>

## Verify your install

Every check runs offline with no credentials:

```bash
python -m pytest -q                       # 5,300+ tests: hook engine, bridges, skills
sh scripts/check-plugin.sh                # plugin structure audit
sh scripts/check-custom.sh                # bridge TOML static audit
sh scripts/check-methodology.sh           # record format audit
sh scripts/check-techdebt.sh              # tech-debt inventory audit
python scripts/check-handoff.py           # handoff wiring lint
python3 {metodoloji-root}/scripts/check-triggers.py          # trigger collision audit
python3 scripts/external-context.py check --project-root . --strict
```

<p>The seven checks above (pytest plus six static audits) are the local gate every change must clear before landing. Negative gate checks run via <code>sh {metodoloji-root}/scripts/check-plugin.sh --negtest</code> and <code>sh {metodoloji-root}/scripts/check-custom.sh --negtest</code>. The full bench population is derived by glob in <code>scripts/bench/run_all.py</code>; CI runs <code>python3 scripts/bench/run_all.py --skip-full-suite</code> beside the test job.</p>

<p><strong>Jev review (off by default):</strong> opt-in per project (<code>[jev] enabled = false</code>), advisory-only, and never on a hook path (<code>hooks/scripts/jev_runtime.py</code>). Once a project lists a surface, its owning skill's call site is required, and the answer is an advisory signal, never a gate, a token or <code>Gate Evidence</code>. See <a href="docs/JEV.md"><code>docs/JEV.md</code></a>.</p>

<h2>Repository layout</h2>

<pre><code>metodoloji/
├── hooks/engine/        # shared Python hook engine and 28 gate and policy modules
├── hooks/scripts/       # hook entry points, orient, blackboard, workflow, chain gate, skeleton, Jev
├── hooks/hooks.json     # generated dispatch manifest (python3 scripts/sync-hooks-json.py --write)
├── hooks/workflow/      # workflow state machine, evidence store and builtin specs
├── skills/              # 49 skills and 42 customization TOMLs
├── templates/           # record templates (_template_E..PR and STRUCT) plus project docs templates
├── commands/            # /metodoloji:init, gate-setup, verify, audit, add
├── opencode-plugin/     # OpenCode v2 TypeScript bridge
├── plugin.yaml          # Hermes Agent manifest (+ __init__.py, hermes_adapter.py, hermes_tools.py)
├── config.toml          # plugin config layer (with config.user.toml, gitignored)
├── scripts/             # audits, record CLI, bench harness, release tools, site and guide builders
│   └── bench/           # 499 measurement benches and run_all.py
├── site/                # static landing page (index.html, assets, data.js generator output)
├── docs/                # runtime guides, design notes, development and quality records
│   ├── experiments/     # 632 experiment records plus raw samples
│   └── assets/readme/   # single-source interactive HTML guides
└── .github/workflows/   # quality checks, release numbers and GitHub Pages deploy</code></pre>

<h2>Docs and guides</h2>

<ul>
  <li><strong>Runtime ports:</strong> <a href="docs/OPENCODE.md"><code>docs/OPENCODE.md</code></a> and <a href="docs/HERMES.md"><code>docs/HERMES.md</code></a></li>
  <li><strong>Design notes:</strong> <a href="docs/design/experiment-integrity.md"><code>docs/design/experiment-integrity.md</code></a> and <a href="docs/design/structural-scope.md"><code>docs/design/structural-scope.md</code></a></li>
  <li><strong>Jev:</strong> <a href="docs/JEV.md"><code>docs/JEV.md</code></a></li>
  <li><strong>Project skeleton docs installed by init:</strong> <a href="templates/README.md"><code>templates/README.md</code></a> and <a href="templates/external-context-README.md"><code>templates/external-context-README.md</code></a></li>
  <li><strong>Security:</strong> <a href="SECURITY.md"><code>SECURITY.md</code></a></li>
  <li><strong>License:</strong> MIT, see <a href="LICENSE"><code>LICENSE</code></a></li>
</ul>

<h2>Contributing</h2>

<p>Open an experiment record with a <code>--broken</code> control bench, or a <code>STRUCT</code> declaration for work that makes no measurable claim. Implement only inside the verified scope, add regression tests for the changed behavior, and clear the seven local checks before landing. Source content and shipped docs are strictly English. Each commit owns one release number: the pre-commit hook bumps the manifests and every derived version claim together, including this README, the init command cache example and the landing page files.</p>
