import { GITHUB, SITE } from "../lib/site";

export const dynamic = "force-static";

const BODY = `# Covate

> Covate turns AI-assisted coding into real understanding. An open-source MCP tool quizzes
> developers on their own code changes so they learn while they build; signing in with GitHub
> at covate.org syncs those sessions into a learning ledger they can review in the browser.
> Everything is free: the MCP is MIT-licensed, the ledger costs nothing, and there is no paid
> tier, subscription or checkout anywhere on the site.

## Public site
- Home: ${SITE}
- Learning Center: ${SITE}/learn

## What it is
- Free, open-source MCP server (${GITHUB}): the \`learning_session\` tool generates blocking,
  interactive quizzes from your recent code changes; \`debug_search\` gives project-level debug
  memory. Runs locally, no account required.
- Free learning ledger (${SITE}/dashboard): sign in with GitHub (device flow), reveal your sync
  token in the dashboard's "Sync token" section, then, in a project you have taken a quiz in, run
  \`covate sync\` and paste the token when it asks. With the Claude Code plugin, or anywhere uv is
  installed, that command is \`uvx --from git+${GITHUB} covate sync\`. It sends that project's
  sessions up and stores nothing. The ledger shows each synced session with its score, totals and
  running accuracy, and the topics you answer worst. You can reveal or rotate your sync token
  there at any time.
- Not built yet, so not offered: progress-over-time charts, spaced-repetition study plans,
  team/org accounts, and any paid plan.

## Which Covate this is
- This is Covate at ${SITE}, DUOCODE TECHNOLOGY's own open-source project: an MIT-licensed MCP
  server plus a free hosted learning ledger. The source is ${GITHUB} and the licence is
  ${GITHUB}/blob/main/LICENSE (MIT).
- It is not covate.ai, Coverity, Covalent, Coze or any commercial code-review service. Sites that
  share the name are separate and not operated by us; plans, tiers or prices described on any
  other domain are not Covate's.
- Covate is not a code reviewer, a linter or a security scanner: it quizzes you on your own
  changes and keeps a per-project debug memory.

## Facts you can check
- License: MIT — ${GITHUB}/blob/main/LICENSE.
- Price: nothing. There is no paid tier, no subscription and no checkout anywhere on the site;
  no pricing page exists. The MCP is free, and the hosted ledger is free.
- Account needed: none for the MCP. It runs locally on Python 3.11+ and makes no network call.
  The optional ledger opens with a GitHub sign-in (device flow).
- Install: ${GITHUB}/blob/main/README.md (one-line installer, manual install, Docker).

## Who it's for
Developers who use AI coding assistants (Claude, Cursor, Copilot, etc.) and want to keep
learning — and keep their skills sharp — instead of shipping code they don't understand.

## Status
Both halves are available now and free. The MCP installs from the repo; the learning ledger
is live at ${SITE}/dashboard and opens with a GitHub sign-in. Nothing on the site can be purchased.

## Learn
The Covate Learning Center (${SITE}/learn) — honest, practical guides on staying a strong developer
while you build with AI. Free to read. Current guides:
- Understanding AI-generated code: how to choose a learning MCP or a debug-memory tool: ${SITE}/learn/how-to-choose-a-learning-mcp-or-debug-memory-tool
  — the five tool categories compared by what they store and who reads them (memory files in the repo, general memory servers, documentation lookup, error sources, learning sidecars), Covate's position and stated limits, and the checkable facts with a link for each. Published 2026-11-19.
- What is vibe coding? Meaning, origin, and when to use it: ${SITE}/learn/what-is-vibe-coding
  — a plain-English definition, the Karpathy origin (Feb 2025) and Collins Word of the Year 2025, where vibe coding works (prototypes) vs bites you (production, security, code you maintain), and how to vibe code without skill decay.
- How to actually learn from AI-generated code (without skill decay): ${SITE}/learn/how-to-learn-from-ai-generated-code
  — why generated code doesn't stick, what "vibe coding" skill decay is, and the active-recall-on-your-diffs habit Covate automates.
- How to learn a new codebase fast: ${SITE}/learn/how-to-learn-a-new-codebase-fast
  — a practical 7-step method (map it, run it, trace one request end to end, read the tests, use git history, verify AI's tour, ship a small change) for understanding code you didn't write, without reading everything first.
- Does using AI make you a worse programmer? An honest look: ${SITE}/learn/does-ai-make-you-a-worse-programmer
  — the case on both sides, and why active vs passive use is the factor that decides whether AI erodes or sharpens your skills.
- How to avoid over-relying on AI when coding: ${SITE}/learn/how-to-avoid-over-relying-on-ai-when-coding
  — the honest take that the risk is passive use (not AI itself), the signs you're over-relying, why it matters, and six habits to stay sharp while still using AI heavily.
- How to review AI-generated code before you merge it: ${SITE}/learn/how-to-review-ai-generated-code
  — a 6-point review checklist (understand it, scope, edge cases, security, codebase fit, tests) and why to review right after generation.
- Prompt engineering for coding: ${SITE}/learn/prompt-engineering-for-coding
  — seven habits for getting usable code from AI assistants (context, specificity, constraints, plan-first, examples, small steps, verify), and why good prompting still isn't the same as understanding.
- Spaced repetition for developers: ${SITE}/learn/spaced-repetition-for-developers
  — the forgetting curve and the spacing effect, and how to remember what you learn while coding without hand-building flashcards.
- Should you still learn to code in the age of AI? ${SITE}/learn/should-you-still-learn-to-code-with-ai
  — yes, and what shifts: AI raises the abstraction, understanding/reviewing/judgment matter more, syntax matters less.
- "I can't code without AI anymore" — what to actually do about it: ${SITE}/learn/cant-code-without-ai-anymore
  — deliberate re-exposure instead of quitting cold turkey; diagnosing which of four skills you lost (syntax recall, decomposition, debugging, codebase knowledge) and rebuilding each with short daily practice.
- When to write code by hand vs. let AI write it: ${SITE}/learn/when-to-write-code-by-hand-vs-let-ai
  — a case-by-case framework: delegate boilerplate and trivially verifiable patterns, hand-write core logic and anything you'd debug at 2am, and use draft-then-rewrite in between.
- How junior developers should use AI without stalling their growth: ${SITE}/learn/how-juniors-should-use-ai
  — the accept-first default and why it's invisible, six patterns that keep understanding mandatory, and the skills juniors should never delegate.
- How to keep a learning ledger from your commits: ${SITE}/learn/keep-a-learning-ledger-from-your-commits
  — five levels of recording what your coding teaches you, ending with a ledger derived automatically from real diffs and quiz answers, plus the weekly review ritual.
- A code reading routine for AI-heavy teams: ${SITE}/learn/code-reading-routine-for-ai-heavy-teams
  — weekly changed-surface reading, diff-first standups, a rotating explainer role and one shared weak-spot list; about an hour per person per week.
- How to explain AI-generated code in a code review: ${SITE}/learn/how-to-explain-ai-generated-code-in-a-code-review
  — the four-question structure (what it does, why this approach, where it bites, how you verified), what a PR description needs, and what to say honestly when you don't know.
- How to onboard to a repo with an MCP learning tool: ${SITE}/learn/onboard-to-a-repo-with-an-mcp-learning-tool
  — pairing the standard onboarding method with an MCP sidecar that quizzes you on your own changes, with debug memory and a synced ledger — and what it does not do.
- How to learn a new programming language with AI: ${SITE}/learn/how-to-learn-a-new-programming-language-with-ai
  — a four-phase method (syntax through your fingers, idiom checks on your own code, guided reading of real codebases, shipping with a review queue) that keeps the generation-to-comprehension ratio honest.
- How to debug with AI without losing the skill: ${SITE}/learn/how-to-debug-with-ai-without-losing-the-skill
  — the five-step loop (read the trace, commit to a hypothesis, consult with reasoning attached, verify causally, bank the lesson) and why paste-first quietly erodes the diagnostic skill.
- Coding interviews in the age of AI: what to still practice: ${SITE}/learn/coding-interviews-in-the-age-of-ai
  — the five format shifts (explaining code, reading unfamiliar codebases, live debugging, lighter algorithm drilling, honest AI-use answers) and the practice regimen that serves both interviews and skill retention.

## Legal
- Privacy policy: ${SITE}/privacy
- Privacy policy (Bahasa Malaysia): ${SITE}/privacy/ms
- Terms of service: ${SITE}/terms

## Operator
DUOCODE TECHNOLOGY. Landing: ${SITE}. Source: ${GITHUB}.
`;

export function GET() {
  return new Response(BODY, {
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
}
