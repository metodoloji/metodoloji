"""Tests for hooks/engine/modules/bash_targets.py — write-target extraction.

Pins the ACTUAL behavior of extract_bash_targets: redirects, operand scans,
in-place editors, interpreter eval, PowerShell cmdlets. The defects that were
once pinned here as `BUG:` (the `>>` split, operator tokens leaking into
operand scans, a redirect swallowing the cp/mv destination) are fixed — the
assertions below hold the corrected behavior, so a regression flips them red.
"""

import sys
from pathlib import Path

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules.bash_targets import (  # noqa: E402
    _read_patch_targets,
    _space_out_redirects,
    extract_bash_targets,
    extract_bash_targets_ex,
)


# --- E-037: inline eval must not promote a version literal to a target ------


def test_inline_eval_ignores_a_quoted_version_literal():
    """A dotted version token inside `-c` code is not a write target (E-037).

    Real consuming-project session (2026-10-12): the command below was
    denied with "No approved experiment record for 0.1.0 … attempt #19" —
    the inline-eval candidate regex matched the quoted version literal and
    is_code_target's fail-closed tail read its `.0` suffix as an unknown
    code extension. Inspection commands that MENTION a version must never
    be gated as writes.
    """
    cmd = (
        """python3 -c "import sys; sys.path.insert(0, 'scripts/bench'); """
        """from contract import rules; print(rules.secondary_version_files('.', '0.1.0'))"""
        """ 2>&1 | head -5; echo "==="; """
        """bash scripts/check-contract-version.sh --help 2>&1 | cat -A | head -8"""
    )
    assert extract_bash_targets(cmd) == [], (
        "a quoted version literal was extracted as a write target")


def test_inline_eval_still_finds_real_inline_writes():
    """The closure must not blind the inline-eval write scan (E-037 control)."""
    cmd = "python3 -c \"open('src/new_module.py','w').write('x')\""
    assert extract_bash_targets(cmd) == ["src/new_module.py"]


# --- _space_out_redirects: quote/escape-aware redirect separation ----------

def test_space_out_redirects_single_gt():
    # A bare `>` gets spaces around it.
    assert _space_out_redirects("echo hi >out.txt") == "echo hi  > out.txt"
    # Already-spaced redirect gets an extra space inserted.
    assert _space_out_redirects("echo hi > out.txt") == "echo hi  >  out.txt"


def test_space_out_redirects_ignores_quotes():
    # Single-quoted `>` is left alone; the trailing bare `>` gets spaced.
    out = _space_out_redirects("echo 'a > b' >real.txt")
    assert out == "echo 'a > b'  > real.txt"
    # Double quotes are honoured the same way (`in_d` guards the `>`), and the
    # append `>>` stays ONE unit — it used to split into two `>` markers (the
    # previously pinned `>>` defect).
    out2 = _space_out_redirects('echo "x > y" >>log')
    assert out2 == 'echo "x > y"  >> log'


def test_space_out_redirects_escaped_char():
    assert _space_out_redirects(r"echo \> >real.txt") == r"echo \>  > real.txt"


def test_space_out_redirects_double_gt():
    # FIXED: `>>` is spaced as ONE unit (like `&&`/`||`), so append never
    # arrives as two `>` markers every consumer must reassemble — the old
    # actual was "cat f  >  > log.txt".
    assert _space_out_redirects("cat f >>log.txt") == "cat f  >> log.txt"
    assert _space_out_redirects("cat f >> log.txt") == "cat f  >>  log.txt"


# --- extract_bash_targets: redirects ----------------------------------------

def test_redirect_single_gt_target():
    assert extract_bash_targets("echo hi > src/out.txt") == ["src/out.txt"]
    assert extract_bash_targets("echo hi >src/out.txt") == ["src/out.txt"]


def test_append_redirect_double_gt():
    # Append destination extracted exactly once: `>>` stays one token, so no
    # phantom `>` target is produced (it used to split and yield a spurious
    # ">" alongside the real destination).
    assert extract_bash_targets("cat f >> logs/app.log") == ["logs/app.log"]
    assert extract_bash_targets("echo a >> x.txt && echo b >> y.txt") == ["x.txt", "y.txt"]


def test_append_redirect_single_gt_unchanged():
    # Single `>` keeps working; a split remnant never appears twice.
    assert extract_bash_targets("echo x > logs/app.log") == ["logs/app.log"]
    assert extract_bash_targets("echo a > x.txt && echo b > y.txt") == ["x.txt", "y.txt"]


# --- tee --------------------------------------------------------------------

def test_tee_target():
    assert extract_bash_targets("cmd | tee build/result.txt") == ["build/result.txt"]
    assert extract_bash_targets("cmd | tee -a log.txt") == ["log.txt"]


# --- sed -i ----------------------------------------------------------------

def test_sed_inplace_target():
    res = extract_bash_targets("sed -i 's/foo/bar/' src/app.py")
    assert "src/app.py" in res
    res2 = extract_bash_targets("sed -i.bak 's/x/y/' notes.md")
    assert any("notes.md" in t for t in res2)


def test_sed_without_i_no_target():
    assert extract_bash_targets("sed 's/x/y/' src/app.py") == []


def test_sed_inplace_operands_stop_at_a_redirect():
    # The operand scan used to leak the operator itself (`>`, `>>`) as a path
    # and to take the redirect/read tail for sed operands.
    assert extract_bash_targets("sed -i 's/a/b/' f.py > out.log") == ["f.py", "out.log"]
    assert extract_bash_targets("sed -i 's/a/b/' f.py >> out.log") == ["f.py", "out.log"]
    assert extract_bash_targets("sed -i 's/a/b/' f.py < in.txt") == ["f.py"]


def test_sed_inplace_program_is_never_a_target():
    # The old "tail[1:] / else tail[-1]" rule reported the inline program when
    # no file operand followed — an extensionless script passes is_code_target
    # (fail-closed tail), so the gate would deny on a script string.
    assert extract_bash_targets("sed -i 's/a/b/'") == []
    assert extract_bash_targets("sed -i -e 's/a/b/'") == []
    # With -e/-f every remaining operand is a file (attached forms included).
    assert extract_bash_targets("sed -i -e 's/a/b/' file.py") == ["file.py"]
    assert extract_bash_targets("sed -i -es/a/b/ file.py") == ["file.py"]
    assert extract_bash_targets("sed -i -f prog.sed file.py") == ["file.py"]


def test_fd_prefix_is_not_a_path():
    # `2>` spaces into `2` + `>`; the digit must not arrive as an operand.
    assert extract_bash_targets("sed -i 's/a/b/' f.py 2> err.log") == ["f.py", "err.log"]
    assert extract_bash_targets("touch f.ts 2> err.log") == ["f.ts", "err.log"]


# --- cp / mv / install ------------------------------------------------------

def test_cp_mv_install_target_is_dest():
    assert extract_bash_targets("cp a.py b.py") == ["b.py"]
    assert extract_bash_targets("mv src/old.py src/new.py") == ["src/new.py"]
    assert extract_bash_targets("install -m 755 x.py bin/x.py") == ["bin/x.py"]


def test_cp_multi_arg_dest():
    assert extract_bash_targets("cp a.py b.py lib/") == ["lib/"]


def test_cp_dest_survives_a_redirect():
    # The flat "last non-flag token" rule made `cp a b > /dev/null` report
    # /dev/null as the destination — the copy target itself never reached the
    # guard (probe 2026-10-04, an E-063-class write blindness).
    assert extract_bash_targets("cp a.py src/b.py > /dev/null") == ["src/b.py", "/dev/null"]
    assert extract_bash_targets("cp a.py b.py 2>&1") == ["b.py"]
    assert extract_bash_targets("mv a.py src/b.py >> log.txt") == ["src/b.py", "log.txt"]
    assert extract_bash_targets("install -m 755 x.py bin/x.py > /dev/null") == ["bin/x.py", "/dev/null"]


# --- curl / wget -----------------------------------------------------------

def test_curl_output_flag():
    assert extract_bash_targets("curl -o out.json http://x") == ["out.json"]
    assert extract_bash_targets("curl -o out.json http://x --max-time 5") == ["out.json"]


def test_curl_output_flag_not_limited_to_first_two_tokens():
    # E-063: the old scan looked only at after[:2], so an output flag behind
    # other flags (a very common curl invocation) escaped entirely.
    assert extract_bash_targets("curl -sSL -o out.bin http://x") == ["out.bin"]
    assert extract_bash_targets("curl --output out.bin http://x") == ["out.bin"]
    assert extract_bash_targets("curl --output=out.bin http://x") == ["out.bin"]
    assert extract_bash_targets("curl -oout.bin http://x") == ["out.bin"]


def test_wget_lowercase_o():
    assert extract_bash_targets("wget -o downloaded.zip http://x/y.zip") == ["downloaded.zip"]


def test_wget_uppercase_o():
    # E-063: -O / --output-document is wget's DOCUMENT flag (lowercase -o is the
    # LOG flag). The extractor recognized neither uppercase form, so a fetched
    # code file bypassed the guard; the old test pinned that miss as a "BUG".
    assert extract_bash_targets("wget -O downloaded.zip http://x/y.zip") == ["downloaded.zip"]
    assert extract_bash_targets(
        "wget --output-document=downloaded.zip http://x/y.zip") == ["downloaded.zip"]
    assert extract_bash_targets("wget -q -O dl.zip http://x") == ["dl.zip"]


def test_wget_remote_name_only_yields_nothing():
    # Plain wget / curl -O derive the name from the URL; it is not statically
    # resolvable, so no target is fabricated (fail-closed at the caller).
    assert extract_bash_targets("wget http://x/y.zip") == []
    assert extract_bash_targets("curl -O http://x/y.tar") == []


def test_curl_without_o_no_target():
    assert extract_bash_targets("curl http://x") == []


# --- in-place editors / coreutils writes (E-063) ----------------------------

def test_sed_long_in_place():
    # `--in-place` does not start with `-i`, so the long form used to extract
    # nothing while `sed -i` was caught.
    assert extract_bash_targets("sed --in-place 's/a/b/' src/a.py") == ["src/a.py"]
    assert extract_bash_targets("sed --in-place=.bak 's/a/b/' src/a.py") == ["src/a.py"]


def test_touch_creates_or_rewrites():
    assert extract_bash_targets("touch src/new.ts") == ["src/new.ts"]
    assert extract_bash_targets("touch src/a.ts src/b.ts") == ["src/a.ts", "src/b.ts"]
    # A value-taking flag's argument is not a target.
    assert extract_bash_targets("touch -d 2020-01-01 src/a.ts") == ["src/a.ts"]
    assert extract_bash_targets("touch -m src/a.ts") == ["src/a.ts"]


def test_truncate_target():
    assert extract_bash_targets("truncate -s 0 src/a.py") == ["src/a.py"]
    assert extract_bash_targets("truncate -s 0") == []


def test_sort_output_flag():
    assert extract_bash_targets("sort -o out.txt in.txt") == ["out.txt"]
    assert extract_bash_targets("sort -k1 -o out.txt in.txt") == ["out.txt"]
    assert extract_bash_targets("sort --output=out.txt in.txt") == ["out.txt"]
    assert extract_bash_targets("sort in.txt") == []


def test_perl_ruby_in_place():
    assert extract_bash_targets("perl -i -pe 's/x/y/' src/app.py") == ["src/app.py"]
    assert extract_bash_targets("perl -pi -e 's/x/y/' src/app.py") == ["src/app.py"]
    assert extract_bash_targets('ruby -i -e "gsub(/x/,\'y\')" src/app.py') == ["src/app.py"]


def test_perl_in_place_needs_inline_program():
    # Without an inline program the following token is the SCRIPT, not a file —
    # guessing there would flag a read as a write, so nothing is extracted.
    assert extract_bash_targets("perl -i src/app.py") == []
    assert extract_bash_targets("perl -pe 's/x/y/' src/app.py") == []


def test_new_scanners_do_not_treat_prose_as_a_write():
    # A command word appearing as an argument must not fabricate a target.
    assert extract_bash_targets("git commit -m 'sort -o x'") == []
    assert extract_bash_targets("ls | sort") == []


# --- dd of= -----------------------------------------------------------------

def test_dd_of_target():
    assert extract_bash_targets("dd if=/dev/zero of=img.bin bs=1M count=1") == ["img.bin"]


# --- git apply / am / checkout ----------------------------------------------

def _patch(tmp_path, body, name="changes.patch"):
    # Forward-slash path: shlex on Windows escapes backslashes, so a Windows
    # path like C:\...\changes.patch is mangled and the file is never read.
    p = str(tmp_path / name).replace("\\", "/")
    Path(p).write_text(body, encoding="utf-8")
    return p


def test_git_apply_patch(tmp_path):
    p = _patch(
        tmp_path,
        "diff --git a/src/a.py b/src/a.py\n"
        "--- a/src/a.py\n"
        "+++ b/src/a.py\n"
        "@@ -1,1 +1,1 @@\n"
        "-old\n"
        "+new\n",
    )
    res = extract_bash_targets(f"git apply {p}")
    assert "src/a.py" in res


def test_git_apply_with_directory_prefix(tmp_path):
    p = _patch(tmp_path, "diff --git a/src/a.py b/src/a.py\n+++ b/src/a.py\n")
    res = extract_bash_targets(f"git apply --directory=sub {p}")
    assert "sub/src/a.py" in res


def test_git_checkout_targets():
    res = extract_bash_targets("git checkout -- src/a.py lib/b.py")
    assert "src/a.py" in res and "lib/b.py" in res


def test_git_checkout_operands_stop_at_a_redirect():
    # Operators after `--` are not checked-out paths.
    assert extract_bash_targets("git checkout -- src/a.py > /dev/null") == ["src/a.py", "/dev/null"]


def test_git_apply_windows_backslash_path(tmp_path):
    # _patch forward-slashes the temp path, so shlex leaves it intact on every
    # platform (a native C:\... path would otherwise be escape-mangled and the
    # patch never opened). Same contract as test_git_apply_patch.
    p = _patch(tmp_path, "diff --git a/src/a.py b/src/a.py\n+++ b/src/a.py\n")
    res = extract_bash_targets(f"git apply {p}")
    assert "src/a.py" in res


# --- patch ------------------------------------------------------------------

def test_patch_file_redirect(tmp_path):
    p = _patch(tmp_path, "diff --git a/x.c b/x.c\n--- a/x.c\n+++ b/x.c\n", "fix.patch")
    res = extract_bash_targets(f"patch < {p}")
    assert "x.c" in res


def test_patch_file_argument(tmp_path):
    p = _patch(tmp_path, "diff --git a/x.c b/x.c\n--- a/x.c\n+++ b/x.c\n", "fix.patch")
    res = extract_bash_targets(f"patch {p}")
    assert "x.c" in res


# --- python open/write/copy -------------------------------------------------

def test_python_open_write():
    cmd = "python3 -c \"open('out/data.txt', 'w').write('x')\""
    assert "out/data.txt" in extract_bash_targets(cmd)


def test_python_write_text():
    cmd = "python3 -c \"Path('src/gen.py').write_text('code')\""
    res = extract_bash_targets(cmd)
    assert "src/gen.py" in res


def test_python_copy():
    cmd = "python3 -c \"shutil.copy('a.py', 'b.py')\""
    res = extract_bash_targets(cmd)
    assert "b.py" in res


# --- interpreter -c with quoted code paths ----------------------------------

def test_interpreter_quote_code_target():
    res = extract_bash_targets("python3 -c 'run(\"scripts/gen.py\")'")
    assert any("scripts/gen.py" == t for t in res)


def test_interpreter_inline_code_no_target():
    assert extract_bash_targets("python3 -c 'print(1)'") == []


# --- interpreter eval flag: exact shorts only (2026-09-30 session regression) --

def test_long_flags_not_mistaken_for_eval():
    # Real opencode session: --value/--type/--scope/--clear end in c/E/e/r and
    # the old `-[a-zA-Z]*[cEer]\b` regex matched them, so the eval branch fired
    # on an ordinary board write and DENIED it as a code write of the quoted
    # blackboard.py script itself.
    assert extract_bash_targets(
        'python "hooks/scripts/blackboard.py" write '
        '--key prd.x.pending --value complete') == []
    assert extract_bash_targets(
        'python "hooks/scripts/blackboard.py" write '
        '--type kv --value Q6 "docs/design/prds/prd.md"') == []
    assert extract_bash_targets('python tool.py --scope docs/x.md --value v') == []
    assert extract_bash_targets('python tool.py --clear state.json "src/gen.py"') == []


def test_eval_flag_must_precede_the_operand():
    # Flags after the script operand belong to the script — running a script
    # is not evaluating inline code (running != writing).
    assert extract_bash_targets('python "scripts/gen.py" --check "src/other.py"') == []
    assert extract_bash_targets('python scripts/gen.py -e "src/other.py"') == []


def test_eval_branch_fires_once_targets_not_duplicated():
    # The old branch ran inside the token loop, so every fall-through token
    # re-appended the same candidates.
    assert extract_bash_targets('python3 -c \'run("scripts/gen.py")\'') == ["scripts/gen.py"]


def test_node_eval_long_flag_still_detected():
    # The tightened flag set must keep genuine long eval forms covered.
    assert extract_bash_targets(
        'node --eval \'require("fs")\' "src/app.js"') == ["src/app.js"]


# --- empty / malformed ------------------------------------------------------

def test_empty_command_no_targets():
    assert extract_bash_targets("") == []
    assert extract_bash_targets(None) == []


def test_malformed_quotes_no_targets():
    assert extract_bash_targets("echo 'unterminated") == []


def test_unrelated_command_no_targets():
    assert extract_bash_targets("ls -la") == []
    assert extract_bash_targets("git status") == []


def test_shell_variable_targets_dropped():
    # Unexpanded $vars are not real paths (live find: "$spool_file" wedge).
    assert extract_bash_targets("cat > $spool_file << 'EOF'\nx\nEOF") == []
    assert extract_bash_targets("echo hi > ${OUT_DIR}/x.txt") == []
    assert extract_bash_targets("cp a.py $DEST/b.py") == []


def test_static_targets_preserved_alongside_shell_vars():
    # Faz 6: static targets are preserved even if other targets have $vars
    res = extract_bash_targets("echo hi > src/out.py && echo log > $LOG")
    assert res == ["src/out.py"]



# --- _read_patch_targets directly -------------------------------------------

def test_read_patch_targets(tmp_path):
    patch = tmp_path / "p.patch"
    patch.write_text(
        "diff --git a/one.py b/one.py\n--- a/one.py\n+++ b/one.py\n"
        "diff --git a/two/two.py b/two/two.py\n--- a/two/two.py\n+++ b/two/two.py\n",
        encoding="utf-8",
    )
    res = _read_patch_targets(str(patch))
    assert "one.py" in res and "two/two.py" in res


def test_read_patch_targets_missing_file():
    assert _read_patch_targets("/nonexistent/x.patch") == []


def test_read_patch_targets_duplicates():
    # Both the `diff --git` and `+++` patterns fire for the same file.
    res = _read_patch_targets(str(Path(".") / "no-such.patch"))
    assert res == []


# --- multi-line commands: comments, heredocs, continuations ------------------
# OpenHands session: a comment+heredoc command yielded phantom targets
# ('#', 'Append', …) and the guard denied "for #". Newlines now segment,
# `#` comments strip line-wise, continuations stay joined.

def test_multiline_comment_heredoc_yields_no_phantoms():
    cmd = (
        'DOC="/tmp/x.md"\n'
        '# Update stepsCompleted in frontmatter\n'
        'sed -i "s/a/b/" "$DOC"\n'
        '# Append scope confirmation\n'
        'cat >> "$DOC" << \'APPEND\'\n'
        'hello\n'
        'APPEND'
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == []
    assert dropped is True  # $DOC destinations honestly reported as dropped


def test_multiline_static_targets_all_collected():
    res = extract_bash_targets('echo a > /tmp/x.txt\nsed -i s/a/b/ /tmp/y.txt')
    assert res == ['/tmp/x.txt', '/tmp/y.txt']


def test_backslash_continuation_not_split():
    assert extract_bash_targets('cp /tmp/a \\\n /tmp/b') == ['/tmp/b']


def test_hash_inside_quotes_and_midword_preserved():
    assert extract_bash_targets('echo "a#b\nc" > /tmp/z.txt') == ['/tmp/z.txt']
    assert extract_bash_targets('echo x > /tmp/out#1.txt') == ['/tmp/out#1.txt']
    assert extract_bash_targets('echo x > /tmp/r.txt # done') == ['/tmp/r.txt']


# --- inline interpreter eval: read-only code yields no write target --------
#
# Live false positive (graph-engineering-arge, 2026-10-01: it took a read-only
# python3 command for a write and blocked it): the guard blocked a READ-ONLY
# one-liner because the eval branch treated every quoted path as a write
# destination. The branch now steps aside only for code that is RECOGNIZABLY
# a pure read — anything unrecognized stays fail-closed (see the two
# long-standing tests above: `run("scripts/gen.py")` is not a read).

def test_inline_eval_readonly_open_yields_no_target():
    assert extract_bash_targets('python3 -c "print(open(\'src/config.ts\').read())"') == []


def test_inline_eval_read_mode_is_not_a_write():
    assert extract_bash_targets('python3 -c "open(\'src/a.ts\', \'r\')"') == []


def test_inline_eval_write_mode_is_still_a_write():
    cmd = 'python3 -c "open(\'src/config.ts\', \'w\').write(\'x\')"'
    assert 'src/config.ts' in extract_bash_targets(cmd)


def test_inline_eval_node_write_sync_is_still_a_write():
    cmd = 'node -e "require(\'fs\').writeFileSync(\'src/a.ts\', \'x\')"'
    assert 'src/a.ts' in extract_bash_targets(cmd)


def test_inline_eval_write_shaped_call_still_takes_the_broad_path():
    # Fail-closed preserved: a write-shaped call keeps the broad extraction that
    # cannot parse the code, so queue-style destinations are still caught.
    cmd = 'python3 -c "import shutil; shutil.copy(\'a\', \'src/a.ts\')"'
    assert 'src/a.ts' in extract_bash_targets(cmd)


def test_readonly_eval_on_a_code_dir_is_not_a_target():
    # The shape that actually blocked the real run: a repo read under src/.
    cmd = 'python3 -c "print(open(\'src/client.ts\').read())"'
    assert extract_bash_targets(cmd) == []


# --- PowerShell write cmdlets (Claude Code's Windows shell) ------------------
# `PowerShell` is a real shell tool on Windows. Its cmdlets are not POSIX, so
# the token walk alone returned no destination and a cmdlet write bypassed the
# guard. These pin the bounded cmdlet scanner — and that it never fires on
# read-only cmdlets.

def test_powershell_set_content_positional():
    assert extract_bash_targets("Set-Content src/a.py 'x'") == ["src/a.py"]


def test_powershell_set_content_named_path():
    assert extract_bash_targets("Set-Content -Path src/a.py -Value x") == ["src/a.py"]
    assert extract_bash_targets("Set-Content -LiteralPath src/a.py -Value x") == ["src/a.py"]


def test_powershell_out_file_and_add_content():
    assert extract_bash_targets("Out-File -FilePath logs/app.log") == ["logs/app.log"]
    assert extract_bash_targets("Add-Content src/a.py 'more'") == ["src/a.py"]


def test_powershell_new_item():
    assert extract_bash_targets("New-Item -ItemType File -Path src/new.py") == ["src/new.py"]
    assert extract_bash_targets("New-Item src/dir/file.py") == ["src/dir/file.py"]


def test_powershell_copy_move_destination():
    assert extract_bash_targets("Copy-Item src/a.py src/b.py") == ["src/b.py"]
    assert extract_bash_targets("Move-Item -Destination src/b.py src/a.py") == ["src/b.py"]


def test_powershell_remove_item_is_not_gated_like_posix_rm():
    # Deletion is not a gated write (POSIX `rm` yields no target), so
    # Remove-Item must stay inert — otherwise Windows would be stricter than
    # macOS for the same intent.
    assert extract_bash_targets("Remove-Item -Path src/a.py -Force") == []
    assert extract_bash_targets("Remove-Item src/a.py src/b.py") == []


def test_powershell_keeps_windows_path_intact():
    # shlex posix mode would eat the backslashes (C:projsrca.py); the cmdlet
    # scanner must preserve the native path so is_code_target can judge it.
    cmd = r"Set-Content -Path C:\proj\src\a.py -Value x"
    assert extract_bash_targets(cmd) == [r"C:\proj\src\a.py"]


def test_powershell_new_item_directory_is_not_a_code_write():
    # `mkdir` yields no target (allowed); a directory New-Item must match it,
    # or an extensionless path would fail is_code_target closed and deny.
    assert extract_bash_targets("New-Item -ItemType Directory -Path docs/foo") == []
    assert extract_bash_targets("New-Item -ItemType Container docs/foo") == []


def test_powershell_cmdlet_named_in_prose_is_inert():
    # Only a pipeline-head cmdlet counts; a name in prose must not fabricate a
    # target (an extensionless one would fail is_code_target closed and deny).
    assert extract_bash_targets("git commit -m 'Set-Content'") == []
    assert extract_bash_targets("echo 'Set-Content' notes") == []
    assert extract_bash_targets("Write-Host Out-File") == []


def test_powershell_pipeline_head_is_matched():
    assert extract_bash_targets("'x' | Set-Content out.py") == ["out.py"]


def test_powershell_redirect_shared_with_posix():
    assert extract_bash_targets("Get-Content a.py > src/out.py") == ["src/out.py"]


def test_powershell_read_only_cmdlets_are_inert():
    assert extract_bash_targets("Get-ChildItem src") == []
    assert extract_bash_targets("Get-Content src/a.py") == []
    assert extract_bash_targets("Write-Host hello") == []
    assert extract_bash_targets("Test-Path src/a.py") == []

# --- opaque interpreter writes fail closed (critique #4) --------------------


def test_opaque_inline_write_reports_unresolved_destination():
    """A runtime-built destination cannot be resolved statically -> dropped.

    `python -c "p = 'src/x'; open(p + '.py', 'w')"` writes a code file but no
    quoted path is a complete target. The extractor must not answer "no
    targets" (which the guard reads as "allow"); it must report an unresolved
    write so code_guard=hard denies it.
    """
    cmd = 'python3 -c "p = \'src/x\'; open(p + \'.py\', \'w\').write(\'y\')"'
    targets, dropped = extract_bash_targets_ex(cmd)
    # The partial token may be reported, but the unresolved write MUST be
    # flagged so code_guard=hard denies it.
    assert dropped is True


def test_readonly_inline_code_is_not_an_opaque_write():
    """A recognizably read-only one-liner stays allowed (E-037 false positive)."""
    targets, dropped = extract_bash_targets_ex(
        "python3 -c \"print(open('src/config.ts').read())\"")
    assert targets == []
    assert dropped is False


def test_plain_inline_print_is_not_an_opaque_write():
    targets, dropped = extract_bash_targets_ex("python3 -c \"print(1)\"")
    assert targets == []
    assert dropped is False


def test_resolved_inline_write_is_not_reported_unresolved():
    """When the destination IS resolved, the normal target path applies."""
    targets, dropped = extract_bash_targets_ex(
        "python3 -c \"open('src/new_module.py','w').write('x')\"")
    assert targets == ["src/new_module.py"]
    assert dropped is False


def test_dotted_identifier_is_not_a_write_path():
    """A board key read is not an inline write (E-174).

    `b['epics.agently']` used to become a target because its extension was
    unknown and the tail is fail-closed, so a read-only board query was denied
    as "No approved experiment record for epics.agently" (2026-11-16).
    """
    targets, dropped = extract_bash_targets_ex(
        "python3 -c \"import sqlite3; b=sqlite3.connect('.m/x.sqlite')"
        ".execute('q').fetchone(); print(b['epics.agently'])\"")
    assert targets == []
    assert dropped is False


def test_dotted_identifier_read_on_stdin_is_not_a_write():
    """`python3 -` reads stdin: same rule, same false positive (E-174)."""
    targets, dropped = extract_bash_targets_ex(
        "python3 - <<'PY'\nprint(b['epics.agently'])\nPY")
    assert targets == []
    assert dropped is False


def test_separator_bearing_unknown_extension_keeps_the_gate():
    """The narrowing is for bare identifiers only, not real paths."""
    targets, _dropped = extract_bash_targets_ex(
        "python3 -c \"open('src/gen.widget','w').write('x')\"")
    assert targets == ["src/gen.widget"]


# --- command position: a subcommand word is not the command ----------------

def test_canvas_touch_subcommand_is_not_touch_1():
    """The documented canvas-touch call must not be read as `touch(1)`.

    Real Agently session (2026-11-16): `blackboard.py canvas touch --path P
    --tool create-story` was denied with "No approved experiment record
    for create-story" — `touch` fired touch(1)'s branch on the
    SUBCOMMAND, and the flag VALUE after `--tool` became the target. The
    call is documented in create-story's own SKILL.md, so the gate was
    refusing its own instruction.
    """
    for tool in ("create-story", "dev-story", "watch"):
        cmd = (f"python3 hooks/scripts/blackboard.py canvas touch "
               f"--path docs/x.md --tool {tool} --project-root .")
        assert extract_bash_targets(cmd) == [], cmd


def test_verb_as_a_flag_value_is_not_a_write():
    assert extract_bash_targets(
        "python3 blackboard.py canvas set --name n --cell c "
        "--content 'touch src/a.py'") == []
    assert extract_bash_targets("python3 blackboard.py link a b --relation touch") == []


def test_command_position_still_catches_the_real_verb():
    """Narrowing must not blind the gate: the verb in command position writes."""
    assert extract_bash_targets("touch src/a.py") == ["src/a.py"]
    assert extract_bash_targets("tee out.txt") == ["out.txt"]
    assert extract_bash_targets("cp a.py b.py") == ["b.py"]


def test_prefixed_write_commands_are_still_caught():
    """A wrapper before the verb must not hide the write.

    The old cp/mv branch scanned `seg[0] == tok`, so every prefixed call
    extracted NOTHING — `sudo cp a.py src/b.py` reached the gate as a
    read-only command (found while fixing the canvas-touch false positive,
    2026-11-16).
    """
    assert extract_bash_targets("sudo cp a.py src/b.py") == ["src/b.py"]
    assert extract_bash_targets("nohup cp a.py src/b.py") == ["src/b.py"]
    assert extract_bash_targets("env X=1 mv a.py b.py") == ["b.py"]
    assert extract_bash_targets("sudo touch src/a.py") == ["src/a.py"]
    assert extract_bash_targets("timeout 30 touch src/a.py") == ["src/a.py"]
    assert extract_bash_targets("nice -n 5 touch src/a.py") == ["src/a.py"]
    assert extract_bash_targets("xargs touch src/a.py") == ["src/a.py"]


def test_find_exec_command_word_is_recognized():
    """`find … -exec touch f` runs touch, so its operand is a target."""
    assert "src/a.py" in extract_bash_targets("find . -exec touch src/a.py ;")


# --- a literal-only print cannot be a write --------------------------------

def test_print_of_a_literal_is_not_a_write():
    """A read-only probe that SHOWS a path must not be gated as writing it.

    Real session (2026-11-16): `python3 -c "print('apps/web/index.ts')"` was
    denied with "No approved experiment record for apps/web/index.ts" while
    only inspecting a tree. A single-argument print of one quoted literal has
    no write shape at all.
    """
    assert extract_bash_targets("""python3 -c "print('src/app.py')\"""") == []
    assert extract_bash_targets("""python3 -c 'print("apps/web/index.ts")'""") == []
    assert extract_bash_targets("node -e \"console.log('src/app.js')\"") == []


def test_print_of_a_literal_on_stdin_is_not_a_write():
    assert extract_bash_targets("python3 - <<'PY'\nprint('src/app.py')\nPY") == []


# --- E-183: every verb that writes a code path names it ----------------------
# The guard gates what this extractor names: a verb that yields nothing is
# judged as a READ. `rsync`, `ln` and `git restore` all overwrote a gated code
# path while naming no target, so the same intent spelled cp/mv/install (or
# `git checkout --`) was denied and these three were allowed.


def test_rsync_destination_is_the_last_operand():
    assert extract_bash_targets("rsync -a /tmp/x src/a.py") == ["src/a.py"]
    assert extract_bash_targets("rsync -az --delete /tmp/x src/a.py") == ["src/a.py"]
    # a prefixed call still names the verb (E-176's position rule)
    assert extract_bash_targets("sudo rsync -a /tmp/x src/a.py") == ["src/a.py"]
    # the SOURCE is a read: only the destination is a write target
    assert extract_bash_targets("rsync -a src/a.py /tmp/out/") == ["/tmp/out/"]


def test_a_destination_flag_carries_the_target():
    # `cp -t src x.txt` writes src/x.txt, but the only operand is the SOURCE:
    # the last-operand rule read the copy as a read (E-184).
    assert extract_bash_targets("cp -t src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("cp -t src/ x.txt") == ["src/x.txt"]
    assert extract_bash_targets("cp --target-directory=src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("cp --target-directory src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("cp -at src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("cp -tsrc x.txt") == ["src/x.txt"]
    assert extract_bash_targets("mv -t src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("mv --target-directory=src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("mv -bt src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("install -t src x.txt") == ["src/x.txt"]
    assert extract_bash_targets("ln --target-directory=src x") == ["src/x"]
    # several operands all land in the named directory
    assert extract_bash_targets("mv -t src a.py b.py") == ["src/a.py", "src/b.py"]


def test_target_directory_does_not_disturb_the_operand_rule():
    # no flag: the destination is still the last operand
    assert extract_bash_targets("cp x.txt src/") == ["src/"]
    assert extract_bash_targets("cp -a x.txt src/a.py") == ["src/a.py"]
    # rsync's -t preserves times; it is not a target directory
    assert extract_bash_targets("rsync -t /tmp/x src/a.py") == ["src/a.py"]
    # a prefixed flag-carrying copy still names the destination
    assert extract_bash_targets("sudo cp -t src x.txt") == ["src/x.txt"]
    # a destination outside the tree stays outside it
    assert extract_bash_targets("cp -t /tmp x.txt") == ["/tmp/x.txt"]
    # a redirect after the operands is still the redirect's destination
    assert extract_bash_targets("cp -t src /tmp/x > /dev/null") == [
        "src/x", "/dev/null"]


def test_ln_link_name_is_the_destination():
    assert extract_bash_targets("ln -sf /tmp/x src/a.py") == ["src/a.py"]
    assert extract_bash_targets("ln src/old.py src/new.py") == ["src/new.py"]
    # `ln -s TARGET` with no link name creates the link under the target's
    # basename in the cwd — a path the command never spells, so nothing is
    # guessed (Known Gaps in E-183).
    assert extract_bash_targets("ln -s /tmp/x") == []


def test_git_restore_names_the_working_tree_file():
    assert extract_bash_targets("git restore src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git restore src/a.py lib/b.py") == ["src/a.py", "lib/b.py"]
    assert extract_bash_targets("git restore src/a.py > /dev/null") == ["src/a.py", "/dev/null"]
    assert extract_bash_targets("git restore --staged src/a.py") == ["src/a.py"]


def test_git_restore_pathspec_that_is_not_a_file_names_nothing():
    # `.`/`./` cover the whole tree, not a path this write spells
    assert extract_bash_targets("git restore .") == []
    assert extract_bash_targets("git restore ./ src/a.py") == ["src/a.py"]
    # a flag's VALUE is a revision, never a path
    assert extract_bash_targets("git restore --source HEAD src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git restore -s origin/main .") == []
    assert extract_bash_targets("git restore --staged src/a.py") == ["src/a.py"]


def test_git_restore_bare_and_directory_pathspecs_stay_fail_closed():
    # gated paths need not look like code: Makefile is gated, and `src/` is a
    # tree of gated files — dropping them would reopen the hole for every
    # name that carries no slash or dot.
    assert extract_bash_targets("git restore Makefile") == ["Makefile"]
    assert extract_bash_targets("git restore src/") == ["src/"]


def test_checkout_without_the_separator_names_its_path():
    # `git checkout P` and `git checkout REV P` rewrite the working tree
    # exactly like `git restore P`, which is already gated (E-184).
    assert extract_bash_targets("git checkout -- src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git checkout src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git checkout HEAD src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git checkout --ours src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git checkout src/") == ["src/"]
    assert extract_bash_targets("git checkout HEAD src/a.py lib/b.py") == [
        "src/a.py", "lib/b.py"]
    assert extract_bash_targets("git checkout HEAD src/a.py > /dev/null") == [
        "src/a.py", "/dev/null"]


def test_a_lone_bare_word_stays_a_branch_switch():
    # `git checkout main` is how a working tree changes branches; the lone
    # operand is a branch unless it plainly spells a path.
    assert extract_bash_targets("git checkout main") == []
    assert extract_bash_targets("git checkout HEAD~2") == []
    assert extract_bash_targets("git checkout v0.3.15") == []
    assert extract_bash_targets("git checkout Makefile") == []
    assert extract_bash_targets("git checkout -") == []


def test_checkout_branch_creation_names_no_path():
    assert extract_bash_targets("git checkout -b feature") == []
    assert extract_bash_targets("git checkout -b feature main") == []
    assert extract_bash_targets("git checkout --orphan fresh") == []
    assert extract_bash_targets("git checkout -B feature src/a.py") == []


def test_checkout_whole_tree_pathspec_is_dropped_like_restore():
    assert extract_bash_targets("git checkout .") == []
    assert extract_bash_targets("git checkout HEAD .") == []
    assert extract_bash_targets("git checkout ./ src/a.py") == ["src/a.py"]


# --- E-185: git's own rename verb names its destination --------------------
# `mv a b` is gated by its last operand; `git mv a b` had no arm at all, so
# the same rename into a code path was read as a read.


def test_git_mv_names_the_destination_it_writes():
    assert extract_bash_targets("git mv docs/x.md src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git mv src/a.py src/b.py") == ["src/b.py"]
    assert extract_bash_targets("git mv src/ docs/") == ["docs/"]
    assert extract_bash_targets("git mv -f src/a.py src/b.py") == ["src/b.py"]
    assert extract_bash_targets("git mv -v src/a.py src/b.py") == ["src/b.py"]
    assert extract_bash_targets("git mv src/a.py src/b.py src/") == ["src/"]
    assert extract_bash_targets("git mv -- docs/x.md src/a.py") == ["src/a.py"]
    assert extract_bash_targets("git mv src/a.py src/b.py > /dev/null") == [
        "src/b.py", "/dev/null"]


def test_git_mv_without_a_write_names_nothing():
    # usage and help: no rename happens
    assert extract_bash_targets("git mv") == []
    assert extract_bash_targets("git mv src/a.py") == []
    assert extract_bash_targets("git mv --help") == []
    # a dry run moves nothing, so its destination is not a write
    assert extract_bash_targets("git mv -n src/a.py src/b.py") == []
    assert extract_bash_targets("git mv --dry-run src/a.py src/b.py") == []
    assert extract_bash_targets("git mv -vn src/a.py src/b.py") == []


def test_new_write_verbs_do_not_fire_in_prose():
    assert extract_bash_targets("git commit -m 'rsync -a a b'") == []
    assert extract_bash_targets("echo 'ln -s a b'") == []


def test_print_only_narrowing_keeps_every_writer_fail_closed():
    """The narrowing must not open the dynamic-writer hole it sits beside."""
    assert extract_bash_targets("""python3 -c "run('scripts/gen.py')\"""") == [
        "scripts/gen.py"]
    assert extract_bash_targets(
        """python3 -c "open('src/gen.ts','w').write('x')\"""") == ["src/gen.ts"]
    # destination built at runtime: still an unresolved write
    assert extract_bash_targets_ex(
        """python3 -c "p='out'; open(p+'.py','w').write('x')\"""")[1] is True
    # a print WRAPPING a call is not literal-only
    assert extract_bash_targets("""python3 -c "print(open('src/a.py').read())\"""") == []
    # a loop that builds strings is not literal-only
    assert extract_bash_targets(
        "python3 - <<'PY'\nfor c in ['sudo touch src/a.py']:\n    print(c)\nPY"
    ) == ["sudo touch src/a.py"]


# --- harbor-session false positives (2026-12-26) -----------------------------
# `python3 - <<'PY' ... s.replace(old, new) ...` had its string literals read as
# write destinations (`subject_version`, code fragments) because the python
# branch treated every two-argument `.replace(` as a filesystem rename. Only
# `os.replace`/`os.rename` are filesystem writes; `str.replace` is not.

def test_inline_string_replace_is_not_a_write_target():
    cmd = (
        "python3 - <<'PY'\n"
        "import pathlib\n"
        "p = pathlib.Path('src/agent_layer/api/main.py')\n"
        "s = p.read_text(encoding='utf-8')\n"
        "s = s.replace(\n"
        "'  \"subject_version\": 1,',\n"
        "'  \"subject_version\": 2,',\n"
        ")\n"
        "p.write_text(s, encoding='utf-8')\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ["src/agent_layer/api/main.py"]
    assert dropped is False


def test_readonly_inline_replace_is_not_an_opaque_write():
    cmd = (
        "curl -s https://example.test | python3 -c "
        "\"import sys; t=sys.stdin.read(); print(t.replace('a','b'))\""
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == []
    assert dropped is False


def test_inline_doc_write_through_literal_variable_resolves():
    cmd = (
        "python3 - <<'PY'\n"
        "p = 'docs/design/EXPERIENCE.md'\n"
        "s = open(p, encoding='utf-8').read()\n"
        "open(p, 'w', encoding='utf-8').write(s)\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ["docs/design/EXPERIENCE.md"]
    assert dropped is False


def test_inline_dynamic_join_write_stays_unresolved():
    cmd = (
        "python3 - <<'PY'\n"
        "base = pathlib.Path('docs/research/external')\n"
        "for slug in ['apollo-io']:\n"
        "    p = base/slug/'context.md'\n"
        "    p.write_text('x', encoding='utf-8')\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == []
    assert dropped is True


def test_inline_static_join_resolves_full_path():
    cmd = (
        "python3 - <<'PY'\n"
        "events = pathlib.Path('src/agent_layer/contracts/events')\n"
        "catalog_path = events / 'catalog.yaml'\n"
        "catalog_path.write_text('x', encoding='utf-8')\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert 'src/agent_layer/contracts/events/catalog.yaml' in targets
    assert 'catalog.yaml' not in targets
    assert dropped is False


def test_inline_mixed_static_and_dynamic_write_fails_closed():
    cmd = (
        "python3 - <<'PY'\n"
        "events = pathlib.Path('src/agent_layer/contracts/events')\n"
        "catalog_path = events / 'catalog.yaml'\n"
        "for name in ['order.created']:\n"
        "    schema_name = f'{name}.schema.json'\n"
        "    path = events / schema_name\n"
        "    path.write_text('{}', encoding='utf-8')\n"
        "catalog_path.write_text('x', encoding='utf-8')\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert 'src/agent_layer/contracts/events/catalog.yaml' in targets
    assert dropped is True


def test_inline_direct_path_literal_write_resolves():
    cmd = (
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "Path('docs/a.md').write_text('hi')\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ['docs/a.md']
    assert dropped is False


def test_inline_write_text_content_literal_is_not_a_target():
    cmd = "python3 -c \"Path('src/gen.py').write_text('code')\""
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ['src/gen.py']
    assert dropped is False


def test_inline_write_text_join_content_is_not_a_target():
    cmd = (
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "p = Path('src/a.py')\n"
        "p.write_text('\\n'.join(['x']))\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ['src/a.py']
    assert dropped is False


def test_inline_semicolon_literal_assignment_resolves():
    cmd = (
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "p=Path('src/agent_layer/application/brand_extraction.py'); "
        "s=p.read_text(encoding='utf-8')\n"
        "s=s.replace('a','b')\n"
        "p.write_text(s, encoding='utf-8')\n"
        "PY\n"
        ".venv/bin/python -m ruff check src/agent_layer\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ['src/agent_layer/application/brand_extraction.py']
    assert dropped is False


def test_inline_semicolon_chain_assignment_resolves():
    cmd = (
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "p=Path('src/a.py'); q=p; q.write_text('x')\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ['src/a.py']
    assert dropped is False


def test_inline_semicolon_inside_string_does_not_break_resolution():
    cmd = (
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "p=Path('src/a.py'); s=p.read_text(); "
        "s=s.replace('a;b','c'); p.write_text(s)\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == ['src/a.py']
    assert dropped is False


def test_inline_semicolon_dynamic_assignment_stays_unresolved():
    cmd = (
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "p=Path('src')/name; p.write_text('x')\n"
        "PY\n"
    )
    targets, dropped = extract_bash_targets_ex(cmd)
    assert targets == []
    assert dropped is True
