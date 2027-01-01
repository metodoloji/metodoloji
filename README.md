<div align="center">
  <h1>metodoloji</h1>
  <p><strong>Mechanical approval gates for coding agents, enforced at the runtime hook boundary.</strong></p>
  <p><code>v0.6.81</code> | MIT License | Python 3.11+</p>
  <p><a href="https://metodoloji.github.io/metodoloji/">Landing page</a> | <a href="https://metodoloji.github.io/metodoloji/#install">Install</a> | <a href="https://metodoloji.github.io/metodoloji/#evidence">Evidence</a> | <a href="https://github.com/metodoloji/metodoloji">GitHub</a></p>
</div>

`metodoloji` blocks code writes, commits and deploys until the required evidence exists. It runs as a runtime hook in Claude Code, OpenHands, OpenCode (v2) and Hermes Agent. It ships 49 skills, a 6-stage record chain (`E → IR → SP → S → QR → PR`), a SQLite blackboard and a workflow engine.

The <a href="https://metodoloji.github.io/metodoloji/">landing page</a> has the full tour: a gate simulator, the record chain explorer, a session replay, live evidence charts and install steps for every runtime.

<h2>Interactive guides</h2>

<a href="https://metodoloji.github.io/metodoloji/guides/chain-guide.html">Record chain</a> | <a href="https://metodoloji.github.io/metodoloji/guides/blackboard-guide.html">Blackboard</a> | <a href="https://metodoloji.github.io/metodoloji/guides/handoff-guide.html">Handoff</a> | <a href="https://metodoloji.github.io/metodoloji/guides/workflow-guide.html">Workflow</a> | <a href="https://metodoloji.github.io/metodoloji/guides/skills-guide.html">Skills</a>

<h2>Quick start</h2>

Claude Code:

<pre><code>/plugin marketplace add https://github.com/metodoloji/metodoloji
/plugin install metodoloji@metodoloji</code></pre>

Then run once per project: `/metodoloji:init`, `/metodoloji:gate-setup` and `/metodoloji:audit`. Other runtimes: see the <a href="docs/OPENCODE.md">OpenCode guide</a> and the <a href="docs/HERMES.md">Hermes guide</a>.

## Verify your install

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

The seven checks above run offline with no credentials.

---

<p><a href="LICENSE">License</a> | <a href="SECURITY.md">Security</a> | <a href="docs/design/experiment-integrity.md">Integrity note</a> | <a href="docs/design/structural-scope.md">Structural scope</a> | <a href="docs/JEV.md">Jev review</a></p>
