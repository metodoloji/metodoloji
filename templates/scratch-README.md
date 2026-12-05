# scratch/

Free exploration area — no guard inspection, no gate required.

## What goes here?

- Quick prototyping code
- One-off experiment scripts
- Temporary analysis files
- Investigation notes
- Benchmark attempts (anything kept moves to `scripts/bench/`)

## What does not?

- Permanent production code (the guard blocks it)
- Experiment records that must pass a gate (those go to `docs/experiments/`)
- Methodology outputs (those go to `docs/design/`, `docs/research/`, `docs/development/`)

## Rules

- Files under `scratch/` **need no gate** — write freely
- But **measurement scripts** must **not** live in scratch — they go to `scripts/bench/`
- Scratch files may be added to `.gitignore` (when not meant to last)
- Security patterns (`gate-key`, `secret`, `token`) are **forbidden** in scratch

## Layout

```
scratch/
├── README.md           ← this file
├── <attempt-name>/     ← each attempt in its own folder
│   ├── explore.py
│   └── notes.md
└── ...
```
