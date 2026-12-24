# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
