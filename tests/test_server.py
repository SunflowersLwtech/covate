"""In-process tests for the Covate MCP server.

No network beyond the loopback web UI that learning_session itself starts, and no
subprocess: the server runs inside the test through fastmcp's in-memory transport.
"""

import json
import re
import threading
from pathlib import Path
import time
import webbrowser
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastmcp.exceptions import ToolError

import covate.web
from covate import __version__
from covate.server import SERVER_NAME, _validate_quizzes
from covate.storage import DebugRetrieval, SessionStorageManager

EXPECTED_TOOLS = {"learning_session", "debug_search", "debug_record", "term_get"}
EXPECTED_PROMPTS = {"agent_guidelines", "quiz_template"}
SUBMIT_DEADLINE_S = 20
ANSWER_CASES = json.loads((Path(__file__).parent / "fixtures" / "answer_cases.json").read_text(encoding="utf-8"))["cases"]

# What an agent following the tool's schema writes: questions about this change. The
# extra "concept" key is one an agent may add; the schema lets it through.
QUIZZES = [
    {
        "question": "Why does parse_header() now return None instead of raising on an empty line?",
        "options": ["Callers treat None as end of headers", "Raising was too slow", "Python 3.12 requires it"],
        "answer": "Callers treat None as end of headers",
        "explanation": "read_headers() loops until parse_header() returns None.",
        "concept": "sentinel return values",
    },
    {
        "question": "What breaks if a header line is only whitespace?",
        "options": ["Nothing, strip() makes it empty", "The parser crashes", "The header is duplicated"],
        "answer": 0,
        "explanation": "The line is stripped before the empty check.",
    },
]


def _schema(tool):
    # fastmcp 4 / MCP SDK 2 renamed inputSchema to input_schema; fastmcp 2 only has the old name.
    return getattr(tool, "input_schema", None) or tool.inputSchema


async def _tools(client):
    return {t.name: t for t in await client.list_tools()}


# --- startup and discovery ----------------------------------------------------


async def test_server_initializes(client):
    # fastmcp 4 may negotiate the modern server/discover handshake, which leaves
    # initialize_result as None; server_info/instructions are the era-neutral accessors.
    if hasattr(client, "server_info"):
        info, instructions = client.server_info, client.instructions
    else:
        init = client.initialize_result
        info, instructions = init.serverInfo, init.instructions
    assert info.name == SERVER_NAME
    # covate's own version, not the fastmcp version underneath it.
    assert info.version == __version__
    assert "learning_session" in (instructions or "")


async def test_lists_expected_tools(client):
    assert set(await _tools(client)) == EXPECTED_TOOLS


async def test_tool_schemas(client):
    tools = await _tools(client)

    learning = _schema(tools["learning_session"])
    assert learning["type"] == "object"
    assert learning.get("required", []) == []
    props = learning["properties"]
    assert set(props) == {"project_directory", "summary", "reasoning", "quizzes", "focus_areas", "timeout"}
    assert props["timeout"]["minimum"] == 60
    assert props["timeout"]["maximum"] == 7200
    focus_items = next(v["items"] for v in props["focus_areas"]["anyOf"] if v.get("type") == "array")
    assert set(focus_items["enum"]) == {"logic", "security", "performance", "architecture", "syntax"}
    # The agent writes the questions, so the schema it reads has to say what a question is.
    quizzes = next(v for v in props["quizzes"]["anyOf"] if v.get("type") == "array")
    assert quizzes["maxItems"] == 10
    quiz = quizzes["items"]
    assert set(quiz["required"]) == {"question", "options", "answer", "explanation"}
    assert quiz["properties"]["options"]["minItems"] == 2
    assert quiz["properties"]["options"]["maxItems"] == 6
    # Blank text is refused either way; the schema is what tells the agent before it tries.
    assert quiz["properties"]["question"]["minLength"] == 1
    assert quiz["properties"]["explanation"]["minLength"] == 1
    assert all(quiz["properties"][k].get("description") for k in quiz["required"])
    assert "you" in props["quizzes"]["description"].lower()
    assert "quizzes" in tools["learning_session"].description

    search = _schema(tools["debug_search"])
    assert search["required"] == ["query"]
    assert search["properties"]["limit"]["minimum"] == 1
    assert search["properties"]["limit"]["maximum"] == 20

    record = _schema(tools["debug_record"])
    assert set(record["required"]) == {"context", "cause", "solution"}
    assert record["properties"]["context"]["type"] == "object"

    term = _schema(tools["term_get"])
    assert term.get("required", []) == []
    assert term["properties"]["count"]["minimum"] == 1
    assert term["properties"]["count"]["maximum"] == 5


async def test_lists_and_renders_prompts(client):
    assert {p.name for p in await client.list_prompts()} == EXPECTED_PROMPTS

    guidelines = await client.get_prompt("agent_guidelines")
    assert "Silence Protocol" in guidelines.messages[0].content.text

    template = await client.get_prompt("quiz_template", {"topic": "caching"})
    assert "Quiz Template for: caching" in template.messages[0].content.text


# --- local tools ----------------------------------------------------------------


async def test_debug_record_then_search(client, project_dir):
    recorded = await client.call_tool(
        "debug_record",
        {
            "context": {"error_type": "TypeError", "error_message": "NoneType is not subscriptable"},
            "cause": "Response body was None when the API returned 204",
            "solution": "Guard the parse with an explicit status check",
            "project_directory": project_dir,
            "tags": ["api", "parsing"],
        },
    )
    assert not recorded.is_error
    assert recorded.data["ok"] is True
    record_id = recorded.data["id"]
    assert isinstance(record_id, str) and record_id

    found = await client.call_tool("debug_search", {"query": "TypeError NoneType", "project_directory": project_dir})
    assert not found.is_error
    assert found.data["count"] == 1
    (hit,) = found.data["results"]
    assert hit["id"] == record_id
    assert hit["error_type"] == "TypeError"
    assert set(hit) == {"id", "error_type", "cause_summary", "solution_summary", "tags"}


@pytest.fixture
def search_outcomes(monkeypatch):
    """Record what DebugRetrieval.search did on each call: ("returned", value) or ("raised", exc).

    debug_search turns any exception into the same empty result an empty project
    gives, so the tool's output alone cannot tell the two apart.
    """
    outcomes = []
    original = DebugRetrieval.search

    def spy(self, *args, **kwargs):
        try:
            value = original(self, *args, **kwargs)
        except Exception as exc:
            outcomes.append(("raised", exc))
            raise
        outcomes.append(("returned", value))
        return value

    monkeypatch.setattr(DebugRetrieval, "search", spy)
    return outcomes


async def test_debug_search_empty_project(client, project_dir, search_outcomes):
    found = await client.call_tool("debug_search", {"query": "anything", "project_directory": project_dir})
    assert not found.is_error
    assert found.data == {"results": [], "count": 0}
    # The search itself ran and found nothing; it neither raised nor was skipped.
    assert search_outcomes == [("returned", [])]


async def test_term_get(client, project_dir):
    first = await client.call_tool("term_get", {"project_directory": project_dir, "count": 2})
    assert not first.is_error
    assert first.data["count"] == 2
    assert isinstance(first.data["remaining"], int)
    for term in first.data["terms"]:
        assert {"id", "domain", "term", "definition_en"} <= set(term)

    # Shown terms are remembered per project, so the next call returns new ones.
    second = await client.call_tool("term_get", {"project_directory": project_dir, "count": 2})
    assert {t["id"] for t in first.data["terms"]}.isdisjoint(t["id"] for t in second.data["terms"])


@pytest.mark.parametrize(
    ("tool", "args", "error"),
    [
        ("term_get", {"count": 0}, r"count\b.*greater_than_equal"),
        ("term_get", {"count": 6}, r"count\b.*less_than_equal"),
        ("debug_search", {"query": "q", "limit": 0}, r"limit\b.*greater_than_equal"),
        ("debug_search", {"query": "q", "limit": 21}, r"limit\b.*less_than_equal"),
        ("debug_search", {}, r"query\b.*missing_argument"),
        ("debug_record", {"cause": "c", "solution": "s"}, r"context\b.*missing_argument"),
        ("learning_session", {"timeout": 59}, r"timeout\b.*greater_than_equal"),
        ("learning_session", {"timeout": 7201}, r"timeout\b.*less_than_equal"),
        ("learning_session", {"focus_areas": ["vibes"]}, r"focus_areas\b.*literal_error"),
    ],
)
async def test_schema_bounds_are_enforced(client, project_dir, tool, args, error):
    # Rejected before the tool body runs, so learning_session never opens its UI here.
    with pytest.raises(ToolError, match=f"(?s){error}"):
        await client.call_tool(tool, {"project_directory": project_dir, **args})


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("term_get", {"count": 1}),
        ("term_get", {"count": 5}),
        ("debug_search", {"query": "q", "limit": 1}),
        ("debug_search", {"query": "q", "limit": 20}),
    ],
)
async def test_schema_bounds_accept_edges(client, project_dir, tool, args):
    result = await client.call_tool(tool, {"project_directory": project_dir, **args})
    assert not result.is_error


# --- learning_session: needs a person at a browser ------------------------------


@pytest.mark.parametrize("index", ["none-yet", "listing-a-session-as-null", "a-count-that-is-text"])
async def test_learning_session_completes_when_user_submits(client, project_dir, monkeypatch, index):
    """Stand in for the browser: submit through the local web UI's own endpoint."""
    earlier = []
    if index != "none-yet":
        # An index edited by hand or written by another tool: the save rebuilds it, or
        # counts its totals again, first.
        storage = SessionStorageManager(project_dir)
        storage.save_session(session_id="1700000000_earlier", session_data={"summary": "earlier", "quizzes": QUIZZES})
        written = json.loads(storage.index_file.read_text(encoding="utf-8"))
        if index == "listing-a-session-as-null":
            written["sessions"][0] = None
        else:
            written["statistics"]["total_sessions"] = "1"
        storage.index_file.write_text(json.dumps(written), encoding="utf-8")
        earlier = ["1700000000_earlier"]
    opened = []

    submit_errors = []

    def fake_open(url, *args, **kwargs):
        opened.append(url)
        parsed = urlparse(url)
        session_id = parse_qs(parsed.query)["session"][0]

        def submit():
            # The web UI starts in a thread with only a fixed 0.5s head start: retry
            # until it answers, well inside the test's 30s timeout.
            deadline = time.monotonic() + SUBMIT_DEADLINE_S
            while True:
                try:
                    httpx.post(
                        f"{parsed.scheme}://{parsed.netloc}/api/learning/submit",
                        json={"session_id": session_id, "answers": ["B", "D", "D"], "score": 3},
                        timeout=2,
                    ).raise_for_status()
                    return
                except httpx.TransportError as exc:
                    if time.monotonic() > deadline:
                        submit_errors.append(exc)
                        return
                    time.sleep(0.1)
                except Exception as exc:  # an HTTP error status will not fix itself
                    submit_errors.append(exc)
                    return

        threading.Thread(target=submit, daemon=True).start()
        return True

    monkeypatch.setattr(webbrowser, "open", fake_open)

    result = await client.call_tool(
        "learning_session",
        {"project_directory": project_dir, "summary": "Fixed a crash in the parser", "quizzes": QUIZZES, "timeout": 60},
    )
    assert submit_errors == []
    assert not result.is_error
    assert result.data == {"status": "completed", "action": "HALT_GENERATION"}
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:")
    # The save happens in a callback that only logs its errors, so check the file itself:
    # the agent's questions, extra keys included, are what the session kept.
    stored = SessionStorageManager(project_dir)
    entries = stored.list_sessions()
    assert len(entries) == 1 + len(earlier)
    record = stored.load_session(entries[0].get("sid") or entries[0].get("session_id"))
    assert [q["question"] for q in record["quizzes"]] == [q["question"] for q in QUIZZES]
    assert record["quizzes"][0]["concept"] == "sentinel return values"
    # The index the save wrote lists the earlier session as well as this one.
    written = json.loads(stored.index_file.read_text(encoding="utf-8"))
    assert [entry["sid"] for entry in written["sessions"]] == [*earlier, record["session_id"]]
    assert written["statistics"]["total_sessions"] == 1 + len(earlier)


@pytest.mark.timeout(120)
async def test_learning_session_without_browser_times_out_cleanly(client, project_dir, monkeypatch):
    """No browser can be opened and nobody answers: the call must end, not hang.

    The server does not detect a missing browser; it waits the timeout minus 5s
    (55s for the schema minimum of 60s) and reports it.
    """
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: False)

    result = await client.call_tool(
        "learning_session", {"project_directory": project_dir, "quizzes": QUIZZES, "timeout": 60}
    )
    assert not result.is_error
    assert result.data["status"] == "timeout"
    assert result.data["action"] == "HALT_GENERATION"
    assert "timeout" in result.data["message"].lower()


@pytest.mark.parametrize("quizzes", [None, []], ids=["omitted", "empty"])
async def test_learning_session_without_questions_asks_the_agent_for_them(client, project_dir, monkeypatch, quizzes):
    """No questions: open nothing, and tell the agent to write them (not a generic template)."""
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: opened.append(url) or True)

    args = {"project_directory": project_dir, "summary": "Added rate limiting to login", "timeout": 60}
    if quizzes is not None:
        args["quizzes"] = quizzes
    result = await client.call_tool("learning_session", args)

    assert not result.is_error
    assert opened == []
    assert result.data["status"] == "needs_quizzes"
    # Not a halt: the agent has to keep going and call again with questions.
    assert "action" not in result.data
    assert "quizzes" in result.data["message"]
    assert not (Path(project_dir) / ".mcp-sidecar" / "sessions" / "index.json").exists()


@pytest.fixture
def launches(monkeypatch):
    """Stand in for the quiz page: record each launch and return at once.

    A rejected call never gets here. Without this, a call that should have been rejected
    would open a real page and wait out its timeout instead of failing the assertion.
    """
    calls = []

    async def record(**kwargs):
        calls.append(kwargs)
        return {}

    monkeypatch.setattr(covate.web, "launch_learning_session_ui", record)
    return calls


@pytest.mark.parametrize(
    "quiz, error",
    [
        ({k: v for k, v in QUIZZES[0].items() if k != "explanation"}, r"explanation"),
        ({**QUIZZES[0], "options": ["only one"]}, r"options"),
        ({**QUIZZES[0], "question": ""}, r"question"),
        ({**QUIZZES[0], "question": "  \n\t"}, r"quizzes\.0\.question\b"),
        # Nothing a reader can see: zero-width and other format characters.
        ({**QUIZZES[0], "question": "\u200b"}, r"quizzes\.0\.question\b"),
        ({**QUIZZES[0], "question": " \u200b\u2060 "}, r"quizzes\.0\.question\b"),
        ({**QUIZZES[0], "explanation": ""}, r"quizzes\.0\.explanation\b"),
        ({**QUIZZES[0], "explanation": " "}, r"quizzes\.0\.explanation\b"),
        ({**QUIZZES[0], "explanation": "\ufeff"}, r"quizzes\.0\.explanation\b"),
        ({**QUIZZES[0], "options": [f"choice {n}" for n in range(7)], "answer": 0}, r"quizzes\.0\.options\b.*too_long"),
        # JSON true would otherwise be read as the integer 1: the second option.
        ({**QUIZZES[0], "answer": True}, r"quizzes\.0\.answer\b"),
    ],
    ids=[
        "no-explanation", "one-option", "empty-question", "blank-question", "zero-width-question",
        "invisible-question", "empty-explanation", "blank-explanation", "byte-order-mark-explanation",
        "seven-options", "boolean-answer",
    ],
)
async def test_learning_session_rejects_a_malformed_question_before_opening(client, project_dir, launches, quiz, error):
    with pytest.raises(ToolError, match=f"(?s){error}"):
        await client.call_tool("learning_session", {"project_directory": project_dir, "quizzes": [quiz], "timeout": 60})
    assert launches == []


@pytest.mark.parametrize(
    "question",
    [
        "Why does \u05dc\u05de\u05d4\u200f retry?",  # Hebrew with a right-to-left mark
        "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645 retry?",  # Persian with a zero-width non-joiner
        "Who is \U0001F468\u200d\U0001F469\u200d\U0001F467 here?",  # an emoji ZWJ sequence
    ],
    ids=["rtl-mark", "zwnj", "emoji-zwj"],
)
async def test_learning_session_opens_a_question_with_invisible_marks_inside_text(client, project_dir, launches, question):
    result = await client.call_tool(
        "learning_session", {"project_directory": project_dir, "quizzes": [{**QUIZZES[0], "question": question}], "timeout": 60}
    )
    assert result.data["status"] == "completed"
    (launch,) = launches
    assert launch["quizzes"][0]["question"] == question


async def test_learning_session_rejects_more_than_ten_questions(client, project_dir, launches):
    quizzes = [{**QUIZZES[1], "question": f"Question {n}?"} for n in range(11)]
    with pytest.raises(ToolError, match=r"(?s)\bquizzes\s.*too_long"):
        await client.call_tool("learning_session", {"project_directory": project_dir, "quizzes": quizzes, "timeout": 60})
    assert launches == []


async def test_learning_session_takes_six_options_and_ten_questions(client, project_dir, launches):
    quizzes = [{**QUIZZES[1], "options": [f"choice {k}" for k in range(6)], "answer": "F"}] * 10
    result = await client.call_tool("learning_session", {"project_directory": project_dir, "quizzes": quizzes, "timeout": 60})
    assert result.data["status"] == "completed"
    (launch,) = launches
    assert len(launch["quizzes"]) == 10


@pytest.mark.parametrize(
    "options, answer",
    [
        (["To spread load", "To go faster", "No reason"], "E"),
        (["A) Performance improvement", "B) Bug fix", "C) New feature"], "Bug fix"),
        (["To spread load", "To go faster", "No reason"], ""),
        (["To spread load", "To go faster", "No reason"], 7),
        (["To spread load", "To go faster", "No reason"], "选项五"),
        # Upper-cases to "SS": a letter outside A to Z, not a Python error.
        (["To spread load", "To go faster", "No reason"], "ß"),
    ],
    ids=[
        "letter-past-the-last-option", "text-without-its-label", "empty", "index-past-the-last-option",
        "chinese-text", "sharp-s",
    ],
)
async def test_learning_session_rejects_an_answer_that_names_no_option(client, project_dir, launches, options, answer):
    """Such a page marks every choice wrong and shows no right one, so the user scores 0.

    The error says which question and what it said, as it was written, and the letters and
    indexes that question has, so the agent can fix that one.
    """
    quizzes = [QUIZZES[0], {**QUIZZES[1], "options": options, "answer": answer}]
    said = re.escape(json.dumps(answer, ensure_ascii=False))
    with pytest.raises(
        ToolError,
        match=rf"Question 2\b.*\banswer {said} names none of its 3 options\. .*\(A to C\) or its 0-based index \(0 to 2\)",
    ):
        await client.call_tool("learning_session", {"project_directory": project_dir, "quizzes": quizzes, "timeout": 60})
    assert launches == []
    assert not (Path(project_dir) / ".mcp-sidecar" / "sessions" / "index.json").exists()


@pytest.mark.parametrize(
    "case", [c for c in ANSWER_CASES if c["options"]], ids=lambda c: f"{c['why']}: {c['value']!r:.40}"
)
def test_answer_check_follows_the_shared_rule(case):
    # The page and the ledger resolve answers by this rule; refuse exactly what it cannot resolve.
    quiz = {"question": "q", "options": case["options"], "answer": case["value"], "explanation": "e"}
    if case["index"] is None:
        with pytest.raises(ToolError, match=r"Question 1\b"):
            _validate_quizzes([quiz])
    else:
        _validate_quizzes([quiz])
