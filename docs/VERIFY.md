## Verify your install

Every check runs offline with no credentials.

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

The seven checks above run offline with no credentials. Negative gate checks run via `sh {metodoloji-root}/scripts/check-plugin.sh --negtest` and `sh {metodoloji-root}/scripts/check-custom.sh --negtest`.
