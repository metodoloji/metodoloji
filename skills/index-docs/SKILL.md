---
name: index-docs
description: 'Generates or updates an index.md to reference all docs in the folder. Use if user requests to create or update an index of all files in a specific folder'
triggers: ["index-docs", "/index-docs"]
---

## Progress Visibility

Keep the user oriented while the workflow runs. Progress updates are notifications, not pauses: never wait for a reply and never stop the run to show them.

- At the start of each task, phase or validation group, emit one line: `▶️ {what starts} — {why or related item}`. For task-based work use `▶️ Task X/Y: {task description} — {related AC}`.
- When a task, phase or validation group finishes, emit one line: `✅ {what finished} — {result}`. For implementation tasks use `✅ Task X/Y tamamlandı — testler geçti`.
- During long exploration or analysis, if 10 or more consecutive tool calls pass with no output to the user, emit a 1-2 sentence interim summary: "Şu an X'i inceliyorum çünkü Y".
- Write these lines in {communication_language}. When handing work to a subagent, include these progress rules in the subagent prompt.

## Metodoloji

Bu yuzey arastirma metodolojisine baglidir: `{metodoloji-root}/hooks/workflow/builtin/methodology-chain.json` — Belgele (dokumantasyon).
Uretilen dizin/dokuman bir iddiadir; belgesel kayitlar Turkce alan etiketleriyle tutulur.
Belgesel karar kod yazma izni degildir; kod her durumda Mod A mekanik onayini ister.


# Index Docs

**Goal:** Generate or update an index.md to reference all docs in a target folder.


## EXECUTION

### Step 1: Scan Directory

- List all files and subdirectories in the target location

### Step 2: Group Content

- Organize files by type, purpose, or subdirectory

### Step 3: Generate Descriptions

- Read each file to understand its actual purpose and create brief (3-10 word) descriptions based on the content, not just the filename

### Step 4: Create/Update Index

- Write or update index.md with organized file listings


## OUTPUT FORMAT

```markdown
# Directory Index

## Files

- **[filename.ext](./filename.ext)** - Brief description
- **[another-file.ext](./another-file.ext)** - Brief description

## Subdirectories

### subfolder/

- **[file1.ext](./subfolder/file1.ext)** - Brief description
- **[file2.ext](./subfolder/file2.ext)** - Brief description

### another-folder/

- **[file3.ext](./another-folder/file3.ext)** - Brief description
```


## HALT CONDITIONS

- HALT if target directory does not exist or is inaccessible
- HALT if user does not have write permissions to create index.md


## VALIDATION

- Use relative paths starting with ./
- Group similar files together
- Read file contents to generate accurate descriptions - don't guess from filenames
- Keep descriptions concise but informative (3-10 words)
- Sort alphabetically within groups
- Skip hidden files (starting with .) unless specified

## Customization

Load this skill's effective configuration before acting (three-layer merge:
skill `customize.toml` ← team `{project-root}/custom/<skill>.toml` ← personal
`{project-root}/custom/<skill>.user.toml`):

Run: `python3 {metodoloji-root}/hooks/engine/resolve_customization.py --skill {skill-root} --project-root {project-root} --key workflow`
