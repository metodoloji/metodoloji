<div align="center">
  <h1>metodoloji</h1>
  <p><strong>Prompts can be ignored. Hooks cannot.</strong><br>
  <sub>Runtime gates block writes, commits and deploys until the evidence exists.</sub></p>
  <p>
    <code>v0.6.85</code>
    <code>MIT License</code>
    <code>Python 3.11+</code>
    <code>Claude Code, OpenHands, OpenCode, Hermes</code>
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

<p><code>metodoloji</code> runs as a runtime hook in Claude Code, OpenHands, OpenCode (v2) and Hermes Agent. It ships 49 skills, a 6-stage record chain (<code>E → IR → SP → S → QR → PR</code>), a blackboard that keeps context across terminals and a workflow engine.</p>

<blockquote>
  <p>The site has the gate simulator, record chain, session replay, evidence charts, guides and install steps.</p>
</blockquote>
