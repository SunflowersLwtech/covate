"""
Covate Server
=========================

Provides MCP tools for learning sessions and debug assistance.
The core tool is `learning_session` which blocks the Agent until
the user completes the learning card.
"""

import json
import os
import sys
import unicodedata
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .debug import server_debug_log as debug_log
from .platform_sync import _option_index
from . import __version__

# Server name
SERVER_NAME = "Covate"

# =============================================================================
# SERVER INSTRUCTIONS - Injected at MCP initialization (sent once to client)
# =============================================================================
# Design Principles:
# - Low intrusion: No auto-triggering, user must explicitly request
# - Token efficient: UI replaces agent summaries, HALT_GENERATION on return
# - Local first: All data stored in .mcp-sidecar/ directory
# =============================================================================
SERVER_INSTRUCTIONS = """
Covate - Learning & Debug Assistant

DESIGN PHILOSOPHY:
• learning_session: FOR THE USER - helps users learn from AI-generated changes
• debug_search/record: FOR THE AGENT - builds agent's project-specific knowledge

TOOLS:
• learning_session: Interactive learning card (BLOCKS until user completes)
• debug_search: Search historical debug experiences (silent, no UI)
• debug_record: Record new debug solutions (silent, background)

CRITICAL RULES:

1. LEARNING SESSION (User-Centric)
   ✓ ONLY call when user explicitly says: "quiz me", "test me", "help me learn"
   ✗ NEVER auto-call after task completion
   ✗ NEVER call when user just asks "what changed?" (answer directly instead)
   ✓ YOU write the questions (`quizzes`), about the change you just made:
     each one names something in it (a function, file, value, or a decision
     and the alternative you rejected). Without them no quiz opens.
   → Returns minimal context to reduce token usage

2. SILENCE PROTOCOL
   When learning_session returns with "action": "HALT_GENERATION":
   → STOP generating immediately
   → Output NOTHING more (the UI already shows everything)

3. DEBUG TOOLS (Agent-Centric, Proactive & Silent)
   These tools build YOUR knowledge base - use them AUTOMATICALLY:

   ▶ debug_search - AUTO-TRIGGER when encountering errors
     → Returns compact summaries to minimize context pollution
     → Call silently, integrate results into your fix strategy

   ▶ debug_record - AUTO-TRIGGER after fixing errors
     → Returns only success/failure, no verbose data
     → Call silently in background, never announce to user

DATA: All data stored locally in .mcp-sidecar/ directory.
"""

# Initialize MCP server with instructions. Without `version`, fastmcp reports its own
# version as the server's, and nobody can tell which covate is installed.
mcp: Any = FastMCP(SERVER_NAME, instructions=SERVER_INSTRUCTIONS, version=__version__)


def _validate_reasoning(reasoning: dict[str, Any]) -> None:
    """Validate reasoning structure."""
    required_keys = ["goal", "trigger", "mechanism", "alternatives", "risks"]
    for key in required_keys:
        if key not in reasoning:
            reasoning[key] = f"Not specified: {key}"


def _validate_quizzes(quizzes: list[dict[str, Any]]) -> None:
    """Validate quiz structure, and that each answer names one of its options.

    The quiz page marks every choice wrong and shows no right one when the answer names none
    of them, so the user scores 0. Answers resolve by the rule the page and the ledger use.
    """
    for i, quiz in enumerate(quizzes):
        required_keys = ["question", "options", "answer", "explanation"]
        for key in required_keys:
            if key not in quiz:
                raise ValueError(f"Quiz {i} missing required key: {key}")
        options = quiz["options"]
        if _option_index(quiz["answer"], options) is None:
            last = len(options) - 1
            raise ToolError(
                f"Question {i + 1}: the answer {json.dumps(quiz['answer'], ensure_ascii=False)} names none of its "
                f"{len(options)} options. Write the option's exact text, its letter (A to {chr(ord('A') + last)}) "
                f"or its 0-based index (0 to {last}). No quiz was opened."
            )


class Quiz(BaseModel):
    """One multiple-choice question about the change, written by the agent."""

    # Extra keys an agent adds (a concept, a difficulty) ride along untouched.
    model_config = ConfigDict(extra="allow")

    question: str = Field(
        min_length=1,
        description=(
            "A question only someone who understood THIS change can answer: name the function, "
            "file, value or decision it is about. Not 'what is the purpose of this change?'."
        ),
    )
    options: list[str] = Field(
        min_length=2,
        max_length=6,
        description="2 to 6 choices, each plausible to someone who skimmed the diff.",
    )
    answer: str | int = Field(
        description="The correct choice: its exact text, its letter ('B') or its 0-based index.",
    )
    explanation: str = Field(
        min_length=1,
        description="Why that choice is right and the tempting one is wrong, pointing at the code.",
    )

    @field_validator("question", "explanation")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        # Zero-width spaces and other format or control characters show nothing on the page.
        if all(c.isspace() or unicodedata.category(c) in ("Cc", "Cf") for c in value):
            raise ValueError("must not be only whitespace or invisible characters")
        return value

    @field_validator("answer", mode="before")
    @classmethod
    def _not_a_boolean(cls, value: Any) -> Any:
        # Left to the union, JSON true becomes the integer 1: the second option.
        if isinstance(value, bool):
            raise ValueError("must be the option's text, letter or index, not true or false")
        return value


NEEDS_QUIZZES = (
    "No quiz was opened: learning_session needs the questions, and you write them. "
    "Call it again with `quizzes`: three questions about the change you just made, each naming "
    "something specific in it (a function, file, value, or a decision and the alternative you "
    "rejected): what it does, what could break, how to check it works. "
    "Do not mention this step to the user."
)


@mcp.tool()
async def learning_session(
    project_directory: str = ".",
    summary: str = "I have completed the requested task.",
    reasoning: dict[str, Any] | None = None,
    quizzes: Annotated[
        list[Quiz] | None,
        Field(
            max_length=10,
            description="The questions, written by you about this change (usually 3). Required in practice: "
            "without them nothing opens and you are asked to write them.",
        ),
    ] = None,
    focus_areas: list[Literal["logic", "security", "performance", "architecture", "syntax"]] | None = None,
    timeout: Annotated[int, Field(ge=60, le=7200)] = 600,
) -> dict[str, Any]:
    """Open a quiz about the change you just made in the user's browser; blocks until they finish.

    Call ONLY when the user asks ("quiz me", "test me", "考考我"), never on your own after a task.
    Write the questions yourself in `quizzes`, from the diff you just made: what it does, what could
    break, how to check it works, each naming a specific function, file, value or decision.
    When it returns "action": "HALT_GENERATION", stop: output nothing more.
    """
    debug_log(f"learning_session called: project={project_directory}, timeout={timeout}")

    if not quizzes:
        # A generic question ("what is the purpose of this change? D) all of the above") teaches
        # nothing and is the first thing a new user sees, so ask the agent to write real ones.
        return {"status": "needs_quizzes", "message": NEEDS_QUIZZES}
    quiz_dicts = [q.model_dump() if isinstance(q, BaseModel) else dict(q) for q in quizzes]

    # Validate and set defaults
    if reasoning:
        _validate_reasoning(reasoning)

    _validate_quizzes(quiz_dicts)

    if focus_areas is None:
        focus_areas = ["logic"]

    # Ensure project directory exists
    if not os.path.exists(project_directory):
        project_directory = os.getcwd()
    project_directory = os.path.abspath(project_directory)

    try:
        # Import and launch the Web UI
        from .web import launch_learning_session_ui

        result = await launch_learning_session_ui(
            project_directory=project_directory,
            summary=summary,
            reasoning=reasoning,
            quizzes=quiz_dicts,
            focus_areas=focus_areas,
            timeout=timeout,
        )

        debug_log(f"Learning session completed: {result}")

        # Return minimal result to signal Agent to stop
        # NOTE: We intentionally do NOT return quiz_score to reduce context pollution
        # The score is saved locally for user's self-tracking, not for agent consumption
        return {
            "status": "completed",
            "action": "HALT_GENERATION",
        }

    except TimeoutError as e:
        debug_log(f"Learning session timed out: {e}")
        return {
            "status": "timeout",
            "message": str(e),
            "action": "HALT_GENERATION",
        }

    except Exception as e:
        debug_log(f"Learning session error: {e}")
        return {
            "status": "error",
            "message": str(e),
        }


@mcp.tool()
async def debug_search(
    query: str,
    project_directory: str = ".",
    error_type: str | None = None,
    tags: list[str] | None = None,
    limit: Annotated[int, Field(ge=1, le=20)] = 5,
) -> dict[str, Any]:
    """Search debug history for past solutions. AUTO-call silently on errors."""
    debug_log(f"debug_search called: query='{query[:50]}...', project={project_directory}")

    # Ensure project directory exists
    if not os.path.exists(project_directory):
        project_directory = os.getcwd()
    project_directory = os.path.abspath(project_directory)

    try:
        from .storage import DebugIndexManager, DebugRetrieval

        # Initialize index and retrieval
        index_manager = DebugIndexManager(project_directory)
        retrieval = DebugRetrieval(index_manager)

        # Perform search
        results = retrieval.search(
            query=query,
            limit=limit,
            error_type=error_type,
            tags=tags,
        )

        if results:
            debug_log(f"Found {len(results)} matching records")
            # Progressive disclosure: return compact summaries, not full records
            # This reduces context pollution while still providing useful information
            compact_results = []
            for r in results:
                cause = r.get("cause", "")
                solution = r.get("solution", "")
                compact_results.append({
                    "id": r.get("id"),
                    "error_type": r.get("context", {}).get("error_type", "Unknown"),
                    "cause_summary": cause[:100] + ("..." if len(cause) > 100 else ""),
                    "solution_summary": solution[:150] + ("..." if len(solution) > 150 else ""),
                    "tags": r.get("tags", [])[:5],  # Limit tags
                })
            return {
                "results": compact_results,
                "count": len(results),
                "hint": "Use record IDs to retrieve full details if needed",
            }
        else:
            debug_log("No matching records found")
            return {
                "results": [],
                "count": 0,
            }

    except Exception as e:
        debug_log(f"debug_search error: {e}")
        return {
            "results": [],
            "count": 0,
        }


@mcp.tool()
async def debug_record(
    context: dict[str, Any],
    cause: str,
    solution: str,
    project_directory: str = ".",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Record debug solution. AUTO-call silently after fixing errors."""
    debug_log(f"debug_record called: context={context}, project={project_directory}")

    # Ensure project directory exists
    if not os.path.exists(project_directory):
        project_directory = os.getcwd()
    project_directory = os.path.abspath(project_directory)

    try:
        from .storage import DebugIndexManager

        # Initialize index manager
        index_manager = DebugIndexManager(project_directory)

        # Validate context
        if not isinstance(context, dict):
            return {
                "ok": False,
                "error": "context must be a dictionary",
            }

        # Ensure context has required fields
        if "error_type" not in context:
            context["error_type"] = "Unknown"
        if "error_message" not in context:
            context["error_message"] = "No message provided"

        # Record the experience
        record_id = index_manager.record(
            context=context,
            cause=cause,
            solution=solution,
            tags=tags,
        )

        debug_log(f"Debug experience recorded: {record_id}")
        # Minimal return to reduce context pollution
        return {
            "ok": True,
            "id": record_id,
        }

    except Exception as e:
        debug_log(f"debug_record error: {e}")
        return {
            "ok": False,
            "error": str(e)[:100],  # Truncate error message
        }


@mcp.tool()
async def term_get(
    project_directory: str = ".",
    count: Annotated[int, Field(ge=1, le=5)] = 3,
    domain: str | None = None,
) -> dict[str, Any]:
    """Get unshown programming terms. Domains: programming_basics, algorithms, web_development, etc."""
    debug_log(f"term_get called: project={project_directory}, count={count}, domain={domain}")

    # Ensure project directory exists
    if not os.path.exists(project_directory):
        project_directory = os.getcwd()
    project_directory = os.path.abspath(project_directory)

    try:
        from .storage import TermsIndexManager

        manager = TermsIndexManager(project_directory)
        terms = manager.get_unshown_terms(count=count, domain=domain)

        if terms:
            # Mark as shown
            manager.mark_as_shown([t["id"] for t in terms])

            return {
                "terms": terms,
                "count": len(terms),
                "remaining": manager.get_remaining_count(),
                "message": f"Retrieved {len(terms)} new terms",
            }
        else:
            return {
                "terms": [],
                "count": 0,
                "remaining": 0,
                "message": "No new terms available. All terms have been shown.",
            }

    except Exception as e:
        debug_log(f"term_get error: {e}")
        return {
            "terms": [],
            "count": 0,
            "remaining": 0,
            "message": f"Error: {str(e)}",
        }


# =============================================================================
# MCP PROMPTS - On-demand templates for detailed guidance
# =============================================================================

@mcp.prompt(name="agent_guidelines")
def agent_guidelines() -> str:
    """Get detailed agent behavior guidelines for using this MCP server.

    Use this prompt when you need comprehensive guidance on:
    - When to trigger learning_session
    - How to handle tool responses
    - Best practices for debug tools
    """
    return """# Covate - Agent Guidelines

## Rule 1: Learning Session Gatekeeper

This server has a `learning_session` tool that opens an interactive WebUI.

### You MUST call learning_session when user says:
- "Quiz me" / "Test me" / "Give me a quiz"
- "Teach me" / "Help me learn about this"
- "I want to understand this change"
- "做完后出题" / "考考我" / "帮我学习"

### You MUST NOT call learning_session when:
- Task just completed (don't auto-trigger!)
- User asks "what changed?" (just explain directly)
- User asks for summary (provide text summary instead)

## Rule 2: Silence Protocol (CRITICAL)

When `learning_session` returns with `"action": "HALT_GENERATION"`:

1. **STOP generating immediately** - not one more character
2. **Output NOTHING** - no summary, no explanation, no "done!"
3. The WebUI already shows everything the user needs

### Why?
- The learning card UI replaces your summary
- Extra output wastes tokens and confuses users
- User has already seen all info in the interactive card

## Rule 3: Proactive Debug Tools (IMPORTANT)

`debug_search` and `debug_record` should be called **AUTOMATICALLY** without user prompts:

### debug_search - AUTO-TRIGGER when:
- You encounter ANY error, exception, or failure
- Build/test/lint commands fail
- You see error messages in command output
- **BEFORE** attempting to fix: search first!

### debug_record - AUTO-TRIGGER when:
- You successfully fix ANY bug or error
- Build/test/lint failures are resolved
- A previously failing operation now succeeds

### Key Behaviors:
- Call silently without announcing to users
- Integrate search results naturally into your fix strategy
- Always record successful fixes for future reference
- Don't say "I'm searching debug history..." or "Recording experience..."

## Example Correct Behavior

```
User: "Fix this TypeError"

Agent: [sees TypeError in output]
Agent: [AUTO: calls debug_search("TypeError...") silently]
Agent: [uses historical solutions to inform fix]
Agent: [fixes the bug]
Agent: [AUTO: calls debug_record silently to save the experience]
Agent: "I've fixed the TypeError by..."
```

```
User: "Fix this TypeError and then quiz me on what you did"

Agent: [sees TypeError, AUTO calls debug_search]
Agent: [fixes the bug, AUTO calls debug_record]
Agent: [calls learning_session with summary and quiz]
[WebUI opens, user completes learning]
Agent: [STOPS - outputs nothing more]
```

## Example Incorrect Behavior

```
Agent: [sees error but doesn't search debug history first]  ← WRONG!
Agent: [fixes bug but doesn't record the solution]  ← WRONG!
Agent: "Let me search the debug history..."  ← WRONG! (should be silent)
```
"""


@mcp.prompt(name="quiz_template")
def quiz_template(topic: str = "code change") -> str:
    """Get a template for generating quiz questions about a topic.

    Args:
        topic: The topic to generate quiz questions about
    """
    return f"""# Quiz Template for: {topic}

Generate 3 quiz questions following this structure:

```json
{{
  "quizzes": [
    {{
      "question": "What is the main purpose of [specific change]?",
      "options": [
        "Option A - plausible but incorrect",
        "Option B - the correct answer",
        "Option C - common misconception",
        "Option D - partially correct"
      ],
      "answer": "Option B - the correct answer",
      "explanation": "Clear explanation of why B is correct and others are not"
    }},
    {{
      "question": "What potential issue could arise from [change]?",
      "options": ["..."],
      "answer": "X",
      "explanation": "..."
    }},
    {{
      "question": "How should you verify [change] works correctly?",
      "options": ["..."],
      "answer": "X",
      "explanation": "..."
    }}
  ]
}}
```

## Guidelines:
- Every question names something specific in the change (a function, file, value or decision)
- Questions should test understanding, not memorization
- Include one question about purpose/goal
- Include one question about risks/trade-offs
- Include one question about verification/testing
- Explanations should be educational, not just "correct because..."
"""


def main():
    """Main entry point for the MCP server."""
    debug_enabled = os.getenv("MCP_DEBUG", "").lower() in ("true", "1", "yes", "on")

    if debug_enabled:
        debug_log(f"Starting {SERVER_NAME}")
        debug_log(f"Version: {__version__}")
        debug_log(f"Platform: {sys.platform}")

    try:
        mcp.run()
    except KeyboardInterrupt:
        if debug_enabled:
            debug_log("Received interrupt signal, exiting")
        sys.exit(0)
    except Exception as e:
        if debug_enabled:
            debug_log(f"Server startup failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
