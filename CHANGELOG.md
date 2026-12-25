# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.3.3] - 2026-12-26

### Fixed
- **`covate sync` sends a session only when its file gives the session id as text.** The ledger refused a `session_id` of `0` or `false` on every run (exit 1). It stored a list or an object under some other id: `["session_b"]` became `session_b` and overwrote that session. It stored a number or `true` as text, so `7` and `"7"`, or two whole numbers past 2**53, landed on one session. Such a file is now counted under `unreadable`, like a file with no id, the same way a rebuilt index already listed it by its file name. This takes back 1.3.2's "A `session_id` that is a number is still sent as before": a number, `true`, a list or an object is no longer sent. What that costs: a session synced earlier under such an id stays in the ledger as it was, later changes to its file are not sent, and each run says it skipped that file. covate itself always writes the id as text, so no file it wrote is skipped. (#107)

### Changed
- The 1.3.3 plugins run the 1.3.3 release commit.

## [1.3.2] - 2026-12-26

### Fixed
- **Saving or deleting a session no longer stops halfway on an index whose totals are not numbers.** An `index.json` edited by hand or written by another tool can hold a total that is text, null, a list, `true` or missing, or an entry whose score or time is not a number. Saving through the MCP used to write the session file and then stop, so the index never listed that session; deleting removed the file and then stopped, so the index kept listing it; a total of `true` was counted on from 1. When a total is missing or not a number, the three totals are now counted again from the entries, in memory, the way a rebuilt index is: the next save writes them, and `covate sync` still never writes the index. Deleting works out what comes off the totals before it removes the file, taking a score or time that is not a number as 0, and `recalculate_statistics` counts the same way. An index covate wrote itself is used as written. (#104)
- **`covate sync` counts a session file with no session id as one it could not read.** A file whose own `session_id` is missing, null or empty was sent without an id when the index was intact, so the ledger answered 400 "client_id required" and every run reported a failure and exited 1; after a rebuild it was neither sent nor counted, and the index was rebuilt again on every read. Such a session is now skipped and counted under `unreadable`, and a rebuilt index lists it by its file name. A `session_id` that is a number is still sent as before. (#104)

### Changed
- The 1.3.2 plugins run the 1.3.2 release commit.

## [1.3.1] - 2026-12-25

### Fixed
- **`covate sync` no longer stops at a session file it cannot read.** A file cut short (also inside a multi-byte character), valid JSON that is not a session object, a record whose fields are not the shape covate writes (`results` a list, `quizzes` not a list, and so on), an answer of more than 4300 digits, or a file nested deeper than Python's JSON reader allows used to end the run with a traceback, sending nothing after it in that project or the ones after it. Such a session is now skipped and the run goes on: each project with any prints "Skipped N sessions in <project>: their files could not be read as Covate quizzes." to stderr, and `--json` reports their total as `unreadable`, also when the run stops early. The exit code is unchanged. covate never writes these files itself; a file edited by hand, cut short by a crash, or written by another tool can be one. (#96, #97, #99, #100)
- **A session index that cannot be used is rebuilt from the session files instead of starting empty.** An `index.json` that is cut short, is not an object, lacks its session list or statistics, or lists an entry whose id or file name is not text used to make `covate sync` say there was nothing to send (or stop with a traceback), and the next save wrote an index listing only the new session. The index is now rebuilt in memory, newest session first, and lists the sessions whose file cannot be read too, so they are counted; the next save writes it, and `covate sync` itself never does. A session deleted through covate stays deleted, and an index in the older long-key form is still used as written. (#97, #98, #101)
- **Session files, the index and project meta are saved whole.** Each is written to a temporary file next to it and swapped in, so a process killed mid-write leaves the old file instead of one cut short. On Windows, when another process holds the file open, the save is retried for about 0.4 s and then written in place, as before. (#97)
- `learning_session` refuses an answer of more than 4300 digits with its usual message instead of a Python error. Leading zeros are dropped the way the quiz page and the ledger drop them, and the answer cases the three share gain "10", "00" and very long digit strings, so all three still read every answer alike. (#96, #100, #101)

### Changed
- The 1.3.1 plugins run the 1.3.1 release commit.

## [1.3.0] - 2026-12-24

### Added
- **`covate sync`** sends the quizzes saved in a project to the learning ledger, from whichever copy of Covate is installed (`uvx --from git+https://github.com/SunflowersLwtech/covate covate sync` for the Claude Code plugin and other uv users). The ledger defaults to covate.org; the token is asked for without echoing (or read from `COVATE_SYNC_TOKEN`, or one line on stdin) and never stored. It checks the folder has quizzes before asking for anything, says how to get a first one if not (or that there is nothing to send, when every saved session was deleted or its file is gone), and stops at the first answer every other session would get too (a refused token, the hourly limit, an unreachable ledger) instead of trying all 200, or the next project; with `--json`, `not_sent` counts the sessions in the projects it did not reach as well, and never a session whose file is gone. `python -m covate.platform_sync` still works and still prints JSON. (#86, #92, #93)

### Changed
- **`learning_session` no longer makes up questions.** Without `quizzes` it used to match keywords in the summary to one of seven fixed sets ("What is the main purpose of this change? … D) All of the above"), which is what a new user saw whenever the agent did not write its own. Now it opens nothing and answers `{"status": "needs_quizzes"}` asking the agent to write three questions about the change. The `quizzes` parameter has a schema the agent can read (`question`, `options` 2–6, `answer` as text, letter or index, `explanation`, extra keys kept), and a malformed question is refused before the page opens. (#85)
- **`covate@covate` no longer includes the MCP server; run `/plugin install covate-mcp@covate` to keep it.** The Claude Code plugin is now two: `covate` (the review skill and its two commands, no server) and `covate-mcp` (the MCP server). `covate` is the one in Anthropic's plugin directory, which refuses servers that run on the user's computer from organizations it has not verified; `covate-mcp` is in this repository's marketplace only. Updating an existing `covate@covate` install drops the server without a message, and the server's tools are now named under `plugin:covate-mcp:covate`, so permission rules saved for the old name need adding again. (#79)
- Both plugins live under `plugins/` (the marketplace entries point there) and run one pinned commit of this repository with uvx instead of the plugin folder itself. The commands no longer pre-approve the shell. Each folder carries its own README (what runs, what is stored, what is sent) and license, and `covate`'s plugin.json links the privacy policy, terms, support and docs. The 1.3.0 plugins run the 1.3.0 release commit. (#77, #78, #80, #89)
- The quiz page opens dark in covate.org's palette instead of following the system setting (the theme button still switches, and a saved choice is kept), and the review page `covate review page` writes uses the same colours. (#72)

### Fixed
- **`learning_session` refuses a question whose answer names none of its options** (a letter past the last option, an index out of range, an empty string, the option's text without its "B) " label). The page used to open anyway, mark every choice wrong and show no right one, so the user scored 0. The error says which question and what its answer was; answers resolve by the same rule the quiz page and the ledger use. Also refused before the page opens: `true`/`false` as an answer (it was read as the second option) and a question or explanation that is only spaces or zero-width characters. (#91, #93)
- **A saved answer such as "ß" or "ﬁ" no longer stops `covate sync` with a Python error** (each upper-cases to two letters), and `learning_session` refuses one with its usual message. Answers are also trimmed the way the quiz page and the ledger trim them: a byte order mark around an answer is ignored and a control character is not, so all three read every answer alike. (#93)
- The quiz page's tooltips, "Click to copy" hint and "Loading..." placeholder follow the language picked (简中, 繁中), and `<html lang>` follows it too. (#67)
- The quiz page's favicon is covate.org's mark (a 2.8 KB PNG) instead of a 566 KB image of the old logo, and the MCP Registry entry lists that mark at 1024, 512, 192, 96 and 48 pixels. (#67, #68)

## [1.2.0] - 2026-10-27

### Added
- `server.json` for the official MCP Registry, and the `io.modelcontextprotocol.server.name` label on the container image the registry verifies
- A test that keeps `server.json`, the Dockerfile label, `pyproject.toml` and the package version consistent
- Claude Code plugin: `covate-review` skill, `/covate:review` and `/covate:review-record` commands, and a self-hosted marketplace manifest (no hooks).
- `covate review`: a local spaced-review ledger (`page`, `record`, `due`, `status`). Concepts come
  back after 1, 7 and 30 days, scored on each person's first answer only; quiz pages are written
  as FoldRender choice blocks and scored from `foldrender answers PAGE --json`. Offline, no model calls.

## [1.1.0] - 2026-01-21

### Added
- **Progressive Disclosure**: Added `rebuild_index()`, `rebuild_keywords()`, and `compact_index()` methods to DebugIndexManager
- **Session Index Rebuild**: Added `rebuild_index()` and `recalculate_statistics()` methods to SessionStorageManager
- **Backward Compatibility**: Session storage now supports both old and new compact key formats

### Changed
- **Token Optimization**: Reduced MCP schema tokens by ~56% (from ~1150 to ~500 tokens)
  - Simplified tool docstrings to one-line descriptions
  - Removed redundant Annotated/Field descriptions
  - Moved detailed rules to SERVER_INSTRUCTIONS (sent once)
- **Compact JSON**: Default `save_json_file()` now uses compact mode (no indentation)
- **Compact Index Keys**: Session index uses shortened keys (`sid`, `fn`, `ts`, `qs`, `t`, `sp`)
- **Debug Index**: Uses compact keys (`id`, `ts`, `et`, `tags`) and compact JSON storage

### Removed
- **get_system_info tool**: Removed low-frequency utility tool to reduce schema size

### Performance
- ~28% reduction in JSON file sizes (compact mode)
- ~56% reduction in MCP schema token consumption
- Lazy keyword index rebuilding for large projects

## [1.0.0] - 2026-01-18

### Added
- Initial release
- `learning_session` - Interactive WebUI quiz for learning from AI changes
- `debug_search` - Silent RAG search for past debug solutions
- `debug_record` - Silent recording of debug experiences
- `term_get` - Programming terminology learning
- `get_system_info` - System information utility
- Project-local storage in `.mcp-sidecar/` directory
- Cross-project knowledge base in `~/.config/mcp-sidecar/`
