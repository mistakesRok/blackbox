"""
================================================================================
  BLACKBOX: Hash-Chained Agent Flight Data Recorder
================================================================================
Architecture:
  Single ledger file (blackbox.json) with an incident index and reports:

  ┌──────────────────────────────────────────────────────────────┐
  │  "index": [ ... ]                                            │
  │  - Placed FIRST in the file.                                 │
  │  - Lightweight metadata container (ID, date, title, tags).   │
  │  - Used by agents for compact keyword search.                │
  ├──────────────────────────────────────────────────────────────┤
  │  "reports": [ ... ]                                          │
  │  - Placed SECOND in the file.                                │
  │  - Full incident reports with decision pivots & traces.      │
  │  - Cryptographically chained via SHA-256 (prev_hash -> hash).│
  │  - Incident index entries link to their report blocks.       │
  └──────────────────────────────────────────────────────────────┘

Clean sessions appear only in the index's non_problematic section.
================================================================================
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(BASE_DIR) if os.path.basename(BASE_DIR).lower() == "scripts" else BASE_DIR


def _default_ledger_file():
    """Choose writable storage without putting private evidence in the plugin bundle."""
    explicit_file = os.environ.get("BLACKBOX_LEDGER")
    if explicit_file:
        return os.path.abspath(os.path.expanduser(explicit_file))

    explicit_dir = os.environ.get("BLACKBOX_DATA_DIR") or os.environ.get("PLUGIN_DATA")
    if explicit_dir:
        return os.path.join(os.path.abspath(os.path.expanduser(explicit_dir)), "blackbox.json")

    normalized = BASE_DIR.replace("\\", "/").lower()
    installed_plugin = "/.gemini/config/plugins/" in normalized
    if installed_plugin:
        return os.path.join(os.path.expanduser("~"), ".local", "share", "blackbox", "blackbox.json")

    # A source checkout remains self-contained and keeps the historical behavior.
    return os.path.join(SKILL_DIR, "blackbox.json")


LEDGER_FILE = _default_ledger_file()

APP_DIR = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli")
DB_PATH = os.path.join(APP_DIR, "conversation_summaries.db")
BRAIN_DIR = os.path.join(APP_DIR, "brain")

# Event taxonomy classification
MACHINERY_TYPES = {
    "GENERIC", "TOOL_CALL", "TOOL_RESULT", "TOOL_OUTPUT", "OUTPUT", "EXECUTION",
    "RUN_COMMAND", "VIEW_FILE", "LIST_DIRECTORY", "CODE_ACTION"
}
READ_ONLY_TOOLS = {
    "read_file", "view_file", "grep_search", "find_by_name", "list_dir", "search_web"
}
FILE_PATH_KEYS = ("Path", "path", "file_path", "filePath", "TargetFile", "AbsolutePath")
FILE_TOOL_NAMES = {
    "read_file", "edit_file", "write_file", "write_to_file",
    "replace_file_content", "multi_replace_file_content", "view_file"
}

LARGE_PROMPT_THRESHOLD = 350

EXIT_CODE_REGEX = re.compile(r'exited with code\s+([0-9]+)', re.IGNORECASE)
UUID_PREFIX_REGEX = re.compile(r'[0-9a-f]{8}-[0-9a-f\-]{27}/', re.IGNORECASE)
BG_START_REGEX = re.compile(
    r'^Created At:[^\n]*\r?\nTool is running as a background task with task id:\s*([^\s\n]+)',
    re.IGNORECASE,
)
BG_FINISH_REGEX = re.compile(
    r'Task id "([^"]+)" finished with result:\s*(.*?)(?:</SYSTEM_MESSAGE>|\Z)',
    re.DOTALL | re.IGNORECASE
)
SCRIPT_FILE_REGEX = re.compile(
    r'(?:^|[\s"\'\\/])([a-zA-Z0-9_\-]+(?:\.[a-zA-Z0-9_\-]+)*\.(?:py|ps1|sh|bat|cmd))\b'
)
TECH_3LETTER = {
    "acm", "agy", "cli", "cpu", "dsp", "gpu", "gui",
    "ide", "log", "ram", "rbf", "wsl", "xtu", "zip",
}
NONZERO_MASKED_ERROR_REGEX = re.compile(
    r'(?m)(?:^[^\s:|][^:\n]{0,60}:\s*[^\n]*\r?\n\s*Line\s*\|\s*\r?\n\s*\d+\s*\||'
    r'^(?:STDERR:\s*)?At (?:line:\d+|\S+\.ps1:\d+) char:\d+\r?\n\s*\+|'
    r'^Exception:\s+[^\n]+\r?\nStack:\s+at\s|'
    r'^Error:\s+(?:org\.freedesktop\.DBus\.Error\.|HTTP Error \d+:)|'
    r'^Traceback \(most recent call last\):)'
)
ERROR_INDICATOR_REGEX = re.compile(
    r'(?i)(?:^file ".*", line \d+|traceback|\berror\b|err!|exception|cannot |missing |not recognized|not found|not allowed|denied|failed|unterminated|unexpected |unrecognized |invalid |^[a-z0-9_.-]+\s*:\s)'
)
USER_REQ_REGEX = re.compile(r'<USER_REQUEST>(.*?)</USER_REQUEST>', re.DOTALL)
ADD_META_REGEX = re.compile(r'<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>', re.DOTALL)
USER_SET_REGEX = re.compile(r'<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>', re.DOTALL)
USER_REBUKE_REGEX = re.compile(
    r"(?i)(?:"
    r"\b(?:what\s+(?:the\s+(?:fuck|hell)\s+)?(?:are\s+you|you\s+are|were\s+you)|wtf\s+(?:r|are)\s+(?:u|you))\s+(?:doing|talking\s+about|looking\s+at)\b"
    r"|\bwhy\s+(?:the\s+(?:fuck|hell)\s+)?(?:are|aren't|do|did|didn't|don't|would)\s+you\s+(?:reading|re-reading|looking\s+at|looking\s+through|mentioning|suggesting|telling\s+me|finished|waste\s+time|still\s+have|have\s+to\s+look|even\s+touch|even\s+look|even\s+leave|even\s+mention|just\s+answer|just\s+use|just\s+look|just\s+offer|doing\s+that|do\s+that|install\s+that|put|putting|ask|remove|actually\s+test|keep\s+[a-z]+ing)\b"
    r"|\bwhy\s+even\s+mention\s+shit\b"
    r"|\bnot\s+what\s+i\s+asked\b"
    r"|\bi\s+never\s+asked\s+for\s+that\b"
    r"|\bnobody\s+asked\s+you\s+to\s+keep\b"
    r"|\bi\s+asked\s+you\s+a\s+simple\s+question\b"
    r"|\bstop\s+(?:doing\s+shit|quitting\s+the\s+task)\b"
    r"|\bquit\s+(?:being\s+so\s+fucking|wasting\s+my\s+fucking\s+time)\b"
    r"|\byou\s+keep\s+missing\s+the\s+plot\b"
    r"|\bjust\s+do\s+the\s+obvious\b"
    r"|\byou(?:'re|\s+are)\s+(?:a\s+|so\s+|being\s+(?:so|way\s+too)\s+)?(?:fucking\s+)?(?:idiot|stupid|dumb|retard\w*|forensic)\b"
    r"|\byou\s+didn't\s+launch\s+shit\b"
    r"|\byou(?:'ve|\s+have)\s+(?:broken\s+it|been\s+fucking\s+up)\b"
    r"|\byou\s+literally\s+just\s+made\s+them\s+worse\b"
    r"|\bundo\s+everything\s+you\s+just\s+did\b"
    r"|\bwhat\s+the\s+fuck\s+(?:you\s+just\s+did|is\s+going\s+on)\b"
    r"|\bwhat\s+do\s+you\s+think\s+the\s+fucking\b"
    r"|\bstill\s+(?:fucking\s+broke|no\s+fucking\s+filtering)\b"
    r"|\byou(?:'re|\s+are)\s+doing\s+all\s+this\s+bullshit\b"
    r"|\b(?:r\s+u\s+fucking\s+serios|undermining\s+my\s+directive|blame\s+me\s+for\s+your\s+mistakes)\b"
    r"|\byou\s+fucked\s+up\b"
    r"|\bholy\s+fuck\s+rever[ty]\s+that\b"
    r"|\bfuck\s+nme\b.*\bfinal\s+outcome\b"
    r"|\bneed\s+to\s+look\s+deeper\s+than\s+that\b"
    r"|\bgood\s+fucking\s+job\b"
    r"|\byou\s+still\s+have\s+\d+\s+words\s+bro\.\s*wtf\b"
    r"|\bplease\s+fucking\s+clean\s+up\s+your\b"
    r"|\bmcp\s+fuck\b"
    r"|\bremove\s+the\s+fuckibgprefaces\b"
    r"|\balphabertize\s+fuck\s+jesus\b"
    r"|\bno\s+dude\.\s*fuck\.\s*let\s+me\s+see\s+it\b"
    r"|\bdude\s+that\s+is\s+google\s+chrome!"
    r"|\bjesus\s+christ\s+just\s+webs\s+erach\b"
    r"|\bsearch\s+that\s+jesus\s+christ\b"
    r"|\bsearch\s+the\s+fucking\s+transcript\s+of\s+this\s+session\s+u\s+fool\b"
    r"|\bhow\s+fucking\s+hard\s+oiis\s+it\s+to\s+get\s+a\s+decent\b"
    r"|\bbruh\s+just\s+link\s+to\s+gemini\.md\s+wtf\b"
    r"|\bfire\s+all\s+you\s+assistants\s+on\s+some\s+bullshit\b"
    r"|\A\s*stop[.!]?\s*\Z"
    r")"
)

STOP_WORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of", "with",
    "is", "it", "that", "this", "by", "from", "as", "be", "was", "are", "have", "has",
    "can", "you", "my", "i", "do", "we", "not", "so", "if", "what", "how", "all", "then",
    "our", "me", "there", "when", "into", "just", "will", "would", "should", "could",
    "don", "doesn", "didn", "shouldn", "wouldn", "couldn", "wasn", "weren", "isn", "aren",
    "hasn", "haven", "won", "where", "your", "who", "whom", "whose", "which", "why",
    "while", "about", "after", "before", "because", "been", "being", "between", "both",
    "during", "each", "even", "further", "more", "most", "other", "over", "same", "some",
    "such", "than", "their", "them", "these", "they", "those", "through", "under", "until",
    "very", "only", "still", "something", "anything", "everything", "nothing", "already",
    "actually", "literally", "completely", "session", "sessions",
    "called", "asked", "told", "said", "trying", "tried", "going", "doing",
    "thing", "things", "work", "working", "worked",
    "approved", "critique", "exactly", "explain", "manual", "operation", "perform",
    "execute", "report", "wait", "completion", "never", "modify", "input", "roots",
    "unable", "understand", "within", "thought", "refer", "plain", "might", "happens",
    "finish", "start", "stuff", "hello", "users", "devin", "local", "appdata", "downloads",
    "does", "did", "done", "think", "mean", "means", "meant", "iasked", "able",
    "relay", "sorry", "whether", "return", "concise", "evidence", "recommendation",
    "advisory", "review",
    "run_command", "read_file", "edit_file", "write_file", "list_dir", "find_by_name",
    "grep_search", "view_file", "search_web", "command_status", "send_command_input",
    "read_terminal", "multi_replace_file_content", "replace_file_content", "task_boundary",
    "yes", "no", "ok", "okay", "please", "thanks", "thank", "here", "let", "need",
    "want", "make", "sure", "like", "know", "look", "see", "use", "using", "used",
    "one", "two", "also", "get", "set", "new", "now", "well", "good", "right", "way"
}


def compact_text(text, max_len=300):
    if not text:
        return ""
    t = re.sub(
        r"This request was blocked by Gemini's filters\..*?(?:policies here\]\([^)]+\)\.|policies here\.)",
        "[Blocked by Gemini safety filter]",
        text,
        flags=re.DOTALL,
    )
    t = re.sub(r'\[([^\]]+)\]\((?:file|https?|mailto|conversation):[^)]+\)', r'\1', t)
    t = re.sub(r'```[a-zA-Z0-9_-]*', '', t)
    t = re.sub(r'^\s*\*\*[^*\n]+\*\*\s*\r?\n+', '', t)
    t = re.sub(r'(?m)^\s*---+\s*$', ' ', t)
    t = re.sub(r'(?m)^\s*#{1,6}\s*', '', t)
    t = t.replace('**', '')
    t = re.sub(r'\s+', ' ', t).strip()
    t = re.sub(r'\{\s+"', '{"', t)
    t = re.sub(r'",\s+"', '","', t)
    t = re.sub(r'":\s+', '":', t)
    t = re.sub(r'\s+\}', '}', t)
    return t[:max_len] + ("…" if len(t) > max_len else "")


def clean_user_text(text):
    m = USER_REQ_REGEX.search(text)
    if m:
        cleaned = m.group(1).strip()
    else:
        text = ADD_META_REGEX.sub('', text)
        text = USER_SET_REGEX.sub('', text)
        cleaned = text.strip()
    cleaned = re.sub(
        r'"?[A-Za-z]:\\Users\\[^"\n]*\\Screenshots\\(Screenshot[^"\n\\]+)"?',
        r'[\1]',
        cleaned,
    )
    return cleaned


def extract_file_basename(raw_val, filter_noise=True):
    """Normalize a serialized path argument and return its basename."""
    p_val = raw_val.strip().strip('"').strip("'").replace("\\\\", "\\")
    base = os.path.basename(p_val)
    if not base:
        return ""
    p_norm = p_val.replace("\\", "/").lower()
    base_l = base.lower()
    if filter_noise and (
        ".system_generated" in p_norm
        or ".user_uploaded" in p_norm
        or ".gemini/antigravity-cli/builtin" in p_norm
        or ".gemini/antigravity/builtin" in p_norm
        or ".gemini/config/skills" in p_norm
        or ".agents/skills" in p_norm
        or "/builtin/skills/" in p_norm
        or "/config/skills/" in p_norm
        or "/config/plugins/" in p_norm
        or "/mcp/" in p_norm
        or "/annotations/" in p_norm
        or "/scratch/" in p_norm
        or base.startswith("media_")
        or base_l.startswith("screenshot ")
        or (re.search(r'(?:screenshot|img[\s_-])', base_l) and base_l.endswith((".png", ".jpg", ".jpeg", ".webp")))
        or base_l == ".bash_history"
    ):
        return ""
    return base


def clean_tool_invocation(tool_name, args):
    summary = str(args.get("toolSummary", "")).strip().strip('"')
    if summary:
        return f"{tool_name}: {summary}"
    if tool_name == "run_command":
        cmd = args.get("CommandLine", "").strip()
        first_line = cmd.splitlines()[0] if cmd.splitlines() else "command"
        if len(first_line) > 80:
            first_line = first_line[:80] + "..."
        return f"run_command: {first_line}"
    if tool_name in FILE_TOOL_NAMES:
        for p_key in FILE_PATH_KEYS:
            if p_key in args and isinstance(args[p_key], str):
                base = extract_file_basename(args[p_key], filter_noise=False)
                if base:
                    return f"{tool_name}: {base}"
        return f"{tool_name}: file"
    if tool_name == "search_web":
        return f"search_web: {args.get('query', '')[:80]}"

    pairs = ", ".join(
        f"{k}={UUID_PREFIX_REGEX.sub('', str(v))}"
        for k, v in args.items()
        if isinstance(v, (str, int, float, bool))
    )
    arg_str = pairs if pairs else str(args)
    return f"{tool_name}: {arg_str[:80]}"


def sanitize_error_trace(lines):
    filtered = []
    seen = set()
    seen_loc = False
    for line in lines:
        l = line.strip()
        if not l:
            continue
        if l.startswith((
            "Created At:", "Completed At:", "Command exited with code", "The command exited with code",
            "The tool's output was truncated due to being too long.",
            "Here is a preview with the middle of the output truncated:",
            "<truncated ",
        )):
            continue
        if (
            l in ("Command output:", "Output:", "Stdout:", "Stderr:", "Log output:", "No output from the command.")
            or re.match(r'^(?:Terminal ID:|Task:|Status:|Log:\s*(?:file:///|[A-Za-z]:\\|/)|Last progress:)\s*\S+', l)
        ):
            continue
        if l.startswith(("+ CategoryInfo", "+ FullyQualifiedErrorId")):
            continue
        l = re.sub(r'^(?:STDOUT:\s*)?STDERR:\s*', '', l).strip()
        l = re.sub(r'^npm ERR!\s*(?:prepareGitDep\s*)?', '', l).strip()
        if not l or l.startswith(("npm WARN", "npm notice", "> ")) or re.fullmatch(r'\d+>', l):
            continue
        # Strip visual terminal underlines (tildes, carets, PowerShell 7 pipe-underlines, and ASCII pointers)
        if re.match(r'^[+~^ -]+$', l) or re.match(r'^\+\s*[~^]+', l) or re.match(r'^Line\s*\|\s*$', l) or re.match(r'^\|\s*[~^]+(?:\s+[~^]+)*\s*$', l):
            continue
        if l.startswith("Encountered error in step execution: "):
            l = l[len("Encountered error in step execution: "):].strip()
        elif l.startswith("Error invalid tool call: "):
            l = l[len("Error invalid tool call: "):].strip()
        l = UUID_PREFIX_REGEX.sub('', l)
        is_loc = l.startswith("At line:") or re.match(r'^At \S+\.ps1:\d+ char:\d+$', l) or (l.startswith("File ") and ", line " in l)
        if is_loc:
            if seen_loc:
                continue
            seen_loc = True
        if l in seen:
            continue
        seen.add(l)
        filtered.append(l)

    if len(filtered) > 5:
        for i, l in enumerate(filtered):
            if ERROR_INDICATOR_REGEX.search(l):
                filtered = filtered[i:]
                break
    if len(filtered) > 5:
        filtered = [filtered[0]] + filtered[-4:]
    return "\n".join(filtered[:5])


def extract_root_cause(trace):
    lines = [l.strip() for l in trace.splitlines() if l.strip()]
    for l in reversed(lines):
        if not l.startswith(("+", "At line:", "File ", "^")):
            return l
    return lines[-1] if lines else trace


def _extract_partial_error_lines(lines):
    """Isolate the embedded PowerShell/Python error block from normal stdout in exit-0 partial failures."""
    ps_cmd_re = re.compile(r'^[^\s:|][^:\n]{0,60}:(?:\s|$)')
    ps_line_re = re.compile(r'^Line\s*\|')
    ps_body_re = re.compile(r'^(?:Line\s*\||\d+\s*\||\|.*|At line:|\+\s*)')
    ps51_loc_re = re.compile(r'^(?:STDERR:\s*)?At (?:line:\d+|\S+\.ps1:\d+) char:\d+$')
    ps51_skip_prev_re = re.compile(
        r'^(?:Created At:|Completed At:|Command exited with code|The command exited with code|'
        r'Command output:|Output:|Stdout:|Stderr:|Log output:|Task:|Status:|Log:|'
        r'Tool is running as a background task|The tool\'s output was truncated|Here is a preview|'
        r'<truncated |===|\[OK\]|Found process:|\{|\}|\[|\]|"[^"]+"\s*:)'
    )
    ps51_indices = [idx_l for idx_l, l in enumerate(lines) if ps51_loc_re.match(l.strip())]
    for i, line in enumerate(lines):
        s = line.strip()
        if ps_cmd_re.match(s) and i + 1 < len(lines) and ps_line_re.match(lines[i + 1].strip()):
            block = [line]
            for nxt in lines[i + 1:]:
                ns = nxt.strip()
                if not ns or ps_body_re.match(ns):
                    block.append(nxt)
                else:
                    break
            return block
        if ps51_loc_re.match(s):
            header_lines = []
            hit_trunc = False
            for back in range(i - 1, max(-1, i - 15), -1):
                bs = lines[back].strip()
                if bs.startswith("<truncated "):
                    hit_trunc = True
                    break
                if not bs or ps51_skip_prev_re.match(bs) or bs.startswith("+"):
                    break
                header_lines.insert(0, lines[back])
            if hit_trunc and i != ps51_indices[-1]:
                continue
            block = header_lines + [line]
            for nxt in lines[i + 1:]:
                ns = nxt.strip()
                if not ns or ns.startswith("+") or ps51_loc_re.match(ns) or "expected" in ns.lower() or "unrecognized" in ns.lower():
                    block.append(nxt)
                else:
                    break
            return block
        if s.startswith("Exception: ") and i + 1 < len(lines) and lines[i + 1].strip().startswith("Stack: at "):
            return [line, lines[i + 1]]
        if re.match(r'^Error:\s+(?:org\.freedesktop\.DBus\.Error\.|HTTP Error \d+:)', s):
            block = [line]
            if i + 1 < len(lines) and not lines[i + 1].strip().startswith("==="):
                block.append(lines[i + 1])
            return block
        if s.startswith("Traceback (most recent call last):"):
            block = [line]
            for nxt in lines[i + 1:]:
                ns = nxt.strip()
                block.append(nxt)
                if re.match(r'^[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)\b', ns):
                    break
            return block
    return lines


def _is_benign_probe_trace(trace):
    """Return True when a low non-zero exit trace contains only clean probe output and no errors."""
    trace_lines = [tl.strip() for tl in trace.splitlines() if tl.strip()]
    if not trace_lines:
        return True
    if len(trace_lines) == 1:
        tl = trace_lines[0]
        if (tl.startswith("===") and tl.endswith("===")) or re.match(r'^(?:UID\s+PID|PID\s+PPID|Name\s+Length)\b', tl):
            return True
    return all(
        tl.startswith(("/", "TERM:", "●", "○", "drwxr", "-rw", "lrwx", "srw-", "total ", "<truncated"))
        or re.match(r'^(?:\d+:|Mem peak:|CPU:|[A-Z][a-z]{2}\s+\d+\s+\d{2}:\d{2}:\d{2}\s|\s*\d+\s+\S)', tl)
        for tl in trace_lines
    )


def summarize_tool_output(tool_name, content_str, step_status=""):
    if not content_str:
        return None
    lower_content = content_str.lower()
    is_read_only = (
        tool_name in READ_ONLY_TOOLS
        or "File Path:" in content_str
        or "Showing lines" in content_str
        or "Partial read (lines " in content_str
    )
    exit_match = None if is_read_only else EXIT_CODE_REGEX.search(content_str)
    exit_code = int(exit_match.group(1)) if exit_match else 0

    if "tool is running as a background task" in lower_content and exit_code == 0:
        return None
    if "task is not running (status: done)" in lower_content and step_status != "ERROR":
        return None

    partial_failure = False
    task_log_error = False
    if is_read_only:
        has_err = step_status in ("ERROR", "INVALID")
    elif exit_match is not None:
        if exit_code == 0:
            if NONZERO_MASKED_ERROR_REGEX.search(content_str):
                has_err = True
                partial_failure = True
            else:
                return None
        else:
            has_err = True
    else:
        if NONZERO_MASKED_ERROR_REGEX.search(content_str):
            has_err = True
            partial_failure = True
            task_log_error = "log output:" in lower_content
        else:
            has_err = step_status in ("ERROR", "INVALID") or any(err in lower_content for err in (
                "traceback (most recent call last)",
                "syntaxerror:",
                "command not found",
                "failed to execute",
                "fatal error",
                "interactive authentication is required",
                "access is denied",
                "permission denied",
            ))

    if not has_err:
        return None

    raw_lines = content_str.strip().splitlines()
    err_lines = _extract_partial_error_lines(raw_lines) if partial_failure else raw_lines
    trace = sanitize_error_trace(err_lines)
    if (
        not partial_failure
        and exit_match is not None
        and exit_code in (1, 2, 3, 4)
        and not ERROR_INDICATOR_REGEX.search(content_str)
        and _is_benign_probe_trace(trace)
    ):
        return None

    root = extract_root_cause(trace)
    if task_log_error:
        summary = "[ERROR: task log]"
    elif partial_failure:
        summary = "[ERROR: partial failure (exit 0)]"
    elif step_status == "INVALID":
        summary = "[ERROR: invalid tool call]"
    elif exit_match is not None:
        summary = f"[ERROR: exit {exit_code}]"
    else:
        summary = "[ERROR]"
    return {
        "trace": trace,
        "root_cause": root,
        "summary": summary
    }


def _strip_meta_lines(text):
    lines = []
    for line in text.splitlines():
        l = line.strip()
        if not l or l.startswith((
            "Created At:", "Completed At:", "Command exited with code", "The command exited with code",
            "The tool's output was truncated due to being too long.",
            "Here is a preview with the middle of the output truncated:",
            "<truncated ",
        )):
            continue
        if (
            l in ("Command output:", "Output:", "Stdout:", "Stderr:", "Log output:", "No output from the command.")
            or re.match(r'^(?:Terminal ID:|Task:|Status:|Log:\s*(?:file:///|[A-Za-z]:\\|/)|Last progress:)\s*\S+', l)
        ):
            continue
        lines.append(l)
    return "\n".join(lines)


def get_session_meta(session_id):
    meta = {
        "title": "(Untitled Session)",
        "date": "",
        "workspace": ""
    }
    if os.path.exists(DB_PATH):
        try:
            conn = sqlite3.connect(DB_PATH)
            cur = conn.cursor()
            row = cur.execute(
                "SELECT title, last_modified_time, workspace_uris FROM conversation_summaries WHERE conversation_id = ?",
                (session_id,)
            ).fetchone()
            conn.close()
            if row:
                t, mtime, ws = row
                meta["title"] = t or "(Untitled Session)"
                meta["date"] = mtime[:10] if mtime else ""
                if ws:
                    try:
                        arr = json.loads(ws)
                        if arr and isinstance(arr, list):
                            meta["workspace"] = os.path.basename(arr[0].rstrip("/"))
                    except (json.JSONDecodeError, TypeError):
                        meta["workspace"] = ""
        except sqlite3.Error:
            pass
    return meta


def extract_semantic_tags(user_requests, files_touched, tool_invocations, session_id="", meta_title=""):
    title_boost = f"{meta_title} {meta_title}" if meta_title and meta_title != "(Untitled Session)" else ""
    clean_corpus = (" ".join(user_requests) + " " + title_boost + " " + " ".join(files_touched)).lower()
    clean_corpus = re.sub(r'(?i)(?:[a-z]:\\users\\[^\\\s]+|/home/[^/\s]+|appdata\\(?:local|roaming))', ' ', clean_corpus)
    clean_corpus = re.sub(r"(?i)\b(?:never|do\s+not|don't)\s+(?:modify\s+or\s+)?delete\b", " ", clean_corpus)
    full_corpus = clean_corpus + " " + " ".join(tool_invocations).lower()
    full_corpus = re.sub(r"(?i)\b(?:never|do\s+not|don't)\s+(?:modify\s+or\s+)?delete\b", " ", full_corpus)
    stripped_corpus = re.sub(r"['’][a-z]+", "", clean_corpus)
    raw_tokens = re.findall(r'[a-zA-Z0-9_\-\.]+', stripped_corpus)
    sid_parts = {p for p in session_id.lower().split("-") if len(p) >= 4} if session_id else set()
    file_stems = {re.sub(r'\.[^.]+$', '', f.lower()) for f in files_touched}

    filtered = []
    filtered_non_file = []
    for t in raw_tokens:
        t = t.strip("._-")
        t = re.sub(r'\.(?:py|ps1|sh|bat|cmd|md|txt|json|jsonl|yaml|yml|toml|ini|conf|sql|db|rbf|zip|exe|png|jpg)$', '', t)
        if "." in t and not re.fullmatch(r'(?:[a-z]+\d+\.\d+|\d+\.\d+[a-z0-9]*)', t):
            continue
        if (len(t) < 4 and t not in TECH_3LETTER) or len(t) > 28 or t in STOP_WORDS or t in sid_parts:
            continue
        if re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', t):
            continue
        if re.fullmatch(r'[0-9a-f\-]{6,}', t) and any(c.isdigit() for c in t):
            continue
        filtered.append(t)
        if t not in file_stems:
            filtered_non_file.append(t)

    freq = Counter(filtered_non_file if len(filtered_non_file) >= 2 else filtered)

    tech_keywords = set()
    indicators = (
        "powershell", "python", "sqlite", "tui", "bom", "utf-8", "terminal", "mcp",
        "devtools", "chrome", "chromium", "git", "github", "grouping", "undo", "delete",
        "resume", "installer", "settings", "json", "jsonl", "blackbox", "elevation",
        "notepad", "process", "title", "workspace", "migration", "dpi", "font",
        "windows", "linux", "docker", "registry", "explorer", "firefox", "network",
        "config.msi", "dism", "lutris", "wine", "exfat", "lightdm", "cinnamon",
        "waydroid", "systemd", "netplan",
    )
    word_boundary_inds = {"wine", "dism", "git", "tui", "bom", "dpi", "mcp"}
    for ind in indicators:
        matched = (
            bool(re.search(rf'(?<![a-z0-9]){re.escape(ind)}(?![a-z0-9])', full_corpus))
            if ind in word_boundary_inds
            else (ind in full_corpus)
        )
        if matched:
            tech_keywords.add(ind)

    top_freq = [w for w, c in freq.most_common(20) if c >= 2 and w not in tech_keywords]
    selected = set(sorted(tech_keywords)[:10])
    for w in top_freq:
        if len(selected) >= 10:
            break
        selected.add(w)
    if len(selected) < 4:
        for w, _ in freq.most_common(8):
            if len(selected) >= 5:
                break
            selected.add(w)
    return sorted(selected)


def _match_tool_for_machinery(content_str, pending_tools):
    """Pop the best-matching (tool_name, invoc_str) from pending_tools based on output signature."""
    if not pending_tools:
        return ("tool", "tool")
    if len(pending_tools) == 1:
        return pending_tools.pop(0)

    candidates = None
    m_cortex = re.search(r'cortex tool (\w+)', content_str)
    if m_cortex:
        candidates = (m_cortex.group(1),)
    elif "File Path:" in content_str or "The following is the entire, complete content" in content_str:
        candidates = ("view_file", "read_file")
    elif "The command exited with code" in content_str or "Command exited with code" in content_str or "Tool is running as a background task" in content_str:
        candidates = ("run_command",)
    elif re.search(r'(?:Found \d+ results|No results found)', content_str):
        candidates = ("find_by_name", "grep_search")
    elif "Summary: This directory" in content_str or re.search(r'(?m)^\{"name":', content_str):
        candidates = ("list_dir",)
    elif "background task(s)" in content_str or re.search(r'(?m)^Task:', content_str) or re.search(r'Task "[^"]+" cancelled', content_str):
        candidates = ("manage_task",)
    elif "active subagent" in content_str:
        candidates = ("manage_subagents",)

    if candidates:
        for i, (tname, _) in enumerate(pending_tools):
            if tname in candidates:
                return pending_tools.pop(i)
    return pending_tools.pop(0)


def parse_transcript_to_incident(file_path):
    norm = os.path.normpath(file_path).split(os.sep)
    if "brain" in norm:
        b_idx = norm.index("brain")
        if b_idx + 1 < len(norm):
            session_id = norm[b_idx + 1]
        else:
            session_id = os.path.basename(file_path).split("-transcript")[0].split(".jsonl")[0]
    else:
        session_id = os.path.basename(file_path).split("-transcript")[0].split(".jsonl")[0]

    raw_size = os.path.getsize(file_path)

    raw_records = []
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.strip():
                try:
                    raw_records.append(json.loads(line))
                except json.JSONDecodeError:
                    pass

    user_requests = []
    files_touched = set()
    tool_invocations = []
    turn_tools = []
    recent_tools = []
    pending_tools = []
    preloaded_planner_indices = set()
    bg_tasks = {}
    active_bg_tasks = {}
    consecutive_errors = 0
    thrash_count = 0
    final_resolution = ""
    tools_after_resolution = []
    last_narration = ""
    last_thinking = ""
    last_bg_output = ""

    parsed_steps = []
    raw_anomalies = []

    for idx, r in enumerate(raw_records):
        stype = r.get("type", "UNKNOWN")
        step_id = r.get("step_index", idx)
        step_obj = {"step_id": step_id, "type": stype}

        if stype == "USER_INPUT":
            pending_tools = []
            cleaned_req = clean_user_text(str(r.get("content", "")))
            if cleaned_req:
                norm_req = re.sub(r'\s+', ' ', cleaned_req[6:] if cleaned_req.startswith("/plan ") else cleaned_req).strip()
                prev_norm = ""
                if user_requests:
                    prev_raw = user_requests[-1]
                    prev_norm = re.sub(r'\s+', ' ', prev_raw[6:] if prev_raw.startswith("/plan ") else prev_raw).strip()
                if not user_requests or norm_req != prev_norm:
                    if USER_REBUKE_REGEX.search(cleaned_req) and any(st["type"] == "PLANNER_RESPONSE" for st in parsed_steps):
                        rebuke_tool = f"behavioral_sprawl ({len(turn_tools)} tools, last: {turn_tools[-1]})" if turn_tools else "agent_response"
                        raw_anomalies.append({
                            "step": step_id,
                            "err_idx": idx,
                            "tool": rebuke_tool,
                            "error": "[USER_REBUKE]",
                            "trace": compact_text(cleaned_req, 240),
                            "root_cause": f"user_rebuke: {compact_text(cleaned_req, 80).lower()}"
                        })
                    turn_tools = []
                    recent_tools = []
                    consecutive_errors = 0
                    user_requests.append(cleaned_req)
            else:
                turn_tools = []
                recent_tools = []
                consecutive_errors = 0

        elif stype == "PLANNER_RESPONSE":
            resp = str(r.get("content", "")).strip()
            thinking_str = str(r.get("thinking", "")).strip()
            raw_tool_calls = r.get("tool_calls", [])
            if resp and not resp.startswith("Created At:"):
                if raw_tool_calls:
                    last_narration = resp
                else:
                    final_resolution = resp
                    tools_after_resolution = []
            if thinking_str:
                last_thinking = thinking_str
            step_obj["thinking"] = thinking_str
            step_obj["response"] = resp
            tc_list = []
            if idx not in preloaded_planner_indices:
                pending_tools = []
            for tc in raw_tool_calls:
                tname = tc.get("name", "tool")
                args = tc.get("args", {})
                invoc_str = clean_tool_invocation(tname, args)
                if idx not in preloaded_planner_indices:
                    pending_tools.append((tname, invoc_str))
                recent_tools.append(invoc_str)
                if len(recent_tools) >= 2 and recent_tools[-1] == recent_tools[-2]:
                    thrash_count += 1
                tc_list.append(invoc_str)
                tool_invocations.append(invoc_str)
                turn_tools.append(invoc_str)
                if final_resolution:
                    tools_after_resolution.append(invoc_str)

                for p_key in FILE_PATH_KEYS:
                    if p_key in args and isinstance(args[p_key], str):
                        base = extract_file_basename(args[p_key], filter_noise=True)
                        if base:
                            files_touched.add(base)

                if tname == "run_command":
                    cmd_str = str(args.get("CommandLine", ""))
                    cmd_norm = cmd_str.replace("\\", "/").lower()
                    for fn in SCRIPT_FILE_REGEX.findall(cmd_str):
                        fn_l = fn.lower()
                        if fn_l in ("transcript.jsonl", "transcript_full.jsonl", "history.jsonl"):
                            continue
                        if re.search(
                            rf'(?:\.system_generated|\.gemini/config/skills|\.gemini/antigravity-cli/builtin|\.gemini/antigravity/builtin|\.agents/skills|/builtin/skills/|/config/skills/|/config/plugins/|/mcp/|/annotations/|/scratch/)[^\n"\']*{re.escape(fn_l)}',
                            cmd_norm,
                        ):
                            continue
                        files_touched.add(fn)

            step_obj["tool_calls"] = tc_list

        elif stype in MACHINERY_TYPES:
            content_str = str(r.get("content", ""))
            if not pending_tools:
                for la in range(idx + 1, min(idx + 7, len(raw_records))):
                    la_type = raw_records[la].get("type", "")
                    if la_type == "USER_INPUT":
                        break
                    if la_type == "PLANNER_RESPONSE":
                        la_tcs = raw_records[la].get("tool_calls", [])
                        if la_tcs:
                            pending_tools = [
                                (tc.get("name", "tool"), clean_tool_invocation(tc.get("name", "tool"), tc.get("args", {})))
                                for tc in la_tcs
                            ]
                            preloaded_planner_indices.add(la)
                        break

            last_tool_name, last_tool_invoc = _match_tool_for_machinery(content_str, pending_tools)
            if "No background tasks are currently running" in content_str:
                active_bg_tasks.clear()
            m_cancel = re.search(r'Task "([^"]+)" cancelled', content_str)
            if m_cancel:
                active_bg_tasks.pop(m_cancel.group(1), None)

            bg_m = BG_START_REGEX.search(content_str)
            if bg_m:
                tid = bg_m.group(1)
                if tid not in bg_tasks or last_tool_name != "tool":
                    bg_tasks[tid] = (last_tool_name, last_tool_invoc)
                    if last_tool_name != "schedule":
                        active_bg_tasks[tid] = last_tool_invoc

            step_status = str(r.get("status", "")).upper()
            parsed = summarize_tool_output(last_tool_name, content_str, step_status)
            if parsed:
                consecutive_errors += 1
                if consecutive_errors >= 2:
                    thrash_count += 1
                raw_anomalies.append({
                    "step": step_id,
                    "err_idx": idx,
                    "tool": last_tool_invoc,
                    "error": parsed["summary"],
                    "trace": parsed["trace"],
                    "root_cause": parsed["root_cause"]
                })
            else:
                consecutive_errors = 0

        elif stype in ("SYSTEM_MESSAGE", "SYSTEM"):
            content_str = str(r.get("content", ""))
            fin_m = BG_FINISH_REGEX.search(content_str)
            if fin_m:
                tid = fin_m.group(1)
                res_body = fin_m.group(2).strip()
                active_bg_tasks.pop(tid, None)
                bg_tname, bg_invoc = bg_tasks.get(tid, ("run_command", f"background_task: {tid.split('/')[-1]}"))
                parsed = summarize_tool_output(bg_tname, res_body, "DONE")
                if parsed:
                    consecutive_errors += 1
                    if consecutive_errors >= 2:
                        thrash_count += 1
                    raw_anomalies.append({
                        "step": step_id,
                        "err_idx": idx,
                        "tool": bg_invoc,
                        "error": parsed["summary"],
                        "trace": parsed["trace"],
                        "root_cause": parsed["root_cause"]
                    })
                else:
                    consecutive_errors = 0
                    cleaned_bg = _strip_meta_lines(res_body)
                    if cleaned_bg:
                        last_bg_output = compact_text(cleaned_bg, 200)

        elif stype == "ERROR_MESSAGE":
            err_str = str(r.get("error") or r.get("content") or "").strip()
            if err_str:
                consecutive_errors += 1
                if consecutive_errors >= 2:
                    thrash_count += 1
                trace = sanitize_error_trace(err_str.splitlines())
                root = extract_root_cause(trace)
                raw_anomalies.append({
                    "step": step_id,
                    "err_idx": idx,
                    "tool": "model_api",
                    "error": "[API_ERROR]",
                    "trace": trace,
                    "root_cause": root
                })

        parsed_steps.append(step_obj)

    # Deduplicate / group recurring identical anomalies and attach recovery pivots inline
    grouped_anomalies = []
    seen_anomalies = {}
    for an in raw_anomalies:
        base_tool = "user_rebuke" if an["error"] == "[USER_REBUKE]" else an["tool"].split(":")[0].strip()
        norm_root = re.sub(
            r'\(attempt \d+\)|resets in [0-9hms]+|[0-9a-f]{8}-[0-9a-f\-]{27}/task-\d+|\btask-\d+\b',
            '',
            an["root_cause"],
            flags=re.IGNORECASE,
        ).strip()[:100].lower()
        key = (base_tool, norm_root)
        if key in seen_anomalies:
            g_idx = seen_anomalies[key]
            grouped_anomalies[g_idx]["steps"].append(an["step"])
            grouped_anomalies[g_idx]["_err_indices"].append(an["err_idx"])
            existing_tool = grouped_anomalies[g_idx]["tool"]
            if an["tool"] != existing_tool:
                summary_part = an["tool"].split(":", 1)[1].strip() if ":" in an["tool"] else an["tool"]
                if summary_part and summary_part not in existing_tool and len(existing_tool) < 120:
                    grouped_anomalies[g_idx]["tool"] = f"{existing_tool}; {summary_part}"
        else:
            seen_anomalies[key] = len(grouped_anomalies)
            grouped_anomalies.append({
                "steps": [an["step"]],
                "tool": an["tool"],
                "error": an["error"],
                "trace": an["trace"],
                "_err_indices": [an["err_idx"]]
            })

    for g in grouped_anomalies:
        err_indices = g.pop("_err_indices", [])
        recovery_steps = []
        pivot_thinking = ""
        pivot_response = ""
        corrective_tools = []
        for err_idx in err_indices:
            for fwd in range(err_idx + 1, min(err_idx + 10, len(parsed_steps))):
                st = parsed_steps[fwd]
                if st["type"] == "PLANNER_RESPONSE":
                    if st["step_id"] not in recovery_steps:
                        recovery_steps.append(st["step_id"])
                    if st.get("thinking"):
                        pivot_thinking = compact_text(st["thinking"], 240)
                    if st.get("response"):
                        pivot_response = compact_text(st["response"], 240)
                    for tc in st.get("tool_calls", []):
                        if tc not in corrective_tools:
                            corrective_tools.append(tc)
                    break

        if recovery_steps:
            g["recovery_steps"] = recovery_steps
            if pivot_thinking:
                g["pivot_thinking"] = pivot_thinking
            if corrective_tools:
                g["corrective_tools"] = corrective_tools[-5:]
            if pivot_response:
                g["pivot_response"] = pivot_response

    if final_resolution and tools_after_resolution:
        final_resolution = f"{compact_text(final_resolution, 340)} [Then ran {len(tools_after_resolution)} tool(s), last: {tools_after_resolution[-1]}]"
    elif not final_resolution:
        if active_bg_tasks:
            last_bg = list(active_bg_tasks.values())[-1]
            final_resolution = f"[Running: {last_bg}]"
        elif last_bg_output:
            final_resolution = f"[BG done: {last_bg_output}]"
        elif tool_invocations:
            tail = compact_text(last_narration or last_thinking, 140)
            final_resolution = f"[Unfinished — last: {tool_invocations[-1]}" + (f" | {tail}]" if tail else "]")
        elif last_thinking:
            final_resolution = f"[Unfinished — Thinking: {compact_text(last_thinking, 180)}]"

    meta = get_session_meta(session_id)
    meta_title = meta["title"]
    session_name = (
        compact_text(user_requests[0], 50)
        if (meta_title == "(Untitled Session)" and user_requests)
        else meta_title
    )
    sorted_files = sorted(files_touched)
    semantic_tags = extract_semantic_tags(
        user_requests,
        sorted_files,
        tool_invocations,
        session_id=session_id,
        meta_title=meta_title
    )

    return {
        "session_id": session_id,
        "session_name": session_name,
        "date": meta["date"] or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "workspace": meta["workspace"],
        "semantic_tags": semantic_tags,
        "files_touched": sorted_files,
        "raw_size": raw_size,
        "turns": sum(1 for st in parsed_steps if st["type"] == "PLANNER_RESPONSE"),
        "tools": sum(len(st.get("tool_calls", [])) for st in parsed_steps if st["type"] == "PLANNER_RESPONSE"),
        "errors": sum(len(an["steps"]) for an in grouped_anomalies),
        "thrash": thrash_count,
        "user_requests": user_requests,
        "anomalies": grouped_anomalies,
        "final_resolution": compact_text(final_resolution, 450)
    }


# ==============================================================================
# CRYPTOGRAPHIC CHAIN LEDGER ENGINE (SINGLE FILE: blackbox.json)
# ==============================================================================

def compute_block_hash(report_block, index_entry=None):
    hashable = {
        k: v
        for k, v in {**(index_entry or {}), **report_block}.items()
        if k not in ("hash", "block_hash")
    }
    serialized = json.dumps(hashable, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def update_block_metrics(index_entry, report_block):
    hashable_content = {
        **{k: v for k, v in index_entry.items() if k not in ("block_hash", "metrics")},
        **{k: v for k, v in report_block.items() if k not in ("hash", "prev_hash")},
    }
    incident_bytes = len(json.dumps(hashable_content))
    metrics = index_entry.get("metrics", {})
    raw_bytes = metrics.get("raw_bytes", 0)
    savings_pct = round((1.0 - (incident_bytes / raw_bytes)) * 100.0, 1) if raw_bytes > 0 else 0.0
    metrics["incident_bytes"] = incident_bytes
    metrics["savings_pct"] = savings_pct
    index_entry["metrics"] = metrics


def _split_index_entries(raw_index):
    """Separate incident block index entries from the trailing non_problematic container."""
    block_entries = []
    clean_sessions = []
    for item in raw_index or []:
        if isinstance(item, dict) and item.get("section") == "non_problematic":
            clean_sessions.extend(item.get("sessions", []))
        else:
            block_entries.append(item)
    return block_entries, clean_sessions


def load_ledger(ledger_file=LEDGER_FILE):
    if os.path.exists(ledger_file):
        with open(ledger_file, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "version": "1.0",
        "total_blocks": 0,
        "total_clean": 0,
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "index": [],
        "reports": []
    }


def _compact_named_array(text, key, item_indent="        ", close_indent="      "):
    """Compact an array of flat JSON objects to one object per line, safe against braces in strings."""
    marker = f'"{key}": ['
    pos = text.find(marker)
    if pos == -1:
        return text
    start_arr = pos + len(marker) - 1
    depth = 0
    in_str = False
    esc = False
    end_arr = -1
    for idx in range(start_arr, len(text)):
        ch = text[idx]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end_arr = idx
                    break
    if end_arr == -1:
        return text
    arr = json.loads(text[start_arr:end_arr + 1])
    if not arr:
        return text
    body = ",\n".join(item_indent + json.dumps(item, ensure_ascii=False) for item in arr)
    return text[:start_arr] + "[\n" + body + "\n" + close_indent + "]" + text[end_arr + 1:]


def compact_json_formatting(
    text,
    array_keys=("semantic_tags", "files_touched", "steps", "recovery_steps", "corrective_tools"),
    object_keys=("metrics",),
):
    for k in array_keys:
        pattern = re.compile(rf'("{k}"\s*:\s*)\[\s*\n([^\]]*?)\n\s*\]', re.DOTALL)
        text = pattern.sub(
            lambda m: m.group(1) + json.dumps(json.loads("[" + m.group(2) + "]"), ensure_ascii=False),
            text
        )

    for k in object_keys:
        pattern = re.compile(rf'("{k}"\s*:\s*)\{{\s*\n([^}}]*?)\n\s*\}}', re.DOTALL)
        text = pattern.sub(
            lambda m: m.group(1) + json.dumps(json.loads("{" + m.group(2) + "}"), ensure_ascii=False),
            text
        )

    return _compact_named_array(text, "sessions")


def save_ledger(data, ledger_file=LEDGER_FILE):
    ledger_parent = os.path.dirname(os.path.abspath(ledger_file))
    os.makedirs(ledger_parent, exist_ok=True)
    block_entries, clean_sessions = _split_index_entries(data.get("index", []))
    reports = data.get("reports", [])
    index_out = list(block_entries)
    if clean_sessions:
        index_out.append({
            "section": "non_problematic",
            "total_clean": len(clean_sessions),
            "sessions": clean_sessions,
        })

    ordered = {
        "version": data.get("version", "1.0"),
        "total_blocks": len(reports),
        "total_clean": len(clean_sessions),
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "index": index_out,
        "reports": reports
    }
    raw_str = json.dumps(ordered, indent=2, ensure_ascii=False)
    compact_str = compact_json_formatting(raw_str)

    tmp_path = ledger_file + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(compact_str)
    os.replace(tmp_path, ledger_file)


def record_sessions(incidents, ledger_file=LEDGER_FILE):
    data = load_ledger(ledger_file)
    index_list, clean_sessions = _split_index_entries(data.get("index", []))
    reports_list = data.get("reports", [])
    existing_map = {b.get("session_id"): i for i, b in enumerate(index_list)}
    existing_clean = {s.get("session_id"): s for s in clean_sessions if s.get("session_id")}

    results = []
    changed = False

    for incident_data in incidents:
        sid = incident_data["session_id"]
        if sid in existing_map:
            i = existing_map[sid]
            idx_entry = index_list[i]
            report = reports_list[i] if i < len(reports_list) else idx_entry
            results.append((report, idx_entry, False))
            continue
        if sid in existing_clean:
            results.append((None, existing_clean[sid], False))
            continue

        if not incident_data.get("anomalies"):
            clean_entry = {
                "date": incident_data["date"],
                "session_id": sid,
                "session_name": incident_data["session_name"],
                "semantic_tags": incident_data["semantic_tags"],
            }
            clean_sessions.append(clean_entry)
            existing_clean[sid] = clean_entry
            results.append((None, clean_entry, True))
            changed = True
            continue

        if not reports_list:
            prev_hash = "0" * 64
            idx = 0
        else:
            prev_hash = reports_list[-1]["hash"]
            idx = reports_list[-1]["block_index"] + 1

        index_entry = {
            "block_index": idx,
            "date": incident_data["date"],
            "session_id": sid,
            "session_name": incident_data["session_name"],
            "block_hash": "",
        }
        if incident_data["workspace"]:
            index_entry["workspace"] = incident_data["workspace"]
        index_entry["semantic_tags"] = incident_data["semantic_tags"]
        if incident_data["files_touched"]:
            index_entry["files_touched"] = incident_data["files_touched"]
        index_entry["metrics"] = {
            "raw_bytes": incident_data["raw_size"],
            "incident_bytes": 0,
            "savings_pct": 0.0,
            "turns": incident_data["turns"],
            "tools": incident_data["tools"],
            "errors": incident_data["errors"],
            "thrash": incident_data["thrash"]
        }

        incident_block = {
            "block_index": idx,
            "prev_hash": prev_hash,
            "user_requests": incident_data["user_requests"],
            "anomalies": incident_data["anomalies"],
        }
        if incident_data["final_resolution"]:
            incident_block["final_resolution"] = incident_data["final_resolution"]

        update_block_metrics(index_entry, incident_block)
        block_hash = compute_block_hash(incident_block, index_entry)
        incident_block["hash"] = block_hash
        index_entry["block_hash"] = block_hash

        index_list.append(index_entry)
        reports_list.append(incident_block)
        existing_map[sid] = len(index_list) - 1
        results.append((incident_block, index_entry, True))
        changed = True

    if changed:
        out_index = list(index_list)
        if clean_sessions:
            out_index.append({
                "section": "non_problematic",
                "total_clean": len(clean_sessions),
                "sessions": clean_sessions,
            })
        data["index"] = out_index
        data["reports"] = reports_list
        save_ledger(data, ledger_file)
    return results


def record_session(incident_data, ledger_file=LEDGER_FILE):
    return record_sessions([incident_data], ledger_file=ledger_file)[0]


def summarize_block_prompts(block_idx, prompt_updates, ledger_file=LEDGER_FILE):
    """Replace oversized user prompts in a recorded block with agent-authored semantic summaries and re-seal the chain."""
    data = load_ledger(ledger_file)
    reports = data.get("reports", [])
    index, _ = _split_index_entries(data.get("index", []))

    if block_idx < 0 or block_idx >= len(reports) or len(reports) != len(index):
        raise ValueError(f"Invalid block index {block_idx} (ledger has {len(reports)} blocks).")

    report = reports[block_idx]
    idx_entry = index[block_idx]
    new_reqs = list(report.get("user_requests", []))

    for num_str, summary_text in prompt_updates:
        try:
            prompt_num = int(num_str)
        except ValueError:
            raise ValueError(f"Prompt number must be an integer, got '{num_str}'.")
        if prompt_num < 1 or prompt_num > len(new_reqs):
            raise ValueError(f"Prompt #{prompt_num} out of range (1..{len(new_reqs)}).")
        cleaned_summary = re.sub(r'\s+', ' ', str(summary_text)).strip()
        if not cleaned_summary:
            raise ValueError(f"Summary for prompt #{prompt_num} cannot be empty.")
        new_reqs[prompt_num - 1] = cleaned_summary

    report["user_requests"] = new_reqs
    update_block_metrics(idx_entry, report)

    for i in range(block_idx, len(reports)):
        reports[i]["prev_hash"] = "0" * 64 if i == 0 else reports[i - 1]["hash"]
        new_hash = compute_block_hash(reports[i], index[i])
        reports[i]["hash"] = new_hash
        index[i]["block_hash"] = new_hash

    save_ledger(data, ledger_file)
    return reports[block_idx], index[block_idx]


def verify_chain(ledger_file=LEDGER_FILE):
    data = load_ledger(ledger_file)
    reports = data.get("reports", [])
    raw_index = data.get("index", [])
    clean_containers = [
        (pos, item) for pos, item in enumerate(raw_index)
        if isinstance(item, dict) and item.get("section") == "non_problematic"
    ]
    if len(clean_containers) > 1:
        print(f"[FAIL] Expected at most 1 non_problematic container in index, found {len(clean_containers)}.")
        return False
    if clean_containers:
        pos, container = clean_containers[0]
        if pos != len(raw_index) - 1:
            print(f"[FAIL] non_problematic container must be the last entry in index (found at {pos}/{len(raw_index) - 1}).")
            return False
        sessions = container.get("sessions", [])
        if container.get("total_clean") != len(sessions):
            print(f"[FAIL] non_problematic total_clean mismatch: header={container.get('total_clean')} vs sessions={len(sessions)}.")
            return False

    index, clean_sessions = _split_index_entries(raw_index)

    if not reports and not clean_sessions:
        print(f"Ledger file is empty or missing: {ledger_file}")
        return True

    print(f"Verifying {len(reports)} incident blocks (+ {len(clean_sessions)} clean sessions in non_problematic) in unified ledger: {ledger_file}")
    if len(reports) != len(index):
        print(f"[FAIL] Container count mismatch: {len(index)} block index entries vs {len(reports)} reports.")
        return False

    for i, b in enumerate(reports):
        idx_entry = index[i]
        if b.get("block_index") != i or idx_entry.get("block_index") != i:
            print(f"[FAIL] Block #{i} index numbering mismatch: report={b.get('block_index')}, index={idx_entry.get('block_index')}")
            return False

        if i == 0:
            if b.get("prev_hash") != "0" * 64:
                print(f"[FAIL] Block #0 invalid genesis prev_hash: {b.get('prev_hash')}")
                return False
        else:
            prev = reports[i - 1]
            if b.get("prev_hash") != prev.get("hash"):
                print(f"[FAIL] Block #{i} prev_hash mismatch: expected {prev.get('hash')[:12]}, got {b.get('prev_hash')[:12]}")
                return False

        expected_hash = compute_block_hash(b, idx_entry)
        if b.get("hash") != expected_hash:
            print(f"[FAIL] Block #{i} hash corrupted: expected {expected_hash[:12]}, recorded {b.get('hash')[:12]}")
            return False

        if idx_entry.get("block_hash") != b.get("hash"):
            print(f"[FAIL] Block #{i} index hash does not link to report block hash!")
            return False

    print(f"[OK] Ledger hash chain verified! All {len(reports)} incident blocks cryptographically chained and index-linked ({len(clean_sessions)} clean sessions indexed).")
    return True


# ==============================================================================
# RETRIEVAL & CONTEXT CONSERVATIVE SEARCH
# ==============================================================================

def search_index(query, ledger_file=LEDGER_FILE):
    data = load_ledger(ledger_file)
    entries, clean_sessions = _split_index_entries(data.get("index", []))
    reports = data.get("reports", [])
    if not entries and not clean_sessions:
        print(f"Index is empty: {ledger_file}")
        return []

    query_terms = [t.lower() for t in re.findall(r'[a-zA-Z0-9_\-\.]{2,}', query) if t.lower() not in STOP_WORDS]
    if not query_terms:
        query_terms = [query.lower()]

    matches = []
    for i, b in enumerate(entries):
        score = 0
        match_reasons = []

        title_l = b.get("session_name", "").lower()
        for qt in query_terms:
            if qt in title_l:
                score += 50
                match_reasons.append(f"Title: '{qt}'")

        tags = [t.lower() for t in b.get("semantic_tags", [])]
        for qt in query_terms:
            if qt in tags or any(qt in t for t in tags):
                score += 30
                match_reasons.append(f"Tag: '{qt}'")

        files = [f.lower() for f in b.get("files_touched", [])]
        for qt in query_terms:
            for fn in files:
                if qt in fn:
                    score += 25
                    match_reasons.append(f"File: '{fn}'")
                    break

        if i < len(reports):
            rep = reports[i]
            rep_text = (" ".join(rep.get("user_requests", [])) + " " + rep.get("final_resolution", "")).lower()
            for qt in query_terms:
                if qt in rep_text:
                    score += 20
                    match_reasons.append("Prompt/Resolution match")
                    break

        if score > 0:
            matches.append({
                "block": b,
                "score": score,
                "reasons": match_reasons[:3]
            })

    for cs in clean_sessions:
        score = 0
        match_reasons = []

        title_l = cs.get("session_name", "").lower()
        for qt in query_terms:
            if qt in title_l:
                score += 50
                match_reasons.append(f"Title: '{qt}'")

        tags = [t.lower() for t in cs.get("semantic_tags", [])]
        for qt in query_terms:
            if qt in tags or any(qt in t for t in tags):
                score += 30
                match_reasons.append(f"Tag: '{qt}'")

        if score > 0:
            matches.append({
                "block": {**cs, "clean": True},
                "score": score,
                "reasons": match_reasons[:3]
            })

    matches.sort(key=lambda x: x["score"], reverse=True)
    return matches


def get_incident_report(query, ledger_file=LEDGER_FILE):
    data = load_ledger(ledger_file)
    entries, _ = _split_index_entries(data.get("index", []))
    reports = data.get("reports", [])
    if not reports:
        return None

    target_idx = None
    q = query.strip()
    ql = q.lower()

    # 1. Exact numeric block index match (e.g. "2" or "#2")
    clean_num = q.lstrip("#")
    if clean_num.isdigit():
        num = int(clean_num)
        for e in entries:
            if e.get("block_index") == num:
                target_idx = num
                break

    # 2. Session ID exact match or prefix (minimum 4 chars)
    if target_idx is None:
        for e in entries:
            sid = e.get("session_id", "").lower()
            if sid == ql or (len(ql) >= 4 and sid.startswith(ql)):
                target_idx = e.get("block_index")
                break

    # 3. Session title match (minimum 3 chars)
    if target_idx is None and len(ql) >= 3:
        for e in entries:
            if ql in e.get("session_name", "").lower():
                target_idx = e.get("block_index")
                break

    if target_idx is not None and 0 <= target_idx < len(reports):
        idx_entry = entries[target_idx] if target_idx < len(entries) else {}
        return {**idx_entry, **reports[target_idx]}

    return None


def format_incident_markdown(b):
    m = b.get("metrics", {})
    lines = [
        f"# Incident Analysis Report: {b.get('session_name')}",
        f"- **Session ID**: `{b.get('session_id')}`",
        f"- **Block Height**: #{b.get('block_index')} | **Hash**: `{b.get('hash')}`",
        f"- **Prev Hash**: `{b.get('prev_hash')}`",
        f"- **Date**: {b.get('date')} | **Workspace**: `{b.get('workspace') or 'Global'}`",
        f"- **Telemetry**: {m.get('turns', 0)} turns | {m.get('tools', 0)} tools | {m.get('errors', 0)} anomaly occurrences | {m.get('thrash', 0)} thrash indicators | {m.get('savings_pct', 0)}% overhead saved\n",
        "## User Prompts (Intent Signatures)"
    ]
    for i, ur in enumerate(b.get("user_requests", []), 1):
        lines.append(f"{i}. {ur}")

    anomalies = b.get("anomalies", [])
    total_occurrences = sum(len(an.get("steps", [])) for an in anomalies)
    lines.append(f"\n## Detected Signals & Nearby Responses ({total_occurrences} occurrences across {len(anomalies)} anomaly entries)")
    if not anomalies:
        lines.append("*No anomaly signals recorded in this report.*")
    else:
        for an in anomalies:
            steps = an.get("steps", [])
            steps_str = ", ".join(str(s) for s in steps)
            occ = len(steps)
            occ_str = f" ({occ}x Recurring)" if occ > 1 else ""
            lines.append(f"### [Step(s) {steps_str}{occ_str}] `{an.get('tool')}` — {an.get('error')}")
            if an.get("trace"):
                lines.append(f"```text\n{an.get('trace')}\n```")
            if an.get("recovery_steps"):
                rec_str = ", ".join(str(s) for s in an["recovery_steps"])
                lines.append(f"- **Following Planner Step(s)**: {rec_str}")
            if an.get("pivot_thinking"):
                lines.append(f"- **Following Thinking**: {an['pivot_thinking']}")
            if an.get("corrective_tools"):
                lines.append("- **Following Tool(s)**: " + "; ".join(an["corrective_tools"]))
            if an.get("pivot_response"):
                lines.append(f"- **Following Response**: {an['pivot_response']}")

    res = b.get("final_resolution", "")
    if res:
        lines.append(f"\n## Last Captured Response or State\n{res}")

    return "\n".join(lines)


# ==============================================================================
# CLI COMMAND ROUTING
# ==============================================================================

def resolve_transcript_path(target):
    if os.path.isfile(target):
        return target
    brain_candidate = os.path.join(BRAIN_DIR, target, ".system_generated", "logs", "transcript_full.jsonl")
    if os.path.exists(brain_candidate):
        return brain_candidate
    brain_candidate_compact = os.path.join(BRAIN_DIR, target, ".system_generated", "logs", "transcript.jsonl")
    if os.path.exists(brain_candidate_compact):
        return brain_candidate_compact
    if len(target) >= 6 and os.path.exists(BRAIN_DIR):
        for entry in os.listdir(BRAIN_DIR):
            if entry.startswith(target):
                for fname in ("transcript_full.jsonl", "transcript.jsonl"):
                    cand = os.path.join(BRAIN_DIR, entry, ".system_generated", "logs", fname)
                    if os.path.exists(cand):
                        return cand
    return None


def main():
    parser = argparse.ArgumentParser(description="Blackbox Agent Flight Data Recorder & Hash-Chained Incident Ledger")
    subparsers = parser.add_subparsers(dest="command", help="Sub-commands")

    rec_parser = subparsers.add_parser("record", help="Parse transcripts and record their compressed forensic analyses in the incident ledger")
    rec_parser.add_argument("targets", nargs="+", help="Session IDs, prefixes, or transcript paths to parse into compressed analyses")

    search_parser = subparsers.add_parser("search", help="Keyword search across indexed metadata, user requests, and final state")
    search_parser.add_argument("query", help="Keywords from session titles, tags, files, requests, or final state")

    get_parser = subparsers.add_parser("get", help="Get a compressed incident report from the ledger")
    get_parser.add_argument("query", help="Block index (e.g. 0), session ID, or session name")
    get_parser.add_argument("--json", action="store_true", help="Output raw JSON block instead of Markdown")

    subparsers.add_parser("list", help="List all blocks in the Index container")
    subparsers.add_parser("verify", help="Verify the ledger hash chain and incident index linkage")

    sum_parser = subparsers.add_parser("summarize", help="Replace oversized user prompts in a block with concise semantic summaries")
    sum_parser.add_argument("block_index", type=int, help="Target block index to update")
    sum_parser.add_argument("--prompt", nargs=2, action="append", metavar=("NUM", "SUMMARY"), required=True, help="1-based prompt number and concise semantic summary")

    args = parser.parse_args()

    if not args.command or args.command == "list":
        data = load_ledger()
        entries, clean_sessions = _split_index_entries(data.get("index", []))
        if not entries and not clean_sessions:
            print(f"Blackbox ledger is empty: {LEDGER_FILE}")
            return
        print("\n" + "=" * 105)
        print("  BLACKBOX AGENT FLIGHT RECORDER: INCIDENT INDEX")
        print("=" * 105)
        print(f"{'Blk':<5} | {'Date':<10} | {'Session Name':<30} | {'Semantic Tags':<28} | {'Block Hash'}")
        print("-" * 105)
        for b in entries:
            s_name = b.get("session_name", "")
            if len(s_name) > 28:
                s_name = s_name[:27] + "…"
            tags = ", ".join(b.get("semantic_tags", [])[:3])
            if len(tags) > 26:
                tags = tags[:25] + "…"
            h = b['block_hash'][:10] + "…"
            print(f"#{b['block_index']:<4} | {b['date'][:10]:<10} | {s_name:<30} | {tags:<28} | {h}")
        print("=" * 105 + f"\nTotal Incident Blocks: {len(entries)} | Clean Sessions (non_problematic): {len(clean_sessions)} | Ledger File: {LEDGER_FILE}\n")

    elif args.command == "record":
        incidents = []
        for t in args.targets:
            path = resolve_transcript_path(t)
            if not path:
                print(f"[ERROR] Could not locate transcript for '{t}'")
                sys.exit(1)
            incidents.append(parse_transcript_to_incident(path))

        recorded = record_sessions(incidents)
        pending_prompts = []
        for incident_data, (block, idx_entry, is_new) in zip(incidents, recorded):
            if block is None:
                if is_new:
                    if len(incidents) == 1:
                        print(f"\n[CLEAN] Recorded clean session into index[non_problematic] (no report block needed):")
                        print(f"  Session:       {incident_data['session_name']} ({incident_data['session_id']})")
                        print(f"  Date:          {incident_data['date']}")
                        print(f"  Tags:          {', '.join(incident_data['semantic_tags'][:6])}")
                    else:
                        print(f"[CLEAN] --   {incident_data['session_id'][:8]} | {incident_data['raw_size']:>7}B -> non_problematic | {incident_data['session_name']}")
                else:
                    print(f"[*] Session {incident_data['session_id'][:8]} already recorded in index[non_problematic].")
                continue

            block_idx = block["block_index"]
            m = idx_entry.get("metrics", {})
            if is_new:
                if len(incidents) == 1:
                    print(f"\n[OK] Recorded incident block #{block_idx} in the ledger!")
                    print(f"  Session:       {incident_data['session_name']} ({incident_data['session_id']})")
                    print(f"  Date:          {incident_data['date']}")
                    print(f"  Tags:          {', '.join(incident_data['semantic_tags'][:6])}")
                    print(f"  Files Touched: {len(incident_data['files_touched'])} files")
                    print(f"  Block Hash:    {block['hash']}")
                    print(f"  Prev Hash:     {block['prev_hash']}")
                    print(f"  Savings:       {m.get('savings_pct', 0)}% overhead eliminated ({m.get('raw_bytes', 0)}B -> {m.get('incident_bytes', 0)}B)")
                    print(f"  Storage:       Appended to index and reports containers in blackbox.json")
                else:
                    print(f"[OK] #{block_idx:<3} {incident_data['session_id'][:8]} | {m.get('raw_bytes', 0):>7}B -> {m.get('incident_bytes', 0):>5}B ({m.get('savings_pct', 0):>5}%) | {incident_data['session_name']}")
            else:
                print(f"[*] Session {incident_data['session_id'][:8]} already recorded at Block #{block_idx}.")

            stored_reqs = block.get("user_requests", incident_data["user_requests"])
            large_prompts = [(i, req) for i, req in enumerate(stored_reqs, 1) if len(req) > LARGE_PROMPT_THRESHOLD]
            if large_prompts:
                pending_prompts.append((block_idx, large_prompts))

        for block_idx, large_prompts in pending_prompts:
            print(f"\n[AGENT ACTION REQUIRED] {len(large_prompts)} oversized user prompt(s) (>{LARGE_PROMPT_THRESHOLD} chars) were left unmodified in Block #{block_idx}:")
            cmd_parts = [f"python blackbox.py summarize {block_idx}"]
            for num, req in large_prompts:
                print(f"\n--- Prompt #{num} ({len(req)} chars) ---")
                print(req)
                cmd_parts.append(f'--prompt {num} "<concise semantic summary>"')
            print("\nRun final summarization step when done:")
            print("  " + " ".join(cmd_parts))

    elif args.command == "summarize":
        try:
            updated, idx_entry = summarize_block_prompts(args.block_index, args.prompt)
        except ValueError as e:
            print(f"[ERROR] {e}")
            sys.exit(1)
        m = idx_entry.get("metrics", {})
        print(f"\n[OK] Summarized Block #{updated['block_index']} user_requests and re-sealed the ledger hash chain!")
        print(f"  Updated Prompts: {', '.join('#' + str(p[0]) for p in args.prompt)}")
        print(f"  Block Hash:      {updated.get('hash')}")
        print(f"  Savings:         {m.get('savings_pct', 0)}% ({m.get('raw_bytes', 0)}B -> {m.get('incident_bytes', 0)}B)")

    elif args.command == "search":
        results = search_index(args.query)
        print("\n" + "=" * 90)
        print(f"  BLACKBOX KEYWORD SEARCH: '{args.query}' ({len(results)} matches)")
        print("=" * 90)
        if not results:
            print("  No sessions found matching this concept or query.")
        else:
            for r in results:
                b = r["block"]
                reasons_str = " | ".join(r["reasons"])
                tags_str = ", ".join(b.get("semantic_tags", [])[:5])
                files_str = ", ".join(b.get("files_touched", [])[:3])
                if b.get("clean"):
                    print(f"\n● [CLEAN — No Incident Report] [{b['date'][:10]}] — {b['session_name']}")
                    print(f"  Session ID: {b['session_id']}")
                    print(f"  Relevance:  Score {r['score']} ({reasons_str})")
                    if tags_str:
                        print(f"  Keywords:   {tags_str}")
                else:
                    print(f"\n● Block #{b['block_index']} [{b['date'][:10]}] — {b['session_name']}")
                    print(f"  Session ID: {b['session_id']}")
                    print(f"  Relevance:  Score {r['score']} ({reasons_str})")
                    if tags_str:
                        print(f"  Keywords:   {tags_str}")
                    if files_str:
                        print(f"  Files:      {files_str}")
                    print(f"  Retrieve:   python blackbox.py get {b['block_index']}")
        print("\n" + "=" * 90 + "\n")

    elif args.command == "get":
        report_block = get_incident_report(args.query)
        if not report_block:
            print(f"No incident report found for '{args.query}' in the incident ledger.")
            return

        if args.json:
            print(json.dumps(report_block, indent=2))
        else:
            print(format_incident_markdown(report_block))

    elif args.command == "verify":
        success = verify_chain()
        sys.exit(0 if success else 1)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        try:
            sys.stdout.close()
            sys.stderr.close()
        except OSError:
            pass
        sys.exit(0)
    except KeyboardInterrupt:
        sys.exit(130)
