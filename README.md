<div align="center">
  <h1>metodoloji</h1>
  <p><strong>Prompts can be ignored. Hooks cannot.</strong><br>
  Runtime gates block writes, commits and deploys until the evidence exists.</p>
  <p><code>v0.6.83</code> | MIT License | Python 3.11+</p>
</div>

`metodoloji` runs as a runtime hook in Claude Code, OpenHands, OpenCode (v2) and Hermes Agent. It ships 49 skills, a 6-stage record chain (`E → IR → SP → S → QR → PR`), a blackboard that keeps context across terminals and a workflow engine.

Gate simulator, record chain, session replay, evidence charts and install steps for every runtime: <a href="https://metodoloji.github.io/metodoloji/">metodoloji.github.io</a>

<h2>Quick start</h2>

<p>Claude Code:</p>

<pre><code>/plugin marketplace add https://github.com/metodoloji/metodoloji
/plugin install metodoloji@metodoloji</code></pre>

<p>Then once per project: <code>/metodoloji:init</code>, <code>/metodoloji:gate-setup</code> and <code>/metodoloji:audit</code>. Install steps for OpenHands, OpenCode and Hermes Agent are on the site.</p>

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
