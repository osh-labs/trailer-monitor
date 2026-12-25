#!/usr/bin/env python3
"""Block secrets and sensitive details from reaching this public repository.

Standard library only. Findings are redacted; the value is never printed.

  secret_guard.py staged          scan staged changes (pre-commit)
  secret_guard.py message FILE    scan a commit message (commit-msg)
  secret_guard.py push REMOTE     scan commits being pushed (pre-push, refs on stdin)
  secret_guard.py all             scan all tracked files
  secret_guard.py claude-hook     Claude Code PreToolUse hook (JSON on stdin)

Exit codes: 0 clean, 1 blocked, 2 blocked (Claude hook).
"""
import fnmatch
import ipaddress
import json
import os
import re
import subprocess
import sys

ALLOW_MARK = "secret-guard: allow"  # Needs the user's approval; see CLAUDE.md.

TOKENS = [
    ("private key", r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY"),
    ("AWS access key ID", r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    ("GitHub token", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    ("Anthropic or OpenAI-style key", r"\bsk-[A-Za-z0-9_-]{20,}"),
    ("Slack token", r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}"),
    ("Google API key", r"\bAIza[A-Za-z0-9_-]{35}"),
    ("JSON web token", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"),
]
TOKENS = [(name, re.compile(rx)) for name, rx in TOKENS]

URL_CREDS = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@\"'<>]*:([^\s/@\"'<>]+)@", re.I)
WIFI_BEGIN = re.compile(r"\bWiFi(?:Multi)?\.(?:begin|addAP|softAP)\s*\(\s*[^,()]+,\s*\"([^\"]+)\"", re.I)
MQTT_CLI = re.compile(r"\bmosquitto_(?:pub|sub|passwd)\b.*?\s(?:-P|--pw|-b\s+\S+\s+\S+)\s+[\"']?([^\s\"']+)")

SECRET_NAME = (r"(?:[A-Za-z0-9]+[_.-])*?[A-Za-z0-9]*"
               r"(?:password|passwd|passphrase|pwd|psk|secret|token|api[_-]?key|private[_-]?key"
               r"|access[_-]?key|credential|(?<![A-Za-z])pass(?![A-Za-z]))[A-Za-z0-9_.-]*")
QUOTED = re.compile(r"\b(?:" + SECRET_NAME + r")[\"']?(?:\s*\[\s*\d*\s*\])?\s*(?:=|:|,|\s)\s*"
                    r"(?:[A-Z]+\()?([\"'])((?:(?!\1).)+)\1", re.I)
UNQUOTED = re.compile(r"^\s*(?:export\s+|-\s+)?(?:" + SECRET_NAME + r")\s*[=:]\s*([^\s\"'#]+)", re.I)
CONFIG_FILES = ("*.env*", "*.ini", "*.y*ml", "*.toml", "*.conf", "*.cfg", "*.properties", "*.txt", "*.csv", "*.md")

PLACEHOLDER = re.compile(
    r"^(?:YOUR[_ -].*|<.*>|\$\{.*\}|\$[A-Za-z_]\w*|\{\{.*\}\}|EXAMPLE[_-].*|x{3,}|\*{3,}|\.{3}"
    r"|REDACTED|PLACEHOLDER|null|none|true|false)$", re.I)

IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\d)")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")
EMAIL_OK = re.compile(r"^(?:no-?reply@.*|git@.*|.*@(?:.*\.)?example\.(?:com|org|net)|.*@users\.noreply\.github\.com)$", re.I)
SIM_ID = re.compile(r"\b(?:IMEI|ICCID|IMSI)\b\D{0,12}\d{14,20}\b|\b89\d{17,18}\b", re.I)

BLOCKED_FILES = [".env", ".env.*", "secrets.*", "*_secrets.*", "*.key", "*.p12", "*.pfx",
                 "id_rsa", "id_ed25519", "id_ecdsa",
                 # Compiled firmware embeds WiFi and MQTT credentials.
                 "*.bin", "*.elf", "*.uf2"]
TEMPLATES = ("*.example", "*.template", "*.example.*")


def scan_line(line, path=""):
    """Return the kinds of sensitive content found in one line."""
    if ALLOW_MARK in line:
        return []
    found = [name for name, rx in TOKENS if rx.search(line)]
    values = [("URL credentials", m[1]) for m in URL_CREDS.finditer(line)]
    values += [("WiFi password", m[1]) for m in WIFI_BEGIN.finditer(line)]
    values += [("MQTT password", m[1]) for m in MQTT_CLI.finditer(line)]
    values += [("hardcoded credential", m[2]) for m in QUOTED.finditer(line)]
    base = os.path.basename(path).lower()
    if any(fnmatch.fnmatch(base, p) for p in CONFIG_FILES):
        values += [("hardcoded credential", m[1]) for m in UNQUOTED.finditer(line)]
    found += [kind for kind, value in values if not PLACEHOLDER.match(value.strip())]
    for m in IPV4.finditer(line):
        try:
            if ipaddress.ip_address(m[0]).is_global:
                found.append("public IP address")
        except ValueError:
            pass
    found += ["email address" for m in EMAIL.finditer(line) if not EMAIL_OK.match(m[0])]
    if SIM_ID.search(line):
        found.append("SIM or modem identifier")
    return sorted(set(found))


def scan_text(text, where, path=""):
    return [(f"{where}:{n}", kind)
            for n, line in enumerate(text.splitlines(), 1) for kind in scan_line(line, path)]


def scan_path(path):
    base = os.path.basename(path).lower()
    if any(fnmatch.fnmatch(base, p) for p in TEMPLATES):
        return []
    return [(path, "file type that must not be committed")] if any(
        fnmatch.fnmatch(base, p) for p in BLOCKED_FILES) else []


def git(*args):
    out = subprocess.run(["git", "-c", "core.quotepath=off", *args], capture_output=True, check=True)
    return out.stdout.decode("utf-8", "replace")


DIFF = ["--unified=0", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
        "--diff-filter=ACMRT", "--src-prefix=a/", "--dst-prefix=b/"]


def scan_diff(diff, prefix=""):
    """Scan added lines. Hunk sizes are tracked so content cannot pose as a header."""
    found, path, line_no, old, new = [], "", 0, 0, 0
    for line in diff.split("\n"):
        if old > 0 or new > 0:
            if line.startswith("+"):
                found += [(f"{prefix}{path}:{line_no}", k) for k in scan_line(line[1:], path)]
                line_no, new = line_no + 1, new - 1
            elif line.startswith("-"):
                old -= 1
            continue
        hunk = re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if hunk:
            old, line_no, new = int(hunk[1] or 1), int(hunk[2]), int(hunk[3] or 1)
        elif line.startswith("+++ "):
            path = line[4:].rstrip("\t").strip('"').removeprefix("b/")
    return found


def scan_staged():
    names = git("diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=ACMRT").split("\0")
    return [f for n in names if n for f in scan_path(n)] + scan_diff(git("diff", "--cached", *DIFF))


def scan_commit(sha):
    tag = f"{sha[:9]} "
    found = scan_text(git("show", "-s", "--format=%B", sha), tag + "commit message")
    names = git("diff-tree", "-r", "-m", "--root", "--no-commit-id", "--name-only", "-z",
                "--no-renames", "--diff-filter=ACMRT", sha).split("\0")
    found += [(tag + p, k) for n in sorted(set(names)) if n for p, k in scan_path(n)]
    return found + scan_diff(git("diff-tree", "-r", "-m", "-p", "--root", "--no-commit-id", *DIFF, sha), tag)


def scan_push(remote, refs):
    commits = []
    for ref in refs.splitlines():
        sha = ref.split()[1]
        if set(sha) != {"0"}:  # All zeros means a branch deletion.
            commits += git("rev-list", sha, "--not", f"--remotes={remote}").split()
    return [f for sha in dict.fromkeys(commits) for f in scan_commit(sha)]


def scan_all():
    found = []
    for name in filter(None, git("ls-files", "-z").split("\0")):
        found += scan_path(name)
        if os.path.isfile(name):
            with open(name, encoding="utf-8", errors="replace") as fh:
                found += scan_text(fh.read(), name, name)
    return found


def report(found):
    if not found:
        return 0
    print("SECRET GUARD: BLOCKED. This repository is public.", file=sys.stderr)
    for where, kind in dict.fromkeys(found):
        print(f"  {where}  {kind}", file=sys.stderr)
    print("Remove the content and retry. If it was already committed, tell the user: it must come out of\n"
          "history, and a real secret must be revoked. Do not bypass this check without the user's approval.",
          file=sys.stderr)
    return 1


def check_command(command):
    """Return a reason to deny a shell command, or None."""
    bare = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", command, flags=re.S)
    if not re.search(r"\b(?:git|gh)\b", bare):
        return None
    if re.search(r"\bgit\b[^|;&\n]*\s--no-ve\w*", bare) or \
            re.search(r"\bgit\b[^|;&\n]*\bcommit\b[^|;&\n]*\s-[A-Za-z]*n", bare):
        return "it skips the git hooks (--no-verify)"
    if re.search(r"core\.hookspath", command, re.I) and \
            not re.search(r"git config (?:--local )?core\.hooksPath \.githooks\s*(?:$|[;&|\n])", command):
        return "it changes core.hooksPath, which would disable the git hooks"
    kinds = sorted({k for line in command.splitlines() for k in scan_line(line)})
    if kinds:
        return "the command contains: " + ", ".join(kinds)
    return None


def claude_hook():
    data = json.load(sys.stdin)
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or "."
    # Git does not enable repository hooks on clone, so enable them here.
    subprocess.run(["git", "-C", root, "config", "core.hooksPath", ".githooks"], check=True)
    reason = check_command(data.get("tool_input", {}).get("command", ""))
    if reason:
        print(f"SECRET GUARD: command blocked because {reason}. This repository is public. "
              "Do not work around this; ask the user.", file=sys.stderr)
        return 2
    return 0


def main(argv):
    mode = argv[1] if len(argv) > 1 else ""
    if mode == "claude-hook":
        try:
            return claude_hook()
        except Exception as err:  # Fail closed: only exit code 2 blocks the tool call.
            print(f"SECRET GUARD: hook error ({type(err).__name__}); blocking.", file=sys.stderr)
            return 2
    if mode == "staged":
        return report(scan_staged())
    if mode == "message":
        with open(argv[2], encoding="utf-8", errors="replace") as fh:
            return report(scan_text(fh.read(), "commit message"))
    if mode == "push":
        return report(scan_push(argv[2], sys.stdin.read()))
    if mode == "all":
        return report(scan_all())
    print(__doc__, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
