/* metodoloji landing page interactions: vanilla JS, no dependencies. */
(function () {
  "use strict";

  var DATA = window.METODOLOJI_DATA || {
    version: "0.6.78",
    stats: {},
    monthly: [],
    histogram: [],
    benches: [],
    skills: []
  };
  var REDUCED = false;
  try {
    REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch (e) { REDUCED = false; }

  function $(id) { return document.getElementById(id); }
  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
  function num(value) { return String(value); }

  /* ── Terminal line streaming ───────────────────────────── */
  function makeLine(entry) {
    var el = document.createElement("div");
    el.className = "line " + (entry[0] || "muted");
    el.textContent = entry[1] || "";
    return el;
  }

  function streamLines(container, lines, opts) {
    if (!container) return;
    opts = opts || {};
    var token = (container._mtoken || 0) + 1;
    container._mtoken = token;
    if (opts.clear) container.textContent = "";
    var delay = typeof opts.delay === "number" ? opts.delay : 80;
    if (REDUCED || delay <= 0) {
      lines.forEach(function (entry) { container.appendChild(makeLine(entry)); });
      container.scrollTop = container.scrollHeight;
      return;
    }
    lines.forEach(function (entry, index) {
      window.setTimeout(function () {
        if (container._mtoken !== token) return;
        container.appendChild(makeLine(entry));
        container.scrollTop = container.scrollHeight;
      }, index * delay);
    });
  }

  /* ── Copy buttons ──────────────────────────────────────── */
  function legacyCopy(text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    area.remove();
    return ok;
  }

  function copyFeedback(btn, ok) {
    var previous = btn.getAttribute("data-label") || btn.textContent;
    btn.setAttribute("data-label", previous);
    if (ok) {
      btn.textContent = "Copied ✓";
      btn.classList.add("copied");
    } else {
      btn.textContent = "Select & copy";
    }
    window.setTimeout(function () {
      btn.textContent = previous;
      btn.classList.remove("copied");
    }, 1400);
  }

  function copyText(text, btn) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () {
        copyFeedback(btn, true);
      }).catch(function () {
        copyFeedback(btn, legacyCopy(text));
      });
    } else {
      copyFeedback(btn, legacyCopy(text));
    }
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest ? event.target.closest("[data-copy]") : null;
    if (!target) return;
    copyText(target.getAttribute("data-copy") || "", target);
  });

  /* ── Mobile navigation ─────────────────────────────────── */
  (function nav() {
    var toggle = $("nav-toggle");
    var links = $("nav-links");
    if (!toggle || !links) return;
    function setOpen(open) {
      links.classList.toggle("is-open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    }
    toggle.addEventListener("click", function () {
      setOpen(!links.classList.contains("is-open"));
    });
    links.addEventListener("click", function (event) {
      if (event.target.closest("a")) setOpen(false);
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") setOpen(false);
    });
  })();

  /* ── Data-bound static copy ────────────────────────────── */
  (function bindStats() {
    var stats = DATA.stats || {};
    document.querySelectorAll("[data-stat]").forEach(function (el) {
      var key = el.getAttribute("data-stat");
      if (key in stats) el.textContent = num(stats[key]);
    });
    document.querySelectorAll("[data-version]").forEach(function (el) {
      if (!DATA.version) return;
      el.textContent = el.classList.contains("brand-version")
        ? "v" + DATA.version
        : DATA.version;
    });
    document.querySelectorAll("[data-median]").forEach(function (el) {
      if (typeof stats.medianControl === "number") {
        el.textContent = stats.medianControl.toFixed(2);
      }
    });
    (DATA.monthly || []).forEach(function (month) {
      document.querySelectorAll('[data-month="' + month.month + '"]').forEach(function (el) {
        el.textContent = num(month.count);
      });
    });
  })();

  /* ── Hero terminal ─────────────────────────────────────── */
  var HERO_LINES = [
    ["cmd", "$ agent: write src/auth/session.py"],
    ["deny", "✗ DENY  guard: no verified Experiment covers src/auth/session.py"],
    ["muted", "  remedy: create E-NNN → run bench → sign GATE-OK"],
    ["cmd", "$ python3 scripts/bench/bench_auth.py --broken"],
    ["muted", "  control  0.25 (2/8)      old code fails the same claim"],
    ["ok", "  measured 1.00 (8/8)  →  APPROVED, GATE-OK-E-901-… signed"],
    ["cmd", "$ agent: write src/auth/session.py"],
    ["allow", "✓ ALLOW  guard: scope verified, witness current"]
  ];
  (function heroTerminal() {
    var term = $("hero-term");
    if (!term) return;
    var replay = $("hero-replay");
    function play() { streamLines(term, HERO_LINES, { clear: true, delay: 170 }); }
    play();
    if (replay) replay.addEventListener("click", play);
  })();

  /* ── Gate simulator ────────────────────────────────────── */
  (function gateSimulator() {
    var CHAIN = [
      { id: "E", name: "Experiment" },
      { id: "IR", name: "Readiness" },
      { id: "SP", name: "Sprint plan" },
      { id: "S", name: "Story" },
      { id: "QR", name: "Quality review" },
      { id: "PR", name: "Prod ready" }
    ];

    var GATES = {
      write: {
        hook: "guard",
        badge: "hard mode",
        rule: "Writing product code needs an APPROVED experiment record that covers the file scope and is still fresh.",
        requires: ["E"],
        steps: [
          {
            btn: "Attempt unapproved write",
            lines: [
              ["cmd", "$ agent: write src/gate.py"],
              ["deny", "✗ DENY  guard: no verified Experiment covers src/gate.py"],
              ["muted", "  remedy: create E-NNN → run bench → sign GATE-OK"]
            ]
          },
          {
            btn: "Run bench and sign",
            lines: [
              ["cmd", "$ python3 scripts/bench/bench_gate.py --broken"],
              ["muted", "  control  0.00 (0/8)      old code fails the same claim"],
              ["cmd", '$ run_experiment.py --record docs/experiments/E-901.md --run "python3 scripts/bench/bench_gate.py"'],
              ["ok", "  measured 1.00 (8/8) ≥ 1.00  →  DECISION APPROVED"],
              ["ok", "  token GATE-OK-E-901-…, witness commit + scope digest recorded"]
            ]
          },
          {
            btn: "Retry the write",
            lines: [
              ["cmd", "$ agent: write src/gate.py"],
              ["allow", "✓ ALLOW  guard: E-901 covers src/gate.py, witness current"]
            ]
          }
        ]
      },
      commit: {
        hook: "quality",
        badge: "tier 2",
        rule: "Committing needs a Story (S) and a Quality Review (QR) linked to it. Tier 3 also checks IR and SP coherence.",
        requires: ["S", "QR"],
        steps: [
          {
            btn: "Attempt the commit",
            lines: [
              ["cmd", '$ git commit -m "add rate limiter"'],
              ["deny", "✗ DENY  quality: no Story and no Quality Review for this change"],
              ["muted", "  remedy: create S-NNN → write QR-NNN → retry the commit"]
            ]
          },
          {
            btn: "Create Story and Quality Review",
            lines: [
              ["cmd", "$ /metodoloji:quality-record"],
              ["muted", "  S-042   Story          acceptance criteria linked to E-901"],
              ["ok", "  QR-042  Quality review APPROVED: tests pass, findings closed"],
              ["ok", "  records signed and linked to the change"]
            ]
          },
          {
            btn: "Retry the commit",
            lines: [
              ["cmd", '$ git commit -m "add rate limiter"'],
              ["allow", "✓ ALLOW  quality: S-042 ✓  QR-042 ✓  chain coherent and fresh"]
            ]
          }
        ]
      },
      deploy: {
        hook: "deploy",
        badge: "tier 3",
        rule: "Deploying needs a Production Readiness (PR) record with a rollback plan. The deploy hook checks both before the release command runs.",
        requires: ["PR"],
        steps: [
          {
            btn: "Attempt the deploy",
            lines: [
              ["cmd", "$ deploy --prod"],
              ["deny", "✗ DENY  deploy: no Production Readiness record with a rollback plan"],
              ["muted", "  remedy: create PR-NNN from the approved QR records"]
            ]
          },
          {
            btn: "Create Production Readiness",
            lines: [
              ["cmd", "$ /metodoloji:production-readiness"],
              ["ok", "  PR-007  Production readiness  APPROVED: checks and monitoring listed"],
              ["ok", "  rollback: previous release pinned and ready"]
            ]
          },
          {
            btn: "Retry the deploy",
            lines: [
              ["cmd", "$ deploy --prod"],
              ["allow", "✓ ALLOW  deploy: PR-007 ✓  rollback ready"]
            ]
          }
        ]
      }
    };

    var state = { key: "write", step: 0 };
    var term = $("gate-term");
    var hookEl = $("gate-hook");
    var badgeEl = $("gate-badge");
    var statusEl = $("gate-status");
    var stepLabel = $("gate-step-label");
    var progressEl = $("gate-progress");
    var progressBar = $("gate-progress-bar");
    var ruleEl = $("gate-rule");
    var chainEl = $("gate-chain");
    var nextBtn = $("gate-next");
    var resetBtn = $("gate-reset");
    var tabs = document.querySelectorAll("[data-gate]");
    if (!term || !nextBtn) return;

    function gate() { return GATES[state.key]; }

    function statusFor(step) {
      if (step === 0) return { text: "Ready", cls: "" };
      if (step === 1) return { text: "Deny", cls: "deny" };
      if (step === 2) return { text: "Approved", cls: "approved" };
      return { text: "Allow", cls: "allow" };
    }

    function renderChain() {
      var current = gate();
      var approved = state.step >= 2;
      chainEl.innerHTML = CHAIN.map(function (node) {
        var required = current.requires.indexOf(node.id) !== -1;
        var cls = "mini-node";
        var stateText = "context";
        if (!required) {
          cls += " is-skip";
        } else if (state.step === 1) {
          cls += " is-blocked";
          stateText = "blocked";
        } else if (approved) {
          cls += " is-approved";
          stateText = "approved";
        } else {
          stateText = "required";
        }
        return '<div class="' + cls + '" title="' + esc(node.name + ": " + stateText) + '" aria-label="' + esc(node.name + ": " + stateText) + '">' +
          "<strong>" + esc(node.id) + "</strong><span>" + esc(node.name) + "</span></div>";
      }).join("");
    }

    function renderControls() {
      var current = gate();
      var status = statusFor(state.step);
      statusEl.textContent = status.text;
      statusEl.className = "status-pill" + (status.cls ? " " + status.cls : "");
      stepLabel.textContent = "Step " + state.step + " of 3";
      var pct = Math.round((state.step / 3) * 100);
      progressEl.style.transform = "scaleX(" + (pct / 100) + ")";
      progressBar.setAttribute("aria-valuenow", String(pct));
      if (state.step < 3) {
        nextBtn.disabled = false;
        nextBtn.textContent = current.steps[state.step].btn;
      } else {
        nextBtn.disabled = true;
        nextBtn.textContent = "Gate open ✓";
      }
      renderChain();
    }

    function reset(animate) {
      state.step = 0;
      var current = gate();
      hookEl.textContent = "hook, " + current.hook;
      badgeEl.textContent = current.badge;
      ruleEl.textContent = current.rule;
      streamLines(term, [["muted", "// waiting for the agent's next tool call…"]], { clear: true, delay: 0 });
      renderControls();
      if (animate === false) { /* no-op */ }
    }

    function advance() {
      var current = gate();
      if (state.step >= 3) return;
      var lines = current.steps[state.step].lines;
      state.step += 1;
      streamLines(term, lines, { clear: false, delay: 85 });
      renderControls();
    }

    tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        state.key = tab.getAttribute("data-gate");
        tabs.forEach(function (t) {
          var active = t === tab;
          t.classList.toggle("is-active", active);
          t.setAttribute("aria-selected", active ? "true" : "false");
        });
        reset();
      });
    });
    nextBtn.addEventListener("click", advance);
    resetBtn.addEventListener("click", function () { reset(); });

    reset();
  })();

  /* ── Record chain explorer ─────────────────────────────── */
  (function chainExplorer() {
    var STAGES = [
      {
        id: "E", name: "Experiment", path: "docs/experiments/E-NNN.md",
        question: "Is this claim measured?",
        records: "Theory, falsifiable hypothesis, bench design, raw samples and a signed decision.",
        opens: "Product code edits inside its declared scope.",
        example: "Decision: APPROVED: H-150: measured=1.0 == threshold=1.0\nGate Evidence: GATE-OK-E-150-…\nRaw Samples: docs/experiments/E-150/raw/samples.jsonl"
      },
      {
        id: "IR", name: "Implementation readiness", path: "docs/development/IR-NNN.md",
        question: "Are the inputs ready before development starts?",
        records: "Research inputs, design links, success criteria, dependencies and risks.",
        opens: "Sprint planning for Tier 3 work.",
        example: "Research inputs: E-150, E-236\nSuccess criteria: every read path is covered\nRisks: fixture drift, CI budget"
      },
      {
        id: "SP", name: "Sprint plan", path: "docs/development/SP-NNN.md",
        question: "What is in scope, and what is out?",
        records: "One-sentence goal, stories with points, capacity, blockers and time-boxed debt.",
        opens: "Story creation and the sprint board.",
        example: "Goal: enforce the gate on every write path\nStories: S-042 (3 pts), S-043 (2 pts)\nBlockers: none"
      },
      {
        id: "S", name: "Story", path: "docs/development/stories/S-NNN.md",
        question: "What exactly gets built, and how do we know it is done?",
        records: "User story, Given/When/Then acceptance criteria, tasks and linked experiment records.",
        opens: "Quality review and the commit gate.",
        example: "As an operator I want unapproved writes blocked.\nAC: write to src/ → DENY until E-901 is APPROVED\nExperiment refs: E-901"
      },
      {
        id: "QR", name: "Quality review", path: "docs/quality/QR-NNN.md",
        question: "Does the change meet the standard?",
        records: "Verdict, tests run, review findings, definition of done and open risks.",
        opens: "The commit gate; on Tier 3 it feeds production readiness.",
        example: "Status: APPROVED\nTests: 14 passed\nFindings: 3 closed, 0 open\nLinked story: S-042"
      },
      {
        id: "PR", name: "Production readiness", path: "docs/development/PR-NNN.md",
        question: "Can this ship, and can it be rolled back?",
        records: "Checks, monitoring, rollback plan and sign-off from the approved QR records.",
        opens: "The deploy gate.",
        example: "Status: APPROVED\nChecks: smoke, health, migration dry-run\nRollback: previous release pinned"
      }
    ];

    var TIERS = {
      "1": {
        name: "Tier 1: fast track",
        required: ["E", "S", "QR"],
        desc: "E (policy bypass) → S → QR, plus regression evidence. IR, SP and PR are not required."
      },
      "2": {
        name: "Tier 2: feature or refactor",
        required: ["E", "S", "QR"],
        desc: "E → S → QR, plus story acceptance criteria and unit tests. IR, SP and PR are not required."
      },
      "3": {
        name: "Tier 3: full chain (default)",
        required: ["E", "IR", "SP", "S", "QR", "PR"],
        desc: "Full chain E → IR → SP → S → QR → PR. Required for core, security and ML work, and the default when no tier is declared."
      }
    };

    var state = { tier: "1", approved: [], selected: "E" };
    var track = $("chain-track");
    var detail = $("chain-detail");
    var fill = $("chain-progress-fill");
    var bar = $("chain-progress-bar");
    var label = $("chain-progress-label");
    var pctEl = $("chain-progress-pct");
    var message = $("chain-message");
    var nextBtn = $("chain-next");
    var resetBtn = $("chain-reset");
    var tierTitle = $("tier-title");
    var tierDesc = $("tier-desc");
    var tierBtns = document.querySelectorAll("[data-tier]");
    if (!track || !detail) return;

    function tier() { return TIERS[state.tier]; }
    function required() { return tier().required; }
    function stage(id) {
      return STAGES.filter(function (s) { return s.id === id; })[0];
    }
    function isRequired(id) { return required().indexOf(id) !== -1; }
    function nextRequired() {
      return required().filter(function (id) { return state.approved.indexOf(id) === -1; })[0];
    }

    function renderDetail() {
      var s = stage(state.selected) || STAGES[0];
      var skipped = !isRequired(s.id);
      detail.innerHTML =
        '<div class="detail-top"><span class="detail-code">' + esc(s.id) + "</span>" +
        '<h3 class="detail-title">' + esc(s.name) + "</h3></div>" +
        '<p class="detail-question"><strong>' + esc(s.question) + "</strong></p>" +
        '<dl class="detail-facts">' +
        "<div class=\"detail-fact\"><dt>What it records</dt><dd>" + esc(s.records) + "</dd></div>" +
        "<div class=\"detail-fact\"><dt>Gate it opens</dt><dd>" + esc(s.opens) + "</dd></div>" +
        "<div class=\"detail-fact\"><dt>Record path</dt><dd><code>" + esc(s.path) + "</code></dd></div>" +
        "<div class=\"detail-fact\"><dt>Links</dt><dd>Each stage cites the record before it.</dd></div>" +
        "</dl>" +
        '<pre class="detail-example">' + esc(s.example) + "</pre>" +
        (skipped ? '<p class="detail-skip-note">Not required at Tier ' + esc(state.tier) + ". Shown for context.</p>" : "");
    }

    function renderTrack() {
      var next = nextRequired();
      track.innerHTML = STAGES.map(function (s) {
        var req = isRequired(s.id);
        var done = state.approved.indexOf(s.id) !== -1;
        var cls = "chain-node";
        var stateText = "required";
        if (!req) {
          cls += " is-skipped";
          stateText = "not required";
        } else if (done) {
          cls += " is-approved";
          stateText = "✓ approved";
        } else if (s.id === next) {
          cls += " is-next";
          stateText = "next";
        }
        if (state.selected === s.id) cls += " is-selected";
        return '<button class="' + cls + '" type="button" data-stage="' + esc(s.id) + '" aria-pressed="' + (state.selected === s.id ? "true" : "false") + '" title="' + esc(s.name + ": " + stateText) + '">' +
          '<span class="node-code"><i aria-hidden="true"></i>' + esc(s.id) + "</span>" +
          '<span class="node-name">' + esc(s.name) + "</span>" +
          '<span class="node-state">' + esc(stateText) + "</span></button>";
      }).join("");
      track.querySelectorAll("[data-stage]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          state.selected = btn.getAttribute("data-stage");
          renderTrack();
          renderDetail();
        });
      });
    }

    function renderProgress() {
      var req = required();
      var approvedCount = req.filter(function (id) { return state.approved.indexOf(id) !== -1; }).length;
      var pct = Math.round((approvedCount / req.length) * 100);
      fill.style.transform = "scaleX(" + (pct / 100) + ")";
      bar.setAttribute("aria-valuenow", String(pct));
      label.textContent = approvedCount + " of " + req.length + " required stages approved";
      pctEl.textContent = pct + "%";
      var complete = approvedCount === req.length;
      message.classList.toggle("is-done", complete);
      if (complete) {
        message.textContent = "Chain complete: the gate opens. Commit and deploy checks now pass.";
        nextBtn.textContent = "Chain complete ✓";
        nextBtn.disabled = true;
      } else {
        message.textContent = "Click a stage above to inspect it. Approve the required stages in order to see the gate open.";
        nextBtn.textContent = "Approve next stage";
        nextBtn.disabled = false;
      }
    }

    function renderAll() {
      tierTitle.textContent = tier().name;
      tierDesc.textContent = tier().desc;
      tierBtns.forEach(function (btn) {
        var active = btn.getAttribute("data-tier") === state.tier;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
      renderTrack();
      renderDetail();
      renderProgress();
    }

    function resetChain() {
      state.approved = [];
      state.selected = required()[0];
      renderAll();
    }

    tierBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.tier = btn.getAttribute("data-tier");
        resetChain();
      });
    });

    nextBtn.addEventListener("click", function () {
      var next = nextRequired();
      if (!next) return;
      state.approved.push(next);
      state.selected = next;
      renderAll();
    });

    resetBtn.addEventListener("click", resetChain);

    resetChain();
  })();

  /* ── Session replay ────────────────────────────────────── */
  (function sessionReplay() {
    var STEPS = [
      {
        rail: "Setup", tag: "once", label: "Set up once",
        lines: [
          ["cmd", "$ /plugin marketplace add https://github.com/metodoloji/metodoloji"],
          ["cmd", "$ /plugin install metodoloji@metodoloji"],
          ["muted", "  plugin installed: Claude Code [CC]"],
          ["cmd", "$ /metodoloji:init"],
          ["ok", "  skeleton installed: docs/experiments, docs/development, docs/quality"],
          ["cmd", "$ /metodoloji:gate-setup"],
          ["ok", "  HMAC key ready, ~/.metodoloji/gate-key, mode 0600"],
          ["muted", "  key stays outside the repository and is never committed"]
        ],
        memory: [
          ["project: acme-api", ""],
          ["status: ready", "is-green"],
          ["gate modes: hard", "is-green"]
        ]
      },
      {
        rail: "Orient", tag: "NEXT", label: "Read the board",
        lines: [
          ["cmd", "$ /metodoloji:help"],
          ["muted", "  orient.py reads the board and the docs"],
          ["muted", "  records: E=0 IR=0 SP=0 S=0 QR=0 PR=0"],
          ["muted", "  gate_key: present, skeleton: installed"],
          ["ok", '  NEXT: research-experiment → open E-001 for "rate limiter"']
        ],
        memory: [
          ['focus: "rate limiter"', ""],
          ["records: 0", ""],
          ["NEXT: research-experiment", "is-amber"]
        ]
      },
      {
        rail: "Experiment", tag: "E-001", label: "Prove the claim",
        lines: [
          ["cmd", '$ create-record.py --kind experiment --id E-001 --title "Rate limiter protects the login route"'],
          ["cmd", '$ run_experiment.py --record docs/experiments/E-001.md --run "python3 scripts/bench/bench_rate_limit.py"'],
          ["muted", "  control   0.25 (3/12)   old code fails the same claim"],
          ["ok", "  measured  1.00 (12/12)  →  DECISION APPROVED"],
          ["ok", "  token GATE-OK-E-001-…, raw samples written and hashed"],
          ["muted", "  witness recorded: commit + scope digest"]
        ],
        memory: [
          ["E-001: APPROVED (GATE-OK)", "is-green"],
          ["handoff → check-implementation-readiness: waiting", "is-amber"],
          ["purpose: research E-001", ""]
        ]
      },
      {
        rail: "Build", tag: "S-001", label: "Write the code",
        lines: [
          ["cmd", "$ agent: edit src/rate_limit.py"],
          ["allow", "✓ ALLOW  guard: E-001 covers src/rate_limit.py, witness current"],
          ["ok", "  tests   14 passed"],
          ["ok", "  story   S-001 → review (acceptance criteria linked to E-001)"]
        ],
        memory: [
          ["story S-001: review", ""],
          ["handoff.dev-story: consumed", "is-green"],
          ["purpose: dev S-001", ""]
        ]
      },
      {
        rail: "Review", tag: "QR-001", label: "Record the review",
        lines: [
          ["cmd", "$ /metodoloji:quality-record"],
          ["ok", "  QR-001  APPROVED: 14 tests pass, 3 findings closed"],
          ["cmd", '$ git commit -m "add rate limiter"'],
          ["allow", "✓ ALLOW  quality gate: S-001 ✓  QR-001 ✓  chain coherent"]
        ],
        memory: [
          ["QR-001: APPROVED", "is-green"],
          ["commit: allowed", "is-green"],
          ["handoff → production-readiness: waiting", "is-amber"]
        ]
      },
      {
        rail: "Ship", tag: "PR-001", label: "Ship with a rollback",
        lines: [
          ["cmd", "$ /metodoloji:production-readiness"],
          ["ok", "  PR-001  APPROVED: checks, monitoring and rollback plan staged"],
          ["cmd", "$ deploy --prod"],
          ["allow", "✓ ALLOW  deploy gate: PR-001 ✓  rollback ready"],
          ["ok", "  status: shipped"]
        ],
        memory: [
          ["PR-001: APPROVED", "is-green"],
          ["status: shipped", "is-green"],
          ["rollback: previous release pinned", "is-green"]
        ]
      }
    ];

    var state = { index: 0, playing: false, timer: null };
    var term = $("session-term");
    var stepLabel = $("session-step-label");
    var stepsEl = $("session-steps");
    var memoryEl = $("session-memory");
    var fill = $("session-progress");
    var bar = $("session-progress-bar");
    var pctLabel = $("session-progress-label");
    var nextBtn = $("session-next");
    var playBtn = $("session-play");
    var resetBtn = $("session-reset");
    if (!term || !stepsEl) return;

    function stopPlay() {
      state.playing = false;
      if (state.timer) window.clearTimeout(state.timer);
      state.timer = null;
    }

    function updatePlayButton() {
      if (!playBtn) return;
      playBtn.textContent = state.playing ? "Stop" : "Auto-run";
      playBtn.disabled = !state.playing && state.index === STEPS.length - 1;
    }

    function render() {
      var step = STEPS[state.index];
      var pct = Math.round(((state.index + 1) / STEPS.length) * 100);
      stepLabel.textContent = "Step " + (state.index + 1) + " of " + STEPS.length + ", " + step.label;
      fill.style.transform = "scaleX(" + (pct / 100) + ")";
      bar.setAttribute("aria-valuenow", String(pct));
      pctLabel.textContent = (state.index + 1) + " / " + STEPS.length;

      stepsEl.innerHTML = STEPS.map(function (s, i) {
        var cls = "session-step";
        if (i === state.index) cls += " is-current";
        else if (i < state.index) cls += " is-done";
        var number = i < state.index ? "✓" : String(i + 1);
        return '<li><button class="' + cls + '" type="button" data-session="' + i + '"' +
          (i === state.index ? ' aria-current="step"' : "") + ">" +
          '<span class="session-step-num" aria-hidden="true">' + number + "</span>" +
          '<span class="session-step-title">' + esc(s.rail) + "</span>" +
          '<span class="session-step-tag">' + esc(s.tag) + "</span></button></li>";
      }).join("");
      stepsEl.querySelectorAll("[data-session]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          stopPlay();
          state.index = parseInt(btn.getAttribute("data-session"), 10);
          render();
        });
      });

      memoryEl.innerHTML = step.memory.map(function (entry) {
        return '<span class="memory-chip ' + esc(entry[1] || "") + '">' + esc(entry[0]) + "</span>";
      }).join("");

      if (nextBtn) nextBtn.disabled = state.index >= STEPS.length - 1;
      updatePlayButton();
      streamLines(term, step.lines, { clear: true, delay: 65 });
    }

    function schedule() {
      if (!state.playing) return;
      if (state.index >= STEPS.length - 1) {
        stopPlay();
        updatePlayButton();
        return;
      }
      state.timer = window.setTimeout(function () {
        if (!state.playing) return;
        state.index += 1;
        render();
        schedule();
      }, 1550);
    }

    if (nextBtn) {
      nextBtn.addEventListener("click", function () {
        stopPlay();
        if (state.index < STEPS.length - 1) {
          state.index += 1;
          render();
        }
      });
    }
    if (playBtn) {
      playBtn.addEventListener("click", function () {
        if (state.playing) {
          stopPlay();
          updatePlayButton();
          return;
        }
        if (state.index >= STEPS.length - 1) {
          state.index = 0;
          render();
        }
        state.playing = true;
        updatePlayButton();
        schedule();
      });
    }
    if (resetBtn) {
      resetBtn.addEventListener("click", function () {
        stopPlay();
        state.index = 0;
        render();
      });
    }

    render();
  })();

  /* ── Evidence charts ───────────────────────────────────── */
  (function evidence() {
    var stats = DATA.stats || {};

    /* Monthly bars */
    var monthlyEl = $("monthly-chart");
    if (monthlyEl && DATA.monthly && DATA.monthly.length) {
      var monthly = DATA.monthly;
      var maxMonth = Math.max.apply(null, monthly.map(function (m) { return m.count; }));
      monthlyEl.innerHTML = monthly.map(function (m) {
        var height = Math.max(4, Math.round((m.count / maxMonth) * 150));
        return '<div class="bar-col' + (m.partial ? " is-partial" : "") + '" title="' + esc(m.label + ": " + m.count + " records" + (m.partial ? " (partial month)" : "")) + '">' +
          '<span class="bar-value">' + esc(m.count) + "</span>" +
          '<div class="bar-fill" style="height:' + height + 'px"></div>' +
          '<span class="bar-label">' + esc(m.label) + (m.partial ? " *" : "") + "</span></div>";
      }).join("");
    }

    /* Decisions donut */
    var donut = $("decisions-donut");
    if (donut && stats.experiments) {
      var approved = stats.approved || 0;
      var rejected = stats.rejected || 0;
      var total = stats.experiments || 1;
      var a = (approved / total) * 100;
      var b = a + (rejected / total) * 100;
      donut.style.background =
        "conic-gradient(var(--green) 0 " + a.toFixed(2) + "%, var(--red) " +
        a.toFixed(2) + "% " + b.toFixed(2) + "%, var(--dim) " + b.toFixed(2) + "% 100%)";
      donut.setAttribute("aria-label",
        "Donut chart: " + approved + " approved, " + rejected + " rejected, " +
        (stats.draft || 0) + " draft out of " + total + " experiment records.");
    }

    /* Control histogram */
    var histEl = $("histogram");
    var readout = $("hist-readout");
    var histogram = DATA.histogram || [];
    if (histEl && histogram.length) {
      var maxHist = Math.max.apply(null, histogram.map(function (b) { return b.count; }));
      histEl.innerHTML = histogram.map(function (bin, index) {
        var pct = Math.max(3, Math.round((bin.count / maxHist) * 100));
        var label = bin.from.toFixed(1) + "–" + bin.to.toFixed(1) + ": " + bin.count + " records";
        return '<button class="hist-bar' + (index === 0 ? " is-zero" : "") + '" type="button" title="' + esc(label) + '" aria-label="' + esc(label) + '" data-from="' + esc(bin.from.toFixed(1)) + '" data-to="' + esc(bin.to.toFixed(1)) + '" data-count="' + esc(bin.count) + '">' +
          '<span style="height:' + pct + '%"></span></button>';
      }).join("");
      if (readout) {
        var defaultText = "Median control " + Number(stats.medianControl || 0).toFixed(2) +
          ", " + num(stats.controlZero) + " records score exactly 0.00.";
        readout.textContent = defaultText;
        histEl.querySelectorAll(".hist-bar").forEach(function (barEl) {
          function show() {
            readout.textContent = barEl.getAttribute("data-from") + "–" + barEl.getAttribute("data-to") +
              ", " + barEl.getAttribute("data-count") + " records";
          }
          function hide() { readout.textContent = defaultText; }
          barEl.addEventListener("mouseenter", show);
          barEl.addEventListener("focus", show);
          barEl.addEventListener("mouseleave", hide);
          barEl.addEventListener("blur", hide);
        });
      }
      var medianEl = $("hist-median");
      if (medianEl && typeof stats.medianControl === "number") {
        medianEl.style.left = (Math.min(1, Math.max(0, stats.medianControl)) * 100) + "%";
      }
    }

    /* Bench viewer */
    var listEl = $("bench-list");
    var detailEl = $("bench-detail");
    var benches = DATA.benches || [];
    if (listEl && detailEl && benches.length) {
      var activeIndex = 0;

      function renderList() {
        listEl.innerHTML = benches.map(function (b, i) {
          var active = i === activeIndex;
          return '<button class="bench-item' + (active ? " is-active" : "") + '" type="button" role="option" aria-selected="' + (active ? "true" : "false") + '" data-bench="' + i + '">' +
            '<span class="bench-id">' + esc(b.id) + "</span>" +
            '<span class="bench-item-title" title="' + esc(b.title) + '">' + esc(b.title) + "</span></button>";
        }).join("");
        listEl.querySelectorAll("[data-bench]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            activeIndex = parseInt(btn.getAttribute("data-bench"), 10);
            renderList();
            renderDetail();
          });
        });
      }

      function renderDetail() {
        var b = benches[activeIndex];
        var measured = typeof b.measured === "number" ? b.measured : 0;
        var control = typeof b.control === "number" ? b.control : 0;
        var measuredPct = Math.round(measured * 100);
        var controlPct = Math.round(control * 100);
        detailEl.innerHTML =
          "<h4>" + esc(b.title) + "</h4>" +
          '<p class="bench-meta">' + esc(b.id) + ", " + esc(b.date) + ", n=" + esc(b.measured_n == null ? "?" : b.measured_n) + " probes, " + esc(b.record) + "</p>" +
          '<code class="bench-hyp">' + esc(b.hypothesis) + "</code>" +
          '<div class="meters">' +
            '<div class="meter-row"><span>With metodoloji</span><div class="meter product"><span style="transform:scaleX(' + measured + ')"></span></div><strong>' + measured.toFixed(2) + "</strong></div>" +
            '<div class="meter-row"><span>Broken control</span><div class="meter control"><span style="transform:scaleX(' + control + ')"></span></div><strong>' + control.toFixed(2) + "</strong></div>" +
          "</div>" +
          '<span class="bench-verdict">✓ ' + esc(b.verdict) + ", signed gate</span>" +
          '<div class="bench-command"><code>' + esc(b.reproduce) + '</code><button class="copy-btn" type="button" data-copy="' + esc(b.reproduce) + '">Copy</button></div>' +
          '<p class="bench-token">' + esc(b.gate) + "</p>";
      }

      renderList();
      renderDetail();
    }
  })();

  /* ── Freshness widget ──────────────────────────────────── */
  (function freshness() {
    var btn = $("fresh-btn");
    var status = $("fresh-status");
    var digest = $("fresh-digest");
    var guard = $("fresh-guard");
    var message = $("fresh-message");
    var widget = $("fresh-widget");
    if (!btn || !status) return;
    var stale = false;
    var CURRENT_DIGEST = "t2:9f2a4c1b";
    var NEW_DIGEST = "t2:5c81d0e7";

    function setState() {
      if (stale) {
        status.textContent = "Stale";
        status.className = "badge badge-stale";
        digest.textContent = NEW_DIGEST;
        guard.textContent = "write denied";
        guard.classList.add("is-stale");
        message.textContent = "The code moved after E-042 was signed. Guard denies writes in src/auth/** until the claim is re-measured.";
        btn.textContent = "Re-measure E-042";
        if (widget) widget.classList.add("is-stale");
      } else {
        status.textContent = "Current";
        status.className = "badge badge-current";
        digest.textContent = CURRENT_DIGEST;
        guard.textContent = "write allowed";
        guard.classList.remove("is-stale");
        message.textContent = "The code matches the digest the gate signed.";
        btn.textContent = "Simulate a scoped edit";
        if (widget) widget.classList.remove("is-stale");
      }
    }

    btn.addEventListener("click", function () {
      if (stale) {
        stale = false;
        CURRENT_DIGEST = NEW_DIGEST;
        setState();
        message.textContent = "E-042 re-measured against the new digest. Writes in scope are allowed again.";
      } else {
        stale = true;
        setState();
      }
    });

    setState();
  })();

  /* ── Skills explorer ───────────────────────────────────── */
  (function skillsExplorer() {
    var grid = $("skill-grid");
    var filters = $("skill-filters");
    var search = $("skill-search");
    var countEl = $("skill-count");
    var showAllBtn = $("skill-showall");
    var skills = DATA.skills || [];
    if (!grid || !filters) return;

    var state = { category: "All", query: "", showAll: false };
    var CATEGORY_ORDER = ["Discovery", "Deliver", "Review", "Setup", "Tools"];
    var counts = { All: skills.length };
    CATEGORY_ORDER.forEach(function (cat) {
      counts[cat] = skills.filter(function (s) { return s.category === cat; }).length;
    });

    function renderFilters() {
      var cats = ["All"].concat(CATEGORY_ORDER);
      filters.innerHTML = cats.map(function (cat) {
        return '<button class="filter-btn' + (state.category === cat ? " is-active" : "") + '" type="button" data-filter="' + esc(cat) + '" aria-pressed="' + (state.category === cat ? "true" : "false") + '">' +
          esc(cat === "All" ? "All" : cat) + " " + esc(counts[cat] || 0) + "</button>";
      }).join("");
      filters.querySelectorAll("[data-filter]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          state.category = btn.getAttribute("data-filter");
          state.showAll = false;
          renderFilters();
          renderGrid();
        });
      });
    }

    function renderGrid() {
      var query = state.query.trim().toLowerCase();
      var filtered = skills.filter(function (s) {
        if (state.category !== "All" && s.category !== state.category) return false;
        if (!query) return true;
        return (s.name + " " + s.description + " " + (s.full || "")).toLowerCase().indexOf(query) !== -1;
      });
      var isDefaultView = state.category === "All" && !query;
      var limit = 12;
      var visible = isDefaultView && !state.showAll ? filtered.slice(0, limit) : filtered;

      grid.innerHTML = visible.length ? visible.map(function (s) {
        var catLabel = s.deprecated ? "Legacy" : s.category;
        return '<article class="skill-card">' +
          '<div class="skill-card-top"><span class="skill-name">' + esc(s.name) + "</span>" +
          '<span class="skill-cat' + (s.deprecated ? " is-legacy" : "") + '">' + esc(catLabel) + "</span></div>" +
          '<p class="skill-desc" title="' + esc(s.full || s.description) + '">' + esc(s.description) + "</p></article>";
      }).join("") : '<p class="skill-empty">No skills match this search. Try another word or category.</p>';

      if (isDefaultView) {
        countEl.textContent = "Showing " + visible.length + " of " + filtered.length + " skills";
      } else {
        countEl.textContent = "Showing " + visible.length + " of " + filtered.length + " matches (" + skills.length + " skills total)";
      }

      if (showAllBtn) {
        showAllBtn.hidden = !isDefaultView;
        showAllBtn.textContent = state.showAll ? "Show first " + limit : "Show all " + skills.length;
      }
    }

    if (search) {
      search.addEventListener("input", function () {
        state.query = search.value || "";
        state.showAll = false;
        renderGrid();
      });
    }
    if (showAllBtn) {
      showAllBtn.addEventListener("click", function () {
        state.showAll = !state.showAll;
        renderGrid();
      });
    }

    renderFilters();
    renderGrid();
  })();

  /* ── Install runtime tabs ──────────────────────────────── */
  (function runtimeTabs() {
    var tabs = document.querySelectorAll("[data-runtime]");
    var panels = document.querySelectorAll("[data-panel]");
    if (!tabs.length) return;
    tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        var key = tab.getAttribute("data-runtime");
        tabs.forEach(function (t) {
          var active = t === tab;
          t.classList.toggle("is-active", active);
          t.setAttribute("aria-selected", active ? "true" : "false");
        });
        panels.forEach(function (panel) {
          panel.hidden = panel.getAttribute("data-panel") !== key;
        });
      });
    });
  })();
})();
