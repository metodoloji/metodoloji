<div align="center">
  <h1>metodoloji</h1>
  <p><strong>Prompts can be ignored. Hooks cannot.</strong><br>
  Runtime gates block writes, commits and deploys until the evidence exists.</p>
  <p><code>v0.6.82</code> | MIT License | Python 3.11+ | Claude Code, OpenHands, OpenCode, Hermes Agent</p>
  <p><a href="https://metodoloji.github.io/metodoloji/">Landing page</a> | <a href="https://metodoloji.github.io/metodoloji/#gates">Try the gate</a> | <a href="https://metodoloji.github.io/metodoloji/#chain">Record chain</a> | <a href="https://metodoloji.github.io/metodoloji/#evidence">Evidence</a> | <a href="https://github.com/metodoloji/metodoloji">GitHub</a></p>
</div>

<h2>Three gates, every action passes one</h2>

<table>
  <tr><th>Gate</th><th>Before it runs</th></tr>
  <tr><td><strong>Write code</strong></td><td>An approved experiment covers the file and the approval is still fresh.</td></tr>
  <tr><td><strong>Commit</strong></td><td>The record chain says the story and its quality review are complete.</td></tr>
  <tr><td><strong>Deploy</strong></td><td>Production readiness and rollback are on record.</td></tr>
</table>

<p>It ships 49 skills, a 6-stage record chain (<code>E → IR → SP → S → QR → PR</code>), a blackboard that keeps context across terminals, and the benches that prove its own changes. The <a href="https://metodoloji.github.io/metodoloji/">landing page</a> has the full tour: gate simulator, record chain, session replay, evidence charts and install tabs.</p>

<h2>Interactive guides</h2>

<p><a href="https://metodoloji.github.io/metodoloji/guides/chain-guide.html">Record chain</a> | <a href="https://metodoloji.github.io/metodoloji/guides/blackboard-guide.html">Blackboard</a> | <a href="https://metodoloji.github.io/metodoloji/guides/handoff-guide.html">Handoff</a> | <a href="https://metodoloji.github.io/metodoloji/guides/workflow-guide.html">Workflow</a> | <a href="https://metodoloji.github.io/metodoloji/guides/skills-guide.html">Skills</a></p>

<h2>Start in two commands</h2>

<p>Claude Code:</p>

<pre><code>/plugin marketplace add https://github.com/metodoloji/metodoloji
/plugin install metodoloji@metodoloji</code></pre>

<p>Then run once per project: <code>/metodoloji:init</code>, <code>/metodoloji:gate-setup</code> and <code>/metodoloji:audit</code>. For OpenHands, OpenCode and Hermes Agent, use the install steps on the <a href="https://metodoloji.github.io/metodoloji/#install">landing page</a> or the <a href="docs/OPENCODE.md">OpenCode</a> and <a href="docs/HERMES.md">Hermes</a> guides.</p>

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

<p>The seven checks above run offline with no credentials.</p>

---

<p><a href="LICENSE">License</a> | <a href="SECURITY.md">Security</a> | <a href="docs/design/experiment-integrity.md">Integrity note</a> | <a href="docs/design/structural-scope.md">Structural scope</a> | <a href="docs/JEV.md">Jev review</a></p>
