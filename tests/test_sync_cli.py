"""`covate sync`: the command a user runs to send saved quizzes to the ledger.

The ledger is a stub HTTP server on 127.0.0.1 that records what it is sent; nothing here
reaches covate.org. The command runs as a subprocess (`python -m covate sync`), the way a
user starts it, so the token prompt, stdin and exit codes are the real ones.
"""

import json
import os
import socket
import subprocess
import sys
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from covate import platform_sync
from covate.storage import SessionStorageManager, serializers

TOKEN = "tok-3f9c1a7e5b"


class StubServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the host-name lookup in server_bind.

    HTTPServer.server_bind calls socket.getfqdn("127.0.0.1"), a reverse DNS query; on a
    macOS CI runner the first one took longer than the 30-second test timeout. The stub
    never uses the name.
    """

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Ledger:
    """A stand-in for /api/ingest: answers with the next status in `statuses` (then the last)."""

    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.requests = []
        ledger = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                ledger.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                status = ledger.statuses.pop(0) if len(ledger.statuses) > 1 else ledger.statuses[0]
                payload = json.dumps({"ok": True} if status == 200 else {"error": f"stub {status}"}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = StubServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ledger():
    made = []

    def start(*statuses):
        made.append(Ledger(statuses or (200,)))
        return made[-1]

    yield start
    for one in made:
        one.close()


def save_sessions(project: str, n: int) -> list[str]:
    storage = SessionStorageManager(project)
    ids = []
    for i in range(n):
        session_id = f"session_{os.path.basename(project)}{i:02d}"
        storage.save_session(
            session_id=session_id,
            session_data={
                "summary": f"change {i}",
                "quizzes": [{"question": "Q?", "options": ["yes", "no"], "answer": "yes", "explanation": "because"}],
                "focus_areas": ["logic"],
            },
            quiz_score=1,
            answers=[{"question": 0, "answer": "A"}],
        )
        ids.append(session_id)
    return ids


def run_sync(*args, cwd, env_extra=None, stdin=""):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COVATE_SYNC_")}
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "covate", "sync", *args],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
    )


def make_project(tmp_path, name="app"):
    project = tmp_path / name
    project.mkdir()
    return str(project)


def test_sends_every_saved_session_with_the_token_from_the_environment(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    ids = save_sessions(project, 2)

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert f"Sent 2 quiz sessions to {stub.url}" in run.stdout
    assert f"{stub.url}/dashboard" in run.stdout
    assert sorted(r["body"]["client_id"] for r in stub.requests) == sorted(ids)
    assert {r["path"] for r in stub.requests} == {"/api/ingest"}
    assert {r["auth"] for r in stub.requests} == {f"Bearer {TOKEN}"}
    assert TOKEN not in run.stdout + run.stderr


def test_reads_the_token_from_stdin_and_never_prints_it(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    save_sessions(project, 1)

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url}, stdin=TOKEN + "\n")

    assert run.returncode == 0, run.stderr
    assert [r["auth"] for r in stub.requests] == [f"Bearer {TOKEN}"]
    assert TOKEN not in run.stdout + run.stderr


def test_a_folder_without_quizzes_says_how_to_get_one_and_asks_for_nothing(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)

    # No token anywhere: had it asked for one first, this would be exit 2 "No sync token".
    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url}, stdin="")

    assert run.returncode == 0, run.stderr
    assert "No Covate quizzes saved in" in run.stdout and "quiz me" in run.stdout
    assert stub.requests == []
    # It looked without creating the MCP's storage folder in a directory that never had one.
    assert not (Path(project) / ".mcp-sidecar").exists()


def empty_the_index(project: str) -> None:
    """Delete every saved session: the index file stays, listing nothing."""
    storage = SessionStorageManager(project)
    for entry in storage.list_sessions(limit=1000):
        assert storage.delete_session(entry["session_id"])
    assert (Path(project) / ".mcp-sidecar" / "sessions" / "index.json").is_file()


def test_an_index_with_no_sessions_says_so_and_asks_for_nothing(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    save_sessions(project, 1)
    empty_the_index(project)

    # No token anywhere: had it asked for one first, this would be exit 2 "No sync token".
    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url}, stdin="")

    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == f"No quiz sessions to send in {project}."
    assert stub.requests == []
    as_json = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url}, stdin="")
    assert json.loads(as_json.stdout) == {"synced": 0, "failed": 0, "errors": [], "skipped": "no sessions"}


def test_an_empty_index_next_to_a_full_one_is_named(tmp_path, ledger):
    stub = ledger(200)
    full = make_project(tmp_path, "one")
    empty = make_project(tmp_path, "two")
    ids = save_sessions(full, 2)
    save_sessions(empty, 1)
    empty_the_index(empty)

    run = run_sync(full, empty, cwd=str(tmp_path), env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == sorted(ids)
    assert f"Sent 2 quiz sessions to {stub.url}" in run.stdout
    assert run.stdout.count(f"No quiz sessions to send in {empty}.") == 1


def delete_session_file(project: str, session_id: str) -> None:
    """Delete a session's file by hand: its index entry stays behind."""
    storage = SessionStorageManager(project)
    (entry,) = [e for e in storage.list_sessions(limit=1000) if e["session_id"] == session_id]
    (storage.storage_dir / entry["filename"]).unlink()


def test_an_index_whose_session_files_are_gone_says_so_and_asks_for_nothing(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    (session_id,) = save_sessions(project, 1)
    delete_session_file(project, session_id)

    # No token anywhere: had it asked for one first, this would be exit 2 "No sync token".
    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url}, stdin="")

    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == f"No quiz sessions to send in {project}."
    assert stub.requests == []
    as_json = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url}, stdin="")
    assert json.loads(as_json.stdout) == {"synced": 0, "failed": 0, "errors": [], "skipped": "no sessions"}


def test_a_project_whose_session_files_cannot_be_read_says_so(tmp_path, ledger):
    stub = ledger(200)
    full = make_project(tmp_path, "one")
    broken = make_project(tmp_path, "two")
    ids = save_sessions(full, 1)
    save_sessions(broken, 1)
    storage = SessionStorageManager(broken)
    (entry,) = storage.list_sessions()
    (storage.storage_dir / entry["filename"]).write_text("{not json", encoding="utf-8")

    run = run_sync(full, broken, cwd=str(tmp_path), env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert [r["body"]["client_id"] for r in stub.requests] == ids
    assert run.stdout.count(f"No quiz sessions to send in {broken}.") == 1
    assert run.stderr.count(f"Skipped 1 session in {broken}: its file could not be read as a Covate quiz.") == 1
    assert f"in {full}:" not in run.stderr


def spoil_session_files(project: str, how_many: int) -> None:
    """Overwrite the files of the project's `how_many` most recent sessions with bad JSON."""
    storage = SessionStorageManager(project)
    for entry in storage.list_sessions()[:how_many]:
        (storage.storage_dir / entry["filename"]).write_text("{not json", encoding="utf-8")


def test_sessions_whose_files_cannot_be_read_are_counted(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    save_sessions(project, 3)
    spoil_session_files(project, 2)
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    run = run_sync(cwd=project, env_extra=env)

    assert run.returncode == 0, run.stderr
    assert len(stub.requests) == 1
    assert run.stderr.count(f"Skipped 2 sessions in {project}: their files could not be read as Covate quizzes.") == 1
    assert "No quiz sessions to send" not in run.stdout
    as_json = run_sync("--json", cwd=project, env_extra=env)
    assert json.loads(as_json.stdout) == {"synced": 1, "failed": 0, "errors": [], "unreadable": 2}


def test_the_unreadable_count_adds_up_every_project(tmp_path, ledger):
    stub = ledger(200)
    one, two = make_project(tmp_path, "one"), make_project(tmp_path, "two")
    save_sessions(one, 2)
    save_sessions(two, 3)
    spoil_session_files(one, 1)
    spoil_session_files(two, 2)
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    as_json = run_sync("--json", one, two, cwd=str(tmp_path), env_extra=env)
    assert json.loads(as_json.stdout)["unreadable"] == 3
    text = run_sync(one, two, cwd=str(tmp_path), env_extra=env)
    assert text.stderr.count(f"Skipped 1 session in {one}: its file could not be read as a Covate quiz.") == 1
    assert text.stderr.count(f"Skipped 2 sessions in {two}: their files could not be read as Covate quizzes.") == 1


def test_a_stop_still_counts_the_unreadable_sessions_before_it(tmp_path, ledger):
    stub = ledger(403)
    project = make_project(tmp_path)
    save_sessions(project, 3)
    spoil_session_files(project, 1)  # the most recent, which is read first

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 1
    assert len(stub.requests) == 1
    result = json.loads(run.stdout)
    assert (result["synced"], result["failed"], result["not_sent"], result["unreadable"]) == (0, 1, 1, 1)


def cut_inside_a_character(text: str) -> bytes:
    """The file a process killed mid-write leaves: cut one byte into the first non-ASCII character."""
    data = text.encode("utf-8")
    first = next(i for i, byte in enumerate(data) if byte >= 0x80)
    return data[: first + 1]


def nested_too_deep(text: str) -> bytes:
    """The record with one more key, nested deeper than the json module reads.

    covate writes a few levels; a file edited by hand or written by another tool can hold
    more. A million levels: Python 3.11 reads about a thousand, 3.12 ten thousand, 3.14 on
    macOS about 116,000.
    """
    depth = 1_000_000
    return (text.rstrip()[:-1] + ', "notes": ' + "[" * depth + "]" * depth + "}").encode("utf-8")


@pytest.mark.parametrize(
    "spoil",
    [
        cut_inside_a_character,
        lambda text: json.dumps([json.loads(text)]).encode("utf-8"),
        lambda text: json.dumps(text).encode("utf-8"),
        nested_too_deep,
    ],
    ids=["cut-inside-a-utf8-character", "a-json-list", "a-json-string", "nested-too-deep"],
)
def test_an_unreadable_session_file_does_not_stop_the_projects_after_it(tmp_path, ledger, spoil):
    stub = ledger(200)
    broken = make_project(tmp_path, "one")
    full = make_project(tmp_path, "two")
    storage = SessionStorageManager(broken)
    storage.save_session(
        session_id="session_cut",
        session_data={
            "summary": "退出时保存",
            "quizzes": [{"question": "Q?", "options": ["yes", "no"], "answer": "yes", "explanation": "because"}],
        },
        answers=[{"question": 0, "answer": "A"}],
    )
    (entry,) = storage.list_sessions()
    session_file = storage.storage_dir / entry["filename"]
    session_file.write_bytes(spoil(session_file.read_text(encoding="utf-8")))
    ids = save_sessions(full, 1)

    run = run_sync(broken, full, cwd=str(tmp_path), env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert "Traceback" not in run.stderr, run.stderr
    assert run.returncode == 0, run.stderr
    assert [r["body"]["client_id"] for r in stub.requests] == ids
    assert run.stdout.count(f"No quiz sessions to send in {broken}.") == 1


def save_in_order(project: str, session_ids: list[str]) -> None:
    """Save one session per id, in this order, each with a summary that is not all ASCII."""
    storage = SessionStorageManager(project)
    for session_id in session_ids:
        storage.save_session(
            session_id=session_id,
            session_data={
                "summary": f"退出时保存 {session_id}",
                "quizzes": [{"question": "Q?", "options": ["yes", "no"], "answer": "yes", "explanation": "because"}],
            },
            answers=[{"question": 0, "answer": "A"}],
        )
        time.sleep(0.05)  # a later saved_at even where the clock moves in 15.6 ms steps


def dropping(key: str):
    return lambda text: json.dumps({k: v for k, v in json.loads(text).items() if k != key}).encode("utf-8")


@pytest.mark.parametrize(
    "spoil",
    [
        cut_inside_a_character,
        lambda text: json.dumps([json.loads(text)]).encode("utf-8"),
        dropping("sessions"),
        dropping("statistics"),
        nested_too_deep,
    ],
    ids=["cut-inside-a-utf8-character", "a-json-list", "no-sessions-list", "no-statistics", "nested-too-deep"],
)
def test_an_index_that_cannot_be_read_is_rebuilt_from_the_session_files(tmp_path, ledger, spoil):
    stub = ledger(200)
    project = make_project(tmp_path)
    # Saved b then a: their file names (<day>_b.json, <day>_a.json) sort the other way round.
    save_in_order(project, ["session_b", "session_a"])
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    index_file.write_bytes(spoil(index_file.read_text(encoding="utf-8")))

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert "Traceback" not in run.stderr, run.stderr
    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == ["session_a", "session_b"]

    # The next save writes an index that still lists them, in the order they were saved.
    save_in_order(project, ["session_c"])
    storage = SessionStorageManager(project)
    assert [e["session_id"] for e in storage.list_sessions()] == ["session_c", "session_a", "session_b"]
    assert storage.get_statistics()["total_sessions"] == 3


def listing_b_as(change):
    """The index with session_b's entry changed by change(sessions, i): a shape covate never writes."""

    def spoil(text: str) -> bytes:
        index = json.loads(text)
        (i,) = [i for i, entry in enumerate(index["sessions"]) if entry["sid"] == "session_b"]
        change(index["sessions"], i)
        return json.dumps(index).encode("utf-8")

    return spoil


def in_the_older_form(**values):
    """The entry with the keys indexes had before the short ones, then `values` over them."""

    def change(sessions, i):
        entry = sessions[i]
        sessions[i] = {"session_id": entry["sid"], "filename": entry["fn"], "saved_at": entry["ts"], **values}

    return change


ENTRY_SHAPES = [
    listing_b_as(lambda sessions, i: sessions.__setitem__(i, "session_b")),
    listing_b_as(lambda sessions, i: sessions.__setitem__(i, None)),
    listing_b_as(lambda sessions, i: sessions[i].__setitem__("fn", 20261225)),
    listing_b_as(lambda sessions, i: sessions[i].__setitem__("fn", [sessions[i]["fn"]])),
    listing_b_as(lambda sessions, i: sessions[i].pop("fn")),
    listing_b_as(lambda sessions, i: sessions[i].__setitem__("sid", ["session_b"])),
    listing_b_as(in_the_older_form(filename=20261225)),
    listing_b_as(in_the_older_form(filename="")),
    listing_b_as(in_the_older_form(session_id="")),
]
ENTRY_SHAPE_IDS = [
    "an-entry-that-is-a-string",
    "an-entry-that-is-null",
    "a-file-name-that-is-a-number",
    "a-file-name-that-is-a-list",
    "no-file-name",
    "an-id-that-is-a-list",
    "older-keys-with-a-file-name-that-is-a-number",
    "older-keys-with-an-empty-file-name",
    "older-keys-with-an-empty-id",
]


@pytest.mark.parametrize("spoil", ENTRY_SHAPES, ids=ENTRY_SHAPE_IDS)
def test_an_index_listing_a_session_in_a_shape_covate_does_not_write_is_rebuilt(tmp_path, ledger, spoil):
    """An index edited by hand or written by another tool: every session is still sent and counted."""
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_b", "session_a"])
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    index_file.write_bytes(spoil(index_file.read_text(encoding="utf-8")))

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert "Traceback" not in run.stderr, run.stderr
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"synced": 2, "failed": 0, "errors": []}
    assert sorted(r["body"]["client_id"] for r in stub.requests) == ["session_a", "session_b"]

    # The next save writes an index that lists all three, in the order they were saved.
    save_in_order(project, ["session_c"])
    written = json.loads(index_file.read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == ["session_b", "session_a", "session_c"]
    assert written["statistics"]["total_sessions"] == 3


@pytest.mark.parametrize("spoil", ENTRY_SHAPES, ids=ENTRY_SHAPE_IDS)
def test_sessions_can_be_listed_loaded_and_deleted_when_an_entry_is_not_a_shape_covate_writes(tmp_path, spoil):
    """The MCP keeps its sessions through the same index (session_storage.py) as covate sync reads."""
    project = make_project(tmp_path)
    save_in_order(project, ["session_b", "session_a"])
    folder = Path(project) / ".mcp-sidecar" / "sessions"
    files = {e["session_id"]: e["filename"] for e in SessionStorageManager(project).list_sessions()}
    (folder / "index.json").write_bytes(spoil((folder / "index.json").read_text(encoding="utf-8")))

    storage = SessionStorageManager(project)

    assert [e["session_id"] for e in storage.list_sessions()] == ["session_a", "session_b"]
    assert [e["filename"] for e in storage.list_sessions()] == [files["session_a"], files["session_b"]]
    assert [storage.load_session(sid)["session_id"] for sid in ("session_a", "session_b")] == ["session_a", "session_b"]
    assert storage.delete_session("session_b")
    assert not (folder / files["session_b"]).exists()
    written = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a"]
    assert written["statistics"]["total_sessions"] == 1
    assert [e["session_id"] for e in SessionStorageManager(project).list_sessions()] == ["session_a"]


def test_an_index_in_the_older_form_is_used_as_written(tmp_path, ledger):
    """Indexes saved before the short keys name a session by "session_id" and "filename"."""
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b"])
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    index = json.loads(index_file.read_text(encoding="utf-8"))
    index["sessions"] = [
        {"session_id": e["sid"], "filename": e["fn"], "saved_at": e["ts"], "quiz_score": e["qs"], "time_spent": e["t"]}
        for e in index["sessions"]
    ]
    index_file.write_text(json.dumps(index), encoding="utf-8")

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"synced": 2, "failed": 0, "errors": []}
    # Not rebuilt: a rebuild would write those two back with the short keys.
    save_in_order(project, ["session_c"])
    written = json.loads(index_file.read_text(encoding="utf-8"))["sessions"]
    assert written[:2] == index["sessions"]
    assert written[2]["sid"] == "session_c"


@pytest.mark.parametrize("position", [0, 1, 2], ids=["first", "middle", "last"])
@pytest.mark.parametrize(
    "change",
    [lambda sessions, i: sessions.__setitem__(i, None), lambda sessions, i: sessions[i].pop("fn")],
    ids=["an-entry-that-is-null", "no-file-name"],
)
def test_an_entry_in_a_shape_covate_does_not_write_is_noticed_wherever_it_is_in_the_index(tmp_path, ledger, position, change):
    """Not only as the first entry: the last one is the newest, the one another tool most likely added."""
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b", "session_c"])
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    index = json.loads(index_file.read_text(encoding="utf-8"))
    change(index["sessions"], position)
    index_file.write_text(json.dumps(index), encoding="utf-8")

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert "Traceback" not in run.stderr, run.stderr
    assert json.loads(run.stdout) == {"synced": 3, "failed": 0, "errors": []}
    assert [r["body"]["client_id"] for r in stub.requests] == ["session_c", "session_b", "session_a"]
    listed = SessionStorageManager(project).list_sessions()
    assert [e["session_id"] for e in listed] == ["session_c", "session_b", "session_a"]
    assert all(isinstance(e["filename"], str) and e["filename"] for e in listed)


def save_scored(project: str, sessions: list[tuple[str, int, float]]) -> None:
    """Save one session per (id, score, seconds spent), in this order."""
    storage = SessionStorageManager(project)
    for session_id, score, spent in sessions:
        storage.save_session(
            session_id=session_id,
            session_data={"summary": f"change {session_id}", "quizzes": [{"question": "Q?", "options": ["yes", "no"], "answer": "yes"}]},
            quiz_score=score,
            time_spent=spent,
            answers=[{"question": 0, "answer": "A"}],
        )
        time.sleep(0.05)


def totals_as(change):
    """The index with its statistics changed by change(statistics): a shape covate never writes."""

    def spoil(text: str) -> bytes:
        index = json.loads(text)
        change(index["statistics"])
        return json.dumps(index).encode("utf-8")

    return spoil


TOTALS = ("total_sessions", "total_quiz_score", "total_time_spent")


@pytest.mark.parametrize(
    "spoil",
    [
        totals_as(lambda stats: stats.__setitem__("total_sessions", "2")),
        totals_as(lambda stats: stats.__setitem__("total_quiz_score", None)),
        totals_as(lambda stats: stats.__setitem__("total_time_spent", [30])),
        totals_as(lambda stats: stats.pop("total_sessions")),
        totals_as(lambda stats: stats.clear()),
        totals_as(lambda stats: stats.__setitem__("total_sessions", True)),
    ],
    ids=["a-count-that-is-text", "a-score-total-that-is-null", "a-time-total-that-is-a-list", "no-count", "no-totals", "a-count-that-is-true"],
)
def test_sessions_are_saved_and_deleted_when_the_index_totals_are_not_numbers(tmp_path, spoil):
    """Each save adds to the totals and each delete takes from them, after writing or removing the session file."""
    project = make_project(tmp_path)
    save_scored(project, [("session_a", 1, 10), ("session_b", 2, 20)])
    folder = Path(project) / ".mcp-sidecar" / "sessions"
    index_file = folder / "index.json"
    index_file.write_bytes(spoil(index_file.read_text(encoding="utf-8")))

    save_scored(project, [("session_c", 3, 30)])

    written = json.loads(index_file.read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a", "session_b", "session_c"]
    assert {key: written["statistics"][key] for key in TOTALS} == {"total_sessions": 3, "total_quiz_score": 6, "total_time_spent": 60}

    index_file.write_bytes(spoil(index_file.read_text(encoding="utf-8")))
    storage = SessionStorageManager(project)
    b_file = folder / storage.list_sessions()[1]["filename"]

    assert storage.delete_session("session_b")

    assert not b_file.exists()
    written = json.loads(index_file.read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a", "session_c"]
    assert {key: written["statistics"][key] for key in TOTALS} == {"total_sessions": 2, "total_quiz_score": 4, "total_time_spent": 40}
    assert SessionStorageManager(project).get_statistics()["average_score"] == 2


@pytest.mark.parametrize(
    ("spoil", "totals_left"),
    [
        (listing_b_as(lambda sessions, i: sessions[i].__setitem__("qs", "2")), (1, 3, 10)),
        (listing_b_as(lambda sessions, i: sessions[i].__setitem__("t", [20])), (1, 1, 30)),
        (listing_b_as(in_the_older_form(quiz_score="2", time_spent=20)), (1, 3, 10)),
    ],
    ids=["a-score-that-is-text", "a-time-that-is-a-list", "older-keys-with-a-score-that-is-text"],
)
def test_a_session_whose_entry_gives_a_score_or_time_that_is_not_a_number_can_be_deleted(tmp_path, spoil, totals_left):
    project = make_project(tmp_path)
    save_scored(project, [("session_a", 1, 10), ("session_b", 2, 20)])
    folder = Path(project) / ".mcp-sidecar" / "sessions"
    index_file = folder / "index.json"
    index_file.write_bytes(spoil(index_file.read_text(encoding="utf-8")))
    storage = SessionStorageManager(project)
    b_file = folder / storage.list_sessions()[0]["filename"]

    assert storage.delete_session("session_b")

    assert not b_file.exists()
    written = json.loads(index_file.read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a"]
    # What is not a number comes off as 0; the rest comes off as before.
    assert tuple(written["statistics"][key] for key in TOTALS) == totals_left


def test_an_index_covate_wrote_after_removing_old_sessions_is_used_as_written(tmp_path):
    """cleanup_old_sessions drops the oldest entries and leaves the totals as they were.

    The totals then count more than the entries, in an index covate wrote itself: they are
    numbers, so they are used as written, not counted again from the entries.
    """
    project = make_project(tmp_path)
    save_scored(project, [("session_a", 1, 10), ("session_b", 2, 20), ("session_c", 3, 30)])
    assert SessionStorageManager(project).cleanup_old_sessions(max_sessions=2) == 1
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    written = index_file.read_bytes()

    storage = SessionStorageManager(project)

    assert [e["session_id"] for e in storage.list_sessions()] == ["session_c", "session_b"]
    assert tuple(storage.get_statistics()[key] for key in TOTALS) == (3, 6, 60)
    assert index_file.read_bytes() == written
    save_scored(project, [("session_d", 4, 40)])
    index = json.loads(index_file.read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in index["sessions"]] == ["session_b", "session_c", "session_d"]
    assert tuple(index["statistics"][key] for key in TOTALS) == (4, 10, 100)


def test_totals_that_are_not_numbers_are_counted_again_from_an_index_in_the_older_form(tmp_path):
    """Entries saved before the short keys give the score as "quiz_score" and the time as "time_spent"."""
    project = make_project(tmp_path)
    save_scored(project, [("session_a", 1, 10), ("session_b", 2, 20)])
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    index = json.loads(index_file.read_text(encoding="utf-8"))
    index["sessions"] = [
        {"session_id": e["sid"], "filename": e["fn"], "saved_at": e["ts"], "quiz_score": e["qs"], "time_spent": e["t"]}
        for e in index["sessions"]
    ]
    index["statistics"]["total_sessions"] = "2"
    index_file.write_text(json.dumps(index), encoding="utf-8")

    assert tuple(SessionStorageManager(project).get_statistics()[key] for key in TOTALS) == (2, 3, 30)
    save_scored(project, [("session_c", 3, 30)])
    written = json.loads(index_file.read_text(encoding="utf-8"))
    assert [entry.get("sid") or entry.get("session_id") for entry in written["sessions"]] == ["session_a", "session_b", "session_c"]
    assert tuple(written["statistics"][key] for key in TOTALS) == (3, 6, 60)


def giving_b_the_session_id(project: str, value) -> str:
    """Set session_b's own session_id in its file to value, or remove it ("missing"); its file name."""
    files = {e["session_id"]: e["filename"] for e in SessionStorageManager(project).list_sessions()}
    session_file = Path(project) / ".mcp-sidecar" / "sessions" / files["session_b"]
    record = json.loads(session_file.read_text(encoding="utf-8"))
    if value == "missing":
        del record["session_id"]
    else:
        record["session_id"] = value
    session_file.write_text(json.dumps(record), encoding="utf-8")
    return files["session_b"]


@pytest.mark.parametrize("index", ["intact", "cut"])
@pytest.mark.parametrize(
    "value",
    ["missing", None, "", " ", "\t\u3000", 0, False, 7, ["session_b"], {}],
    ids=["missing", "null", "empty", "a-space", "only-spaces", "zero", "false", "a-number", "a-list", "an-object"],
)
def test_a_session_file_that_gives_no_session_id_as_text_is_counted_as_unreadable(tmp_path, ledger, index, value):
    """The ledger keeps a session by its id, as text (platform/app/api/ingest/route.ts).

    It answers 400 to one without it, and to 0 or false; a list, an object or a number it
    turns into some other text, and ["session_b"] would overwrite session_b. It keeps an id of
    spaces only, but one per person: every file blanked that way would land on one session.
    """
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b", "session_c"])
    b_file = giving_b_the_session_id(project, value)
    if index == "cut":
        cut_the_index(project)
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    run = run_sync(cwd=project, env_extra=env)

    assert run.returncode == 0, run.stderr
    assert [r["body"]["client_id"] for r in stub.requests] == ["session_c", "session_a"]
    assert run.stderr.count(f"Skipped 1 session in {project}: its file could not be read as a Covate quiz.") == 1
    as_json = run_sync("--json", cwd=project, env_extra=env)
    assert json.loads(as_json.stdout) == {"synced": 2, "failed": 0, "errors": [], "unreadable": 1}

    # A rebuilt index lists it by its file name, so the index the next save writes names every
    # session as text and is used as written, not rebuilt on every read.
    save_in_order(project, ["session_d"])
    written = json.loads((Path(project) / ".mcp-sidecar" / "sessions" / "index.json").read_text(encoding="utf-8"))
    b = "session_b" if index == "intact" else Path(b_file).stem
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a", b, "session_c", "session_d"]


@pytest.mark.parametrize("index", ["intact", "cut"])
def test_a_session_id_with_spaces_around_its_text_is_sent_and_listed_as_written(tmp_path, ledger, index):
    """Only an id of spaces only is blanked: " session_b" is another id than session_b, and
    taking its spaces off would overwrite session_b in the ledger."""
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b", "session_c"])
    giving_b_the_session_id(project, " session_b\t")
    if index == "cut":
        cut_the_index(project)

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"synced": 3, "failed": 0, "errors": []}
    assert [r["body"]["client_id"] for r in stub.requests] == ["session_c", " session_b\t", "session_a"]
    save_in_order(project, ["session_d"])
    written = json.loads((Path(project) / ".mcp-sidecar" / "sessions" / "index.json").read_text(encoding="utf-8"))
    b = "session_b" if index == "intact" else " session_b\t"
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a", b, "session_c", "session_d"]


def test_an_index_an_earlier_rebuild_wrote_with_an_id_of_spaces_only_is_used_as_written(tmp_path, ledger):
    """1.3.3 and earlier rebuilt the index listing a file whose id is " " under " ".

    That entry still names the session (_names_a_session): the index is used as written and
    " " still loads, lists and deletes it. covate sync counts it as unreadable at _map_session,
    as it does a file with no id, instead of leaving it out without a word.
    """
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b", "session_c"])
    b_file = giving_b_the_session_id(project, " ")
    folder = Path(project) / ".mcp-sidecar" / "sessions"
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    (entry,) = [entry for entry in index["sessions"] if entry["sid"] == "session_b"]
    entry["sid"] = " "
    (folder / "index.json").write_text(json.dumps(index), encoding="utf-8")
    before = (folder / "index.json").read_bytes()
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    run = run_sync(cwd=project, env_extra=env)

    assert "Traceback" not in run.stderr, run.stderr
    assert run.returncode == 0, run.stderr
    assert [r["body"]["client_id"] for r in stub.requests] == ["session_c", "session_a"]
    assert run.stderr.count(f"Skipped 1 session in {project}: its file could not be read as a Covate quiz.") == 1
    as_json = run_sync("--json", cwd=project, env_extra=env)
    assert json.loads(as_json.stdout) == {"synced": 2, "failed": 0, "errors": [], "unreadable": 1}
    assert (folder / "index.json").read_bytes() == before

    storage = SessionStorageManager(project)
    assert [e["session_id"] for e in storage.list_sessions()] == ["session_c", " ", "session_a"]
    loaded = storage.load_session(" ")
    assert isinstance(loaded, dict), loaded
    assert loaded["summary"] == "退出时保存 session_b"

    # The next save writes it back under " ", not under its file name (that would be a rebuild).
    save_in_order(project, ["session_d"])
    written = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a", " ", "session_c", "session_d"]
    assert SessionStorageManager(project).delete_session(" ")
    assert not (folder / b_file).exists()
    written = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == ["session_a", "session_c", "session_d"]


def cut_the_index(project: str) -> Path:
    """Leave the session index the way a process killed while writing it did."""
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    index_file.write_bytes(cut_inside_a_character(index_file.read_text(encoding="utf-8")))
    return index_file


def spoil_keeping_its_time(session_file: Path, spoil) -> None:
    """Spoil a session file, keeping the time it was saved at."""
    saved = session_file.stat()
    session_file.write_bytes(spoil(session_file.read_text(encoding="utf-8")))
    os.utime(session_file, ns=(saved.st_atime_ns, saved.st_mtime_ns))


@pytest.mark.parametrize(
    "spoil",
    [cut_inside_a_character, lambda text: json.dumps([json.loads(text)]).encode("utf-8"), nested_too_deep],
    ids=["cut-inside-a-utf8-character", "a-json-list", "nested-too-deep"],
)
def test_a_session_file_that_cannot_be_read_is_counted_when_the_index_is_rebuilt(tmp_path, ledger, spoil):
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b", "session_c"])
    files = {e["session_id"]: e["filename"] for e in SessionStorageManager(project).list_sessions()}
    spoil_keeping_its_time(Path(project) / ".mcp-sidecar" / "sessions" / files["session_b"], spoil)
    cut_the_index(project)
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    run = run_sync(cwd=project, env_extra=env)

    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == ["session_a", "session_c"]
    assert run.stderr.count(f"Skipped 1 session in {project}: its file could not be read as a Covate quiz.") == 1
    as_json = run_sync("--json", cwd=project, env_extra=env)
    assert json.loads(as_json.stdout) == {"synced": 2, "failed": 0, "errors": [], "unreadable": 1}

    # The next save keeps it in the index, where it was saved, so later runs count it too.
    save_in_order(project, ["session_d"])
    storage = SessionStorageManager(project)
    listed = storage.list_sessions()
    assert listed[0]["session_id"] == "session_d"
    assert [e["filename"] for e in listed[1:]] == [files["session_c"], files["session_b"], files["session_a"]]
    assert storage.get_statistics()["total_sessions"] == 4


@pytest.mark.parametrize("index", ["intact", "cut"])
def test_a_session_whose_results_are_a_list_is_skipped_and_the_rest_are_sent(tmp_path, ledger, index):
    """covate never writes this; a file edited by hand or written by another tool can hold it."""
    stub = ledger(200)
    one, two = make_project(tmp_path, "one"), make_project(tmp_path, "two")
    save_in_order(one, ["session_a", "session_b", "session_c"])
    ids = save_sessions(two, 1)
    files = {e["session_id"]: e["filename"] for e in SessionStorageManager(one).list_sessions()}
    session_file = Path(one) / ".mcp-sidecar" / "sessions" / files["session_b"]
    record = json.loads(session_file.read_text(encoding="utf-8"))
    record["results"] = [1]
    session_file.write_text(json.dumps(record), encoding="utf-8")
    if index == "cut":
        cut_the_index(one)
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    run = run_sync(one, two, cwd=str(tmp_path), env_extra=env)

    assert "Traceback" not in run.stderr, run.stderr
    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == sorted(["session_a", "session_c", *ids])
    assert run.stderr.count(f"Skipped 1 session in {one}: its file could not be read as a Covate quiz.") == 1
    as_json = run_sync("--json", one, two, cwd=str(tmp_path), env_extra=env)
    assert json.loads(as_json.stdout) == {"synced": 3, "failed": 0, "errors": [], "unreadable": 1}


def test_a_session_whose_score_is_not_a_number_is_listed_once_when_the_index_is_rebuilt(tmp_path):
    project = make_project(tmp_path)
    save_in_order(project, ["session_a"])
    (entry,) = SessionStorageManager(project).list_sessions()
    session_file = Path(project) / ".mcp-sidecar" / "sessions" / entry["filename"]
    record = json.loads(session_file.read_text(encoding="utf-8"))
    record["results"]["quiz_score"] = "1"
    session_file.write_text(json.dumps(record), encoding="utf-8")
    cut_the_index(project)

    assert [e["filename"] for e in SessionStorageManager(project).list_sessions()] == [entry["filename"]]


def test_a_macos_attributes_file_is_not_taken_for_a_session_when_the_index_is_rebuilt(tmp_path, ledger):
    """On a volume that cannot hold extended attributes (exFAT, SMB), macOS writes them to "._<name>"."""
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b"])
    folder = Path(project) / ".mcp-sidecar" / "sessions"
    for name in os.listdir(folder):
        (folder / f"._{name}").write_bytes(b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        ")
    cut_the_index(project)

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert json.loads(run.stdout) == {"synced": 2, "failed": 0, "errors": []}


def test_a_temp_file_left_by_a_killed_save_is_not_taken_for_a_session(tmp_path, monkeypatch):
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b"])
    folder = Path(project) / ".mcp-sidecar" / "sessions"
    before = set(os.listdir(folder))

    def killed(source, target):
        raise KeyboardInterrupt

    # Killed between writing its temp file and swapping it in: the temp file stays.
    with monkeypatch.context() as patch:
        patch.setattr(serializers, "_discard", lambda path: None)
        patch.setattr(serializers.os, "replace", killed)
        with pytest.raises(KeyboardInterrupt):
            save_in_order(project, ["session_c"])
    assert len(set(os.listdir(folder)) - before) == 1  # the temp file
    cut_the_index(project)

    listed = [e["session_id"] for e in SessionStorageManager(project).list_sessions()]
    assert sorted(listed) == ["session_a", "session_b"]


def test_a_session_deleted_through_covate_stays_deleted_when_the_index_is_rebuilt(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b", "session_c"])
    assert SessionStorageManager(project).delete_session("session_b")
    cut_the_index(project)

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == ["session_a", "session_c"]


@pytest.mark.parametrize(
    "spoil",
    [
        cut_inside_a_character,
        listing_b_as(lambda sessions, i: sessions.__setitem__(i, None)),
        totals_as(lambda stats: stats.__setitem__("total_sessions", "2")),
    ],
    ids=["cut-inside-a-utf8-character", "an-entry-that-is-null", "a-count-that-is-text"],
)
def test_covate_sync_does_not_write_an_index_it_cannot_use_as_written(tmp_path, ledger, spoil):
    """Rebuilt or recounted in memory only: a save landing between a read and a write by covate sync would be lost."""
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b"])
    index_file = Path(project) / ".mcp-sidecar" / "sessions" / "index.json"
    index_file.write_bytes(spoil(index_file.read_text(encoding="utf-8")))
    before = index_file.read_bytes()

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == ["session_a", "session_b"]
    assert index_file.read_bytes() == before


def test_no_token_exits_2_and_points_at_the_dashboard(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    save_sessions(project, 1)

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url}, stdin="")

    assert run.returncode == 2
    assert f"{stub.url}/dashboard" in run.stderr
    assert stub.requests == []


@pytest.mark.parametrize(
    "status, says",
    [(403, "did not accept this sync token"), (401, "did not accept this sync token"), (429, "after the hour"), (503, "not taking sessions")],
)
def test_an_answer_every_session_would_get_stops_the_run_at_the_first(tmp_path, ledger, status, says):
    stub = ledger(status)
    project = make_project(tmp_path)
    save_sessions(project, 3)
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    run = run_sync(cwd=project, env_extra=env)
    assert run.returncode == 1
    assert len(stub.requests) == 1
    assert says in run.stderr and "Stopped there" in run.stderr

    as_json = run_sync("--json", cwd=project, env_extra=env)
    assert json.loads(as_json.stdout)["not_sent"] == 2


def test_a_refused_token_in_the_first_project_is_not_tried_on_the_second(tmp_path, ledger):
    stub = ledger(403)
    first = make_project(tmp_path, "one")
    second = make_project(tmp_path, "two")
    first_ids = save_sessions(first, 2)
    save_sessions(second, 51)  # more than list_sessions() returns by default
    env = {"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN}

    run = run_sync(first, second, cwd=str(tmp_path), env_extra=env)

    assert run.returncode == 1
    assert len(stub.requests) == 1
    assert stub.requests[0]["body"]["client_id"] in first_ids
    assert "did not accept this sync token" in run.stderr and "Stopped there" in run.stderr

    stub.requests.clear()
    as_json = run_sync("--json", first, second, cwd=str(tmp_path), env_extra=env)
    assert len(stub.requests) == 1
    result = json.loads(as_json.stdout)
    # The other session in the first project and all 51 in the second.
    assert (result["synced"], result["failed"], result["not_sent"]) == (0, 1, 52)


def test_a_stop_counts_only_the_sessions_whose_files_are_there(tmp_path, ledger):
    stub = ledger(403)
    first = make_project(tmp_path, "a")
    gone = make_project(tmp_path, "g")
    last = make_project(tmp_path, "c")
    first_ids = save_sessions(first, 3)
    delete_session_file(first, first_ids[0])  # the oldest, so not the one tried first
    for session_id in save_sessions(gone, 1):
        delete_session_file(gone, session_id)
    save_sessions(last, 3)

    run = run_sync("--json", first, gone, last, cwd=str(tmp_path), env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 1
    assert len(stub.requests) == 1
    result = json.loads(run.stdout)
    # One more in the first project and the three in the last; the two deleted files are not counted.
    assert (result["synced"], result["failed"], result["not_sent"]) == (0, 1, 4)


def test_a_stop_after_an_emptied_project_counts_the_projects_after_the_stop(tmp_path, ledger):
    stub = ledger(403)
    emptied = make_project(tmp_path, "e")
    first = make_project(tmp_path, "a")
    second = make_project(tmp_path, "b")
    save_sessions(emptied, 1)
    empty_the_index(emptied)
    save_sessions(first, 2)
    save_sessions(second, 3)

    run = run_sync("--json", emptied, first, second, cwd=str(tmp_path), env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 1
    assert len(stub.requests) == 1
    result = json.loads(run.stdout)
    # The other session in the first project and the three in the second: the emptied project,
    # listed before them, has none.
    assert (result["synced"], result["failed"], result["not_sent"]) == (0, 1, 4)


def test_a_project_with_more_than_fifty_sessions_sends_them_all(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    ids = save_sessions(project, 51)  # more than list_sessions() returns by default

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == sorted(ids)
    assert f"Sent 51 quiz sessions to {stub.url}" in run.stdout


def test_the_python_m_form_sends_more_than_fifty_sessions(tmp_path, monkeypatch):
    project = make_project(tmp_path)
    ids = save_sessions(project, 51)
    sent = []
    monkeypatch.setattr(platform_sync, "_post", lambda url, token, body: sent.append(body["client_id"]) or (True, "{}"))

    result = platform_sync.sync_all(project, "https://ledger.example", TOKEN)

    assert result == {"synced": 51, "failed": 0, "errors": []}
    assert sorted(sent) == sorted(ids)


def test_a_project_whose_every_session_is_refused_is_not_called_empty(tmp_path, ledger):
    stub = ledger(400)
    project = make_project(tmp_path)
    save_sessions(project, 2)

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 1
    assert len(stub.requests) == 2
    assert "2 sessions not sent" in run.stderr
    assert "No quiz sessions to send" not in run.stdout + run.stderr


def test_a_saved_answer_outside_a_to_z_does_not_stop_the_run(tmp_path, ledger):
    """Sessions saved before learning_session checked answers can hold one like "ß"."""
    stub = ledger(200)
    project = make_project(tmp_path)
    storage = SessionStorageManager(project)
    for session_id, answer in (("s_yes", "yes"), ("s_sharp", "ß"), ("s_no", "no")):
        storage.save_session(
            session_id=session_id,
            session_data={"summary": session_id, "quizzes": [{"question": "Q?", "options": ["yes", "no"], "answer": answer, "explanation": "b"}]},
            quiz_score=0,
            answers=[{"question": 0, "answer": "A"}],
        )

    run = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert f"Sent 3 quiz sessions to {stub.url}" in run.stdout
    sent = {r["body"]["client_id"]: r["body"]["answers"][0] for r in stub.requests}
    assert sorted(sent) == ["s_no", "s_sharp", "s_yes"]
    # Sent as written, with correctness unknown, like any answer that names no option.
    assert (sent["s_sharp"]["correct_answer"], sent["s_sharp"]["is_correct"]) == ("ß", None)


def test_an_answer_of_more_digits_than_python_reads_does_not_stop_the_run(tmp_path, ledger):
    """int() refuses more than 4300 digits. covate never saves such an answer; a hand-edited file can."""
    stub = ledger(200)
    project = make_project(tmp_path)
    storage = SessionStorageManager(project)
    long = "1" * 5000
    zeros = "0" * 4999 + "1"
    for session_id, answer, pick in (
        ("s_long_answer", long, "A"),
        ("s_long_pick", "yes", long),
        ("s_zeros", zeros, zeros),
        ("s_plain", "yes", "A"),
    ):
        storage.save_session(
            session_id=session_id,
            session_data={"summary": session_id, "quizzes": [{"question": "Q?", "options": ["yes", "no"], "answer": answer, "explanation": "b"}]},
            quiz_score=0,
            answers=[{"question": 0, "answer": pick}],
        )

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert "Traceback" not in run.stderr, run.stderr
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"synced": 4, "failed": 0, "errors": []}
    sent = {r["body"]["client_id"]: r["body"]["answers"][0] for r in stub.requests}
    assert sorted(sent) == ["s_long_answer", "s_long_pick", "s_plain", "s_zeros"]
    # Too long to be an index: sent as written, with correctness unknown.
    assert (sent["s_long_answer"]["correct_answer"], sent["s_long_answer"]["is_correct"]) == (long, None)
    assert (sent["s_long_pick"]["user_answer"], sent["s_long_pick"]["is_correct"]) == (long, None)
    # Leading zeros dropped, as the quiz page and the ledger read it: option 1.
    assert (sent["s_zeros"]["correct_answer"], sent["s_zeros"]["user_answer"], sent["s_zeros"]["is_correct"]) == ("no", "no", True)


def nested(depth: int) -> list:
    """A list nested `depth` deep, built without recursion."""
    value: list = []
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize("where", ["focus_areas", "options"])
def test_a_value_too_deep_to_send_is_counted_and_the_rest_are_sent(tmp_path, ledger, monkeypatch, where):
    """A file nested almost as deep as json reads loads, then str() or json.dumps recurses too far.

    The depth at which that happens depends on the Python version and the stack, so the record
    is handed over in memory: an option's str() and the body's json.dumps (the topic is the
    first focus area) both go past the limit.
    """
    stub = ledger(200)
    project = make_project(tmp_path)
    save_in_order(project, ["session_a", "session_b", "session_c"])
    load_session = SessionStorageManager.load_session

    def load_with_a_deep_value(self, session_id):
        record = load_session(self, session_id)
        if session_id == "session_b":
            if where == "focus_areas":
                record["focus_areas"] = [nested(200_000)]
            else:
                record["quizzes"][0]["options"] = ["yes", nested(200_000)]
        return record

    monkeypatch.setattr(SessionStorageManager, "load_session", load_with_a_deep_value)

    summary, stopped = platform_sync._sync_project(project, stub.url, TOKEN)

    assert (summary, stopped) == ({"synced": 2, "failed": 0, "errors": [], "unreadable": 1}, False)
    assert sorted(r["body"]["client_id"] for r in stub.requests) == ["session_a", "session_c"]


def test_an_unreachable_ledger_stops_the_run_at_the_first(tmp_path):
    with socket.socket() as s:  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{s.getsockname()[1]}"
    project = make_project(tmp_path)
    save_sessions(project, 3)

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": closed, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 1
    result = json.loads(run.stdout)
    assert (result["synced"], result["failed"], result["not_sent"]) == (0, 1, 2)
    human = run_sync(cwd=project, env_extra={"COVATE_SYNC_URL": closed, "COVATE_SYNC_TOKEN": TOKEN})
    assert f"Could not reach {closed}" in human.stderr


def test_a_refusal_of_one_session_does_not_stop_the_others(tmp_path, ledger):
    stub = ledger(400, 200)
    project = make_project(tmp_path)
    save_sessions(project, 3)

    run = run_sync("--json", cwd=project, env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 1
    assert len(stub.requests) == 3
    result = json.loads(run.stdout)
    assert (result["synced"], result["failed"]) == (2, 1)
    assert "not_sent" not in result


def test_several_projects_in_one_run(tmp_path, ledger):
    stub = ledger(200)
    with_quizzes = make_project(tmp_path, "one")
    without = make_project(tmp_path, "two")
    ids = save_sessions(with_quizzes, 2)

    run = run_sync(with_quizzes, without, cwd=str(tmp_path), env_extra={"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    assert run.returncode == 0, run.stderr
    assert sorted(r["body"]["client_id"] for r in stub.requests) == sorted(ids)
    assert f"(No quizzes saved in {without}.)" in run.stdout


def test_the_ledger_is_covate_org_unless_told_otherwise(tmp_path, monkeypatch, capsys):
    project = make_project(tmp_path)
    save_sessions(project, 1)
    sent_to = []
    monkeypatch.delenv("COVATE_SYNC_URL", raising=False)
    monkeypatch.setenv("COVATE_SYNC_TOKEN", TOKEN)
    monkeypatch.setattr(platform_sync, "_post", lambda url, token, body: sent_to.append(url) or (True, "{}"))

    assert platform_sync.cli([project]) == 0
    assert sent_to == ["https://covate.org"]

    monkeypatch.setenv("COVATE_SYNC_URL", "https://ledger.example/")
    assert platform_sync.cli([project]) == 0
    assert sent_to[-1] == "https://ledger.example"


def test_the_older_python_m_form_still_prints_json(tmp_path, ledger):
    stub = ledger(200)
    project = make_project(tmp_path)
    save_sessions(project, 2)
    env = {k: v for k, v in os.environ.items() if not k.startswith("COVATE_SYNC_")}
    env.update({"COVATE_SYNC_URL": stub.url, "COVATE_SYNC_TOKEN": TOKEN})

    run = subprocess.run(
        [sys.executable, "-m", "covate.platform_sync", project],
        env=env, capture_output=True, text=True, timeout=60,
    )

    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"synced": 2, "failed": 0, "errors": []}
