<div align="center">
  <h1>metodoloji</h1>
  <p><strong>Prompts can be ignored. Hooks cannot.</strong><br>
  <sub>Runtime gates block writes, commits and deploys until the evidence exists.</sub></p>
  <p>
    <code>v0.6.87</code>
    <code>MIT License</code>
    <code>Python 3.11+</code>
    <code>4 runtimes</code>
  </p>
  <p><a href="https://metodoloji.github.io/metodoloji/"><strong>Explore metodoloji.github.io</strong></a></p>
</div>

<hr>

<table>
  <tr>
    <td align="center" width="33%">
      <strong>Write gate</strong><br>
      <sub>Code waits for an approved experiment that still matches the file.</sub>
    </td>
    <td align="center" width="33%">
      <strong>Commit gate</strong><br>
      <sub>The record chain checks the story and its quality review.</sub>
    </td>
    <td align="center" width="34%">
      <strong>Deploy gate</strong><br>
      <sub>Production readiness and rollback must be on record.</sub>
    </td>
  </tr>
</table>

<p align="center">
  <sub>How a change moves</sub><br>
  <code>Plan</code> → <code>Experiment</code> → <code>Code</code> → <code>Bench</code> → <code>Record</code>
</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>Experiment gate</strong><br>
      <sub>Writes need an approved record whose scope still matches the code.</sub>
    </td>
    <td width="50%" valign="top">
      <strong>Record chain</strong><br>
      <sub>Six stages from evidence to a public result; each stage is proven before the next.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Blackboard</strong><br>
      <sub>Keeps working context across terminals and sessions.</sub>
    </td>
    <td width="50%" valign="top">
      <strong>Workflow engine</strong><br>
      <sub>Runs the same gates in Claude Code, OpenHands, OpenCode (v2) and Hermes Agent.</sub>
    </td>
  </tr>
</table>

<p><code>metodoloji</code> ships 49 skills, a 6-stage record chain (<code>E → IR → SP → S → QR → PR</code>), a blackboard and a workflow engine.</p>

<details>
  <summary><strong>The six record stages</strong></summary>
  <br>
  <table>
    <tr><td><code>E</code></td><td><strong>Research Experiment</strong></td><td>Measure first. The story's experiment references verify on this machine.</td></tr>
    <tr><td><code>IR</code></td><td><strong>Implementation Readiness</strong></td><td>Gate 1 holds for the sprint this story belongs to.</td></tr>
    <tr><td><code>SP</code></td><td><strong>Sprint Planning</strong></td><td>The story's sprint record passes the schema check.</td></tr>
    <tr><td><code>S</code></td><td><strong>Story Execution</strong></td><td>Acceptance criteria, definition of done and chain references hold.</td></tr>
    <tr><td><code>QR</code></td><td><strong>Quality Review</strong></td><td>The quality review for this story is approved and coherent.</td></tr>
    <tr><td><code>PR</code></td><td><strong>Production Readiness</strong></td><td>The production readiness record passes the schema check.</td></tr>
  </table>
</details>

<blockquote>
  <p>The site has the gate simulator, record chain, session replay, evidence charts, guides and install steps.</p>
</blockquote>
