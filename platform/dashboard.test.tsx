// The signed-in dashboard body, rendered with each locale's real messages. Run with
// `npm run test:dashboard`.
//
// A new account used to land on four zero tiles, an empty topic list and a one-line hint
// to run `COVATE_SYNC_URL=… python -m covate.platform_sync`, which fails for anyone who
// installed Covate through the Claude Code plugin or uvx (their `python` has no covate).
// Six people outside the team signed in that way and none of them ever synced a session.
// What has to hold: an account with nothing synced sees the three steps to a first
// session, with commands that name things that exist; an account with sessions sees its
// numbers, as before; and no message sends anyone to the old command.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { NextIntlClientProvider } from "next-intl";
import { renderToStaticMarkup } from "react-dom/server";
import { LedgerBody, type SessionRow } from "./app/[locale]/dashboard/LedgerBody";
import { INSTALL_COMMANDS, SYNC_COMMAND } from "./app/[locale]/dashboard/commands";
import { GITHUB } from "./app/lib/site";

const LOCALES = ["en", "zh-CN"] as const;
const catalog = (locale: string) =>
  JSON.parse(readFileSync(new URL(`./messages/${locale}/dashboard.json`, import.meta.url), "utf8"));

function render(locale: string, sessions: SessionRow[]) {
  return renderToStaticMarkup(
    <NextIntlClientProvider locale={locale} messages={{ dashboard: catalog(locale) }} timeZone="UTC">
      <LedgerBody sessions={sessions} topics={[]} />
    </NextIntlClientProvider>,
  );
}

/** The first-run steps as listed, one per <li>: the number on its badge and its heading. */
function listedSteps(html: string) {
  return html.split("<li").slice(1).map((li) => ({
    number: /<span[^>]*>(\d+)<\/span>/.exec(li)?.[1],
    heading: /<h3[^>]*>(.*?)<\/h3>/s.exec(li)?.[1],
  }));
}

const SESSION: SessionRow = {
  project: "parser",
  change_summary: "parse_header returns None on a blank line",
  question_count: 3,
  correct_count: 2,
  completed_at: "2026-12-18T10:00:00Z",
};

for (const locale of LOCALES) {
  const t = catalog(locale);

  test(`${locale}: an account with nothing synced gets the three steps, not zero tiles`, () => {
    const html = render(locale, []);
    assert.ok(html.includes(t.firstRun.title), "the first-run heading");
    for (const step of ["install", "quiz", "sync"]) assert.ok(html.includes(t.firstRun[step].title), step);
    // The commands verbatim, in the order they are typed: install, then sync.
    const at = [...INSTALL_COMMANDS, SYNC_COMMAND].map((line) => html.indexOf(line));
    assert.ok(at.every((i) => i >= 0), `every command is on the page: ${at}`);
    assert.deepEqual([...at].sort((a, b) => a - b), at);
    assert.equal((html.match(/<li/g) ?? []).length, 3);
    // In the order someone does them: install, the quiz, then sync. The two commands do not
    // place the quiz step, which has no command.
    const listed = listedSteps(html);
    assert.deepEqual(
      listed.map((s) => s.heading),
      ["install", "quiz", "sync"].map((key) => t.firstRun[key].title),
      "the steps in order",
    );
    assert.deepEqual(listed.map((s) => s.number), ["1", "2", "3"], "numbered 1, 2, 3");
    for (const label of Object.values(t.stats) as string[]) assert.ok(!html.includes(`>${label}<`), `no "${label}" tile`);
  });

  test(`${locale}: an account with sessions sees its numbers and its sessions, not the steps`, () => {
    const html = render(locale, [SESSION]);
    assert.ok(!html.includes(t.firstRun.title));
    assert.ok(!html.includes(SYNC_COMMAND));
    for (const label of Object.values(t.stats) as string[]) assert.ok(html.includes(`>${label}<`), `the "${label}" tile`);
    assert.ok(html.includes(">67%<"), "2 of 3 correct");
    assert.ok(html.includes(SESSION.change_summary!));
  });

  test(`${locale}: no message sends anyone to the old sync command`, () => {
    const raw = readFileSync(new URL(`./messages/${locale}/dashboard.json`, import.meta.url), "utf8");
    assert.doesNotMatch(raw, /platform_sync|COVATE_SYNC_URL=|COVATE_SYNC_TOKEN=/);
    assert.ok(t.syncToken.intro.includes("{command}"), "the token box shows the sync command");
  });
}

test("the install lines name this repository's marketplace and a plugin in it that runs the MCP server", () => {
  const market = JSON.parse(readFileSync(new URL("../.claude-plugin/marketplace.json", import.meta.url), "utf8"));
  const [add, install] = INSTALL_COMMANDS;
  assert.equal(add, `/plugin marketplace add ${new URL(GITHUB).pathname.slice(1)}`);
  const m = /^\/plugin install ([\w-]+)@([\w-]+)$/.exec(install);
  assert.ok(m, install);
  assert.equal(m[2], market.name);
  const plugin = market.plugins.find((p: { name: string }) => p.name === m[1]);
  assert.ok(plugin, `${m[1]} is in the marketplace`);
  // The sessions this page counts are saved by the MCP server's quiz, so the plugin has to
  // carry the server (the `covate` plugin, the one in Anthropic's directory, does not).
  const servers = JSON.parse(readFileSync(new URL(`../${plugin.source}/.mcp.json`, import.meta.url), "utf8")).mcpServers;
  assert.ok(Object.keys(servers ?? {}).length > 0, `${plugin.source}/.mcp.json declares a server`);
});

test("the sync line runs Covate from this repository", () => {
  assert.equal(SYNC_COMMAND, `uvx --from git+${GITHUB} covate sync`);
});
