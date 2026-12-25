"""Opt-in sync of local learning sessions to the hosted Covate learning ledger.

The MCP saves every learning_session locally (see storage/session_storage.py).
This module uploads those records to the ledger's ingestion API so they can be reviewed
in a browser. The ledger is free (GitHub sign-in, no paid tier). It is entirely opt-in:
without a configured sync URL + token it does nothing, and the MCP is unaffected.

Usage (run inside a project you've used Covate in):
    covate sync [project_dir ...]

`covate sync` asks for the sync token (covate.org/dashboard -> Sync token) without echoing
it, or reads it from COVATE_SYNC_TOKEN, or from one line on stdin; nothing is stored. The
ledger is COVATE_SYNC_URL, https://covate.org by default.

The older form still works and prints the result as JSON:
    COVATE_SYNC_URL=... COVATE_SYNC_TOKEN=... python -m covate.platform_sync [project_dir]

What goes over the wire differs from what the MCP stores locally, and the mapping is
done here rather than left to the ledger:
    started_at / completed_at  ISO 8601 with an explicit UTC offset. Sessions store
                               created_at as Unix seconds and completed_at as a naive
                               local-time string; a naive time is read as this machine's.
    user_answer / correct_answer  the option's text. The quiz page records a pick as a
                               letter label ("A" = first option); agents write the
                               correct answer as text, a letter, an index or "B) ...".
    is_correct                 true/false when both resolve to an option, else null.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
from pathlib import Path
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from .storage.session_storage import SessionStorageManager


# White space as JavaScript's trim() and \s see it: the quiz page and the ledger resolve answers
# in JavaScript. Python's str.strip() and \s differ (they keep U+FEFF and take U+001C-U+001F and
# U+0085), so the same answer could name an option on one side and none on the other.
_SPACE = "\t\n\v\f\r \u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200B))) + "\u2028\u2029\u202f\u205f\u3000\ufeff"
_LABELLED = re.compile(f"^([A-Za-z])[{_SPACE}]*[).:][{_SPACE}]+")

DEFAULT_SYNC_URL = "https://covate.org"
# The most recent sessions one run sends per project.
SESSION_LIMIT = 200

# Answers that will be the same for every other session in the run: no token or a refused
# one, the token's hourly ceiling, a ledger that is not configured. Posting the rest would
# only spend that hour's budget, so the run stops at the first of them.
_STOP_STATUSES = {401, 403, 429, 503}
_HTTP_STATUS = re.compile(r"^HTTP (\d{3})\b")
# A transport error (offline, DNS, TLS, timeout) is the same for every session too, and each
# try can take the full 20-second timeout.
UNREACHABLE = "unreachable: "


def _iso_timestamp(value: Any) -> str | None:
    """A stored timestamp as ISO 8601 in UTC, or None if it isn't one."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                value = float(text)
            except ValueError:
                moment = datetime.fromisoformat(text)
                if moment.tzinfo is None:
                    moment = moment.astimezone()  # naive: this machine's local time
                return moment.astimezone(timezone.utc).isoformat()
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return None
    return None


def _option_index(value: Any, options: list[Any]) -> int | None:
    """The 0-based option an answer names, or None.

    Same rule as the quiz page and the ledger (cases in tests/fixtures/answer_cases.json):
    option text first, then a letter label, a 0-based index, or a labelled "B) ..." answer.
    """
    if not options or value is None or isinstance(value, bool):
        return None

    def in_range(i: int) -> int | None:
        return i if 0 <= i < len(options) else None

    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int):
        return in_range(value)
    if not isinstance(value, str):
        return None
    text = value.strip(_SPACE)
    texts = [str(o).strip(_SPACE) for o in options]
    if text in texts:
        return texts.index(text)
    lowered = [t.lower() for t in texts]
    if text.lower() in lowered:
        return lowered.index(text.lower())
    if len(text) == 1 and text.isascii() and text.isalpha():
        return in_range(ord(text.upper()) - ord("A"))
    if text.isascii() and text.isdigit():
        # int() refuses more than 4300 digits, and a number longer than the option count names
        # no option anyway. Leading zeros go first: JavaScript's Number() reads "002" as 2.
        digits = text.lstrip("0") or "0"
        return in_range(int(digits)) if len(digits) <= len(str(len(options))) else None
    labelled = _LABELLED.match(text)
    if labelled:
        return in_range(ord(labelled.group(1).upper()) - ord("A"))
    return None


def _first_present(d: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if d.get(key) is not None:
            return d[key]
    return None


def _picks(raw_answers: list[Any]) -> dict[int, Any]:
    """The stored answers keyed by question index.

    The quiz page stores {"question": <index>, "answer": "<letter>"}; older records
    are a bare list in question order.
    """
    picks: dict[int, Any] = {}
    for position, item in enumerate(raw_answers):
        index = item.get("question") if isinstance(item, dict) else None
        if not isinstance(index, int) or isinstance(index, bool):
            index = position
        picks.setdefault(index, item)
    return picks


def _map_session(record: dict[str, Any]) -> dict[str, Any] | None:
    """Map a stored session record to the /api/ingest request body (tolerant).

    None when a field is not the type covate writes, as in a file edited by hand or written
    by another tool ("results" a list, say); covate sync counts that session as one it could
    not read. A field that is missing, null or empty is read as empty, except the session id:
    the ledger keeps a session by it, as text, so a record whose id is missing, empty, only
    spaces or not text is not mapped either.
    """
    session_id = record.get("session_id")
    if not isinstance(session_id, str) or session_id.strip() == "":
        # The ledger refuses a falsy id the JavaScript way (null, "", 0, false: HTTP 400 on every
        # sync) and turns any other into text: ["session_b"] becomes session_b and overwrites that
        # session, {} becomes "[object Object]", a whole number past 2**53 loses its last digits
        # (two sessions, one id), and the NaN Python reads from a file is not JSON at all. An id
        # of spaces only is a blanked id: it names no session, and the ledger keeps one session
        # per id across all of a person's projects, so every file blanked that way would land on
        # one. covate writes the id as text; a rebuilt index lists such a file by its file name.
        return None
    quizzes = record.get("quizzes") or []
    results = record.get("results") or {}
    focus = record.get("focus_areas") or []
    meta = record.get("metadata") or {}
    project_dir = record.get("project_directory") or ""
    if not (
        isinstance(quizzes, list)
        and isinstance(results, dict)
        and isinstance(focus, list)
        and isinstance(meta, dict)
        and isinstance(project_dir, str)
    ):
        return None
    raw_answers = results.get("answers") or []
    if not isinstance(raw_answers, list):
        return None
    picks = _picks(raw_answers)
    topic = focus[0] if focus else None

    answers: list[dict[str, Any]] = []
    for i, q in enumerate(quizzes):
        if not isinstance(q, dict):
            continue
        options = q.get("options") if isinstance(q.get("options"), list) else []
        correct = q.get("answer")
        pick = picks.get(i)
        is_correct = None
        if isinstance(pick, dict):
            if isinstance(pick.get("is_correct"), bool):
                is_correct = pick["is_correct"]
            pick = _first_present(pick, "user_answer", "answer", "selected")
        correct_i = _option_index(correct, options)
        pick_i = _option_index(pick, options)
        if is_correct is None and correct_i is not None and pick_i is not None:
            is_correct = pick_i == correct_i
        answers.append({
            "question": q.get("question"),
            "options": q.get("options"),
            "correct_answer": str(options[correct_i]) if correct_i is not None else correct,
            "user_answer": str(options[pick_i]) if pick_i is not None else pick,
            "is_correct": is_correct,
            "explanation": q.get("explanation"),
            "topic": topic,
            "concept": q.get("concept") or q.get("question"),
        })

    return {
        "client_id": session_id,
        "project": os.path.basename(project_dir.rstrip("/\\")) or None,
        "change_summary": record.get("summary"),
        "started_at": _iso_timestamp(meta.get("created_at")),
        "completed_at": _iso_timestamp(meta.get("completed_at") or record.get("saved_at")),
        "answers": answers,
    }


def _post(url: str, token: str, body: dict[str, Any]) -> tuple[bool, str]:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url.rstrip("/") + "/api/ingest",
        data=data,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return bool(payload.get("ok")), json.dumps(payload)
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
    except Exception as e:  # noqa: BLE001 — surface any transport error to the caller
        return False, f"{UNREACHABLE}{e}"


def sync_all(
    project_directory: str,
    sync_url: str | None = None,
    sync_token: str | None = None,
    limit: int = SESSION_LIMIT,
) -> dict[str, Any]:
    """Sync all locally-stored sessions for a project to the platform.

    Returns a summary dict. No-op (skipped) if not configured.
    """
    sync_url = sync_url or os.environ.get("COVATE_SYNC_URL")
    sync_token = sync_token or os.environ.get("COVATE_SYNC_TOKEN")
    if not sync_url or not sync_token:
        return {"synced": 0, "failed": 0, "skipped": "COVATE_SYNC_URL / COVATE_SYNC_TOKEN not set"}
    summary, _stopped = _sync_project(project_directory, sync_url, sync_token, limit)
    return summary


def _status(error: str) -> int | None:
    """The HTTP status in a `_post` error message ("HTTP 403: ..."), if there is one."""
    match = _HTTP_STATUS.match(error)
    return int(match.group(1)) if match else None


def _sync_project(project_directory: str, url: str, token: str, limit: int = SESSION_LIMIT) -> tuple[dict[str, Any], bool]:
    """Post a project's stored sessions; the summary, and whether it stopped early.

    It stops at the first answer every later session would get too (see _STOP_STATUSES);
    the summary then counts the sessions it did not try as "not_sent". Sessions whose file
    it could not read, or whose record is not the shape covate writes, are counted as
    "unreadable".
    """
    storage = SessionStorageManager(project_directory)
    entries = _on_disk(storage, limit)
    synced = failed = unreadable = 0
    errors: list[str] = []

    def summary() -> dict[str, Any]:
        result: dict[str, Any] = {"synced": synced, "failed": failed, "errors": errors[:5]}
        if unreadable:
            result["unreadable"] = unreadable
        return result

    for position, entry in enumerate(entries):
        session_id = entry["session_id"]
        record = storage.load_session(session_id)
        try:
            body = _map_session(record) if record else None
            sent = _post(url, token, body) if body is not None else None
        except RecursionError:
            # A value nested almost as deep as the json module reads (deeper and the file does
            # not load) can still recurse past the limit in str() of an option or in json.dumps
            # of the body, before anything is sent: the topic sits one level deeper in the body
            # than in focus_areas, and Python 3.14 runs out of stack encoding sooner than decoding.
            sent = None
        if sent is None:
            unreadable += 1
            continue
        ok, msg = sent
        if ok:
            synced += 1
            continue
        failed += 1
        errors.append(f"{session_id}: {msg}")
        if _status(msg) in _STOP_STATUSES or msg.startswith(UNREACHABLE):
            stopped_at = summary()
            not_sent = len(entries) - position - 1
            if not_sent:
                stopped_at["not_sent"] = not_sent
            return stopped_at, True
    return summary(), False


def _on_disk(storage: SessionStorageManager, limit: int) -> list[dict[str, Any]]:
    """The project's most recent `limit` index entries whose session file is still there.

    Deleting a session file by hand leaves its index entry behind; such entries are neither
    sent nor counted as not sent.
    """
    return [
        entry
        for entry in storage.list_sessions(limit=limit)
        if entry["session_id"] and entry["filename"] and (storage.storage_dir / entry["filename"]).is_file()
    ]


def has_sessions(project_directory: str) -> bool:
    """Whether the MCP has saved any quiz in this project (without creating its folder)."""
    return (Path(project_directory).resolve() / ".mcp-sidecar" / "sessions" / "index.json").is_file()


def _read_token(url: str) -> str | None:
    """The sync token: $COVATE_SYNC_TOKEN, else a prompt that does not echo, else one stdin line."""
    token = os.environ.get("COVATE_SYNC_TOKEN", "").strip()
    if token:
        return token
    stdin = sys.stdin
    if stdin is None:
        return None
    try:
        if stdin.isatty():
            return getpass.getpass(f"Sync token (reveal it at {url}/dashboard): ").strip() or None
        return stdin.readline().strip() or None
    except (EOFError, KeyboardInterrupt, OSError):
        return None


def _explain(error: str, url: str) -> str:
    """One failed session's error ("<session id>: <message>"), with what to do about it."""
    message = error.split(": ", 1)[-1]
    if message.startswith(UNREACHABLE):
        return f"Could not reach {url} ({message[len(UNREACHABLE):]}). Check the connection and try again."
    code = _status(message)
    if code in (401, 403):
        return f"{url} did not accept this sync token. If you rotated it, reveal the current one at {url}/dashboard."
    if code == 429:
        return "This token has used its sends for this hour. Run covate sync again after the hour."
    if code == 503:
        return f"{url} is not taking sessions right now. Try again later."
    return error


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def cli(argv: list[str]) -> int:
    """`covate sync`: send the quizzes saved in one or more projects to the learning ledger."""
    parser = argparse.ArgumentParser(
        prog="covate sync",
        description="Send the quizzes Covate saved in a project to your learning ledger on covate.org.",
    )
    parser.add_argument("projects", nargs="*", help="project folders (default: this one)")
    parser.add_argument("--url", help=f"the ledger (default: $COVATE_SYNC_URL or {DEFAULT_SYNC_URL})")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)

    url = (args.url or os.environ.get("COVATE_SYNC_URL") or DEFAULT_SYNC_URL).rstrip("/")
    projects = [os.path.abspath(p) for p in (args.projects or [os.getcwd()])]
    with_sessions = [p for p in projects if has_sessions(p)]
    without = [p for p in projects if p not in with_sessions]

    # Check for quizzes before asking for a token: someone in the wrong folder should hear
    # that, not be asked for a secret first.
    if not with_sessions:
        if args.json:
            print(json.dumps({"synced": 0, "failed": 0, "errors": [], "skipped": "no sessions"}, indent=2))
        else:
            print(
                f"No Covate quizzes saved in {', '.join(without)} yet.\n"
                "Ask your coding agent to \"quiz me on what you just changed\", answer the quiz, "
                "then run covate sync again from that project's folder."
            )
        return 0

    # Also before the token: an index can be there with nothing to send (every session deleted,
    # or the files of the ones it lists gone), and a run that stops early has to count the
    # sessions in the projects it never reached.
    listed = {p: len(_on_disk(SessionStorageManager(p), SESSION_LIMIT)) for p in with_sessions}
    to_send = [p for p in with_sessions if listed[p]]
    nothing_to_send = [p for p in with_sessions if not listed[p]]
    if not to_send:
        if args.json:
            print(json.dumps({"synced": 0, "failed": 0, "errors": [], "skipped": "no sessions"}, indent=2))
        else:
            for project in nothing_to_send:
                print(f"No quiz sessions to send in {project}.")
            for project in without:
                print(f"(No quizzes saved in {project}.)")
        return 0

    token = _read_token(url)
    if not token:
        print(
            f"No sync token. Reveal yours at {url}/dashboard, then run covate sync again and paste it, "
            "or set COVATE_SYNC_TOKEN.",
            file=sys.stderr,
        )
        return 2

    total: dict[str, Any] = {"synced": 0, "failed": 0, "errors": []}
    unreadable: dict[str, int] = {}
    stopped = False
    for position, project in enumerate(to_send):
        result, stopped = _sync_project(project, url, token)
        total["synced"] += result["synced"]
        total["failed"] += result["failed"]
        total["errors"].extend(result["errors"])
        if result.get("unreadable"):
            unreadable[project] = result["unreadable"]
        if not result["synced"] + result["failed"]:
            nothing_to_send.append(project)  # none of its session files could be read
        if stopped:
            # Same token, same answer for every other project: do not try them, but count them.
            not_sent = result.get("not_sent", 0) + sum(listed[p] for p in to_send[position + 1:])
            if not_sent:
                total["not_sent"] = not_sent
            break
    total["errors"] = total["errors"][:5]
    if unreadable:
        total["unreadable"] = sum(unreadable.values())

    if args.json:
        print(json.dumps(total, indent=2))
    else:
        if total["synced"]:
            print(f"Sent {_plural(total['synced'], 'quiz session')} to {url}. See them at {url}/dashboard")
        if total["failed"]:
            print(f"{_plural(total['failed'], 'session')} not sent:", file=sys.stderr)
            for line in dict.fromkeys(_explain(e, url) for e in total["errors"]):
                print(f"  {line}", file=sys.stderr)
        if stopped:
            print("Stopped there: nothing else was sent.", file=sys.stderr)
        for project, n in unreadable.items():
            # Covers a file that reads but is not a session in the shape covate writes, too.
            why = "its file could not be read as a Covate quiz" if n == 1 else "their files could not be read as Covate quizzes"
            print(f"Skipped {_plural(n, 'session')} in {project}: {why}.", file=sys.stderr)
        for project in nothing_to_send:
            print(f"No quiz sessions to send in {project}.")
        for project in without:
            print(f"(No quizzes saved in {project}.)")
    return 0 if total["failed"] == 0 else 1


def main() -> int:
    project_dir = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    result = sync_all(project_dir)
    print(json.dumps(result, indent=2))
    return 0 if result.get("failed", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
