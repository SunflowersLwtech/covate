import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { tmpdir } from "node:os";
import { test } from "node:test";
import ts from "typescript";
import sitemap from "./app/sitemap";
import { GET as llms } from "./app/llms.txt/route";
import { GET as full } from "./app/llms-full.txt/route";
import { SITE } from "./app/lib/site";
import { DECEMBER_CONTENT_UPDATED, NOVEMBER_CONTENT_UPDATED } from "./app/lib/content-dates";

const root = join(import.meta.dirname, "app");
// Authenticated ledger and the catch-all notFound page are not public content.
const excluded = new Set(["/dashboard", "/[...rest]"]);
function pages(dir: string, appRoot = root): { path: string; file: string }[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    if (entry.isDirectory()) return pages(join(dir, entry.name), appRoot);
    if (entry.name !== "page.tsx") return [];
    const path = "/" + relative(appRoot, dir).split(/[\\/]/).filter((part) => part !== "[locale]" && !part.startsWith("(")).join("/");
    return excluded.has(path) ? [] : [{ path, file: join(dir, entry.name) }];
  });
}

function directoryLinks(body: string): string[] {
  const headings = new Set(["## Public site", "## Learn", "## Legal", "## Public page directory"]);
  let inDirectory = false;
  return body.split("\n").flatMap((line) => {
    if (line.startsWith("## ")) inDirectory = headings.has(line);
    if (!inDirectory || !line.startsWith("- ")) return [];
    return line.match(/https:\/\/[^\s)]+/g) ?? [];
  });
}

function assertCoverage(paths: string[], urls: string[], bodies: string[]) {
  assert.ok(paths.length, "public page discovery must not be empty");
  for (const path of paths) {
    assert.ok(!path.includes("["), `expand dynamic public route: ${path}`);
    const url = SITE + (path === "/" ? "" : path);
    assert.ok(urls.includes(url), `sitemap missing ${url}`);
    for (const [index, body] of bodies.entries()) {
      const links = directoryLinks(body);
      assert.ok(links.includes(url), `llms file ${index + 1} missing ${url}`);
    }
  }
}

test("every public page is in the sitemap and both absolute-URL llms directories", async () => {
  const entries = sitemap();
  const paths = pages(root).map((page) => page.path);
  assertCoverage(paths, entries.map((entry) => entry.url), await Promise.all([llms(), full()].map((response) => response.text())));
  assert.equal(entries.length, paths.length);
  for (const entry of entries) {
    assert.equal(new URL(entry.url).origin, SITE);
    assert.ok(!/^\/(en|zh-CN)(\/|$)/.test(new URL(entry.url).pathname));
    assert.match(String(entry.lastModified), /^\d{4}-\d{2}-\d{2}$/);
  }
  for (const path of excluded) assert.ok(!entries.some((entry) => entry.url === SITE + path));
  assert.equal(entries.find((entry) => entry.url === SITE + "/privacy/ms")?.lastModified, "2026-11-23");
  assert.equal(entries.find((entry) => entry.url === SITE + "/privacy")?.lastModified, "2026-11-23");
  assert.equal(entries.find((entry) => entry.url === SITE + "/terms")?.lastModified, "2026-09-03");
});

test("coverage rejects empty discovery, omitted pages and relative-only links", () => {
  assert.throws(() => assertCoverage([], [], []), /must not be empty/);
  assert.throws(() => assertCoverage(["/new"], [], []), /sitemap missing/);
  assert.throws(() => assertCoverage(["/new"], [SITE + "/new"], ["/new"]), /llms file 1 missing/);
  assert.throws(() => assertCoverage(["/[slug]"], [], []), /expand dynamic/);
  assert.throws(() => assertCoverage(["/new"], [SITE + "/new"], [`Mention: ${SITE}/new`]), /llms file 1 missing/);
  assert.throws(() => assertCoverage(["/new"], [SITE + "/new"], [`## Comparison\n- New: ${SITE}/new`]), /llms file 1 missing/);
  assert.doesNotThrow(() => assertCoverage(["/new"], [SITE + "/new"], [`## Public page directory\n- New: ${SITE}/new`]));
});

function visit(source: string, callback: (node: ts.Node) => void) {
  function walk(node: ts.Node) {
    callback(node);
    ts.forEachChild(node, walk);
  }
  walk(ts.createSourceFile("page.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX));
}

function property(object: ts.ObjectLiteralExpression, name: string) {
  return object.properties.find((node): node is ts.PropertyAssignment =>
    ts.isPropertyAssignment(node) && node.name.getText().replace(/^["\']|["\']$/g, "") === name);
}

function imageUrl(node: ts.Expression): string | undefined {
  if (ts.isStringLiteral(node)) return node.text;
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken && node.left.getText() === "SITE" && ts.isStringLiteral(node.right)) return SITE + node.right.text;
  if (ts.isObjectLiteralExpression(node)) {
    const url = property(node, "url");
    return url && imageUrl(url.initializer);
  }
}

function assertSocialImages(source: string, path: string) {
  visit(source, (node) => {
    if (!ts.isPropertyAssignment(node) || !["openGraph", "twitter"].includes(node.name.getText())) return;
    assert.ok(ts.isObjectLiteralExpression(node.initializer), `${path}: inspect social metadata expression`);
    const images = property(node.initializer, "images")?.initializer;
    assert.ok(images && ts.isArrayLiteralExpression(images), `${path}: missing image array`);
    assert.ok(images.elements.some((entry) => {
      const value = imageUrl(entry);
      if (!value) return false;
      const url = new URL(value, SITE);
      return ["http:", "https:"].includes(url.protocol) && url.pathname !== "/";
    }), `${path}: missing share image URL`);
  });
}

test("public pages overriding social metadata keep the share image", () => {
  for (const { path, file } of pages(root)) {
    assertSocialImages(readFileSync(file, "utf8"), path);
  }
});

test("social image checks accept reordered properties and reject empty or missing URLs", () => {
  for (const key of ["openGraph", "twitter"]) {
    assert.doesNotThrow(() => assertSocialImages(`const metadata = { ${key}: { title: "Title", images: ["/media/og.jpg"] } };`, "/fixture"));
    assert.doesNotThrow(() => assertSocialImages(`const metadata = { ${key}: { images: [{ url: SITE + "/media/og.jpg" }], title: "Title" } };`, "/fixture"));
    for (const images of ["[]", '[""]', "[{}]", '[{ url: "" }]']) {
      assert.throws(() => assertSocialImages(`const metadata = { ${key}: { images: ${images} } };`, "/fixture"), /missing share image URL/);
    }
    assert.throws(() => assertSocialImages(`const metadata = { ${key}: { title: "Title" } };`, "/fixture"), /missing image array/);
  }
});

test("route groups retain their source paths for metadata checks", () => {
  const fixture = mkdtempSync(join(tmpdir(), "covate-seo-"));
  try {
    const file = join(fixture, "[locale]", "(marketing)", "new", "page.tsx");
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, 'const metadata = { openGraph: { title: "New", images: ["/media/og.jpg"] } };');
    assert.deepEqual(pages(fixture, fixture), [{ path: "/new", file }]);
    for (const page of pages(fixture, fixture)) assertSocialImages(readFileSync(page.file, "utf8"), page.path);
  } finally {
    rmSync(fixture, { recursive: true, force: true });
  }
});

function assertContentDate(path: string, constant: string, date: string) {
  assert.equal(sitemap().find((entry) => entry.url === SITE + (path === "/" ? "" : path))?.lastModified, date);
  const page = pages(root).find((page) => page.path === path)!;
  const source = readFileSync(page.file, "utf8");
  assert.match(source, new RegExp(`import \\{ ${constant} \\} from "[^"]*lib/content-dates"`));
  let found = false;
  visit(source, (node) => {
    if (!ts.isObjectLiteralExpression(node) || property(node, "@type")?.initializer.getText() !== '"Article"') return;
    found = true;
    assert.equal(property(node, "dateModified")?.initializer.getText(), constant);
  });
  assert.ok(found, `${path}: Article metadata not found`);
}

test("November content dates agree in the sitemap and Article metadata", () => {
  assert.equal(NOVEMBER_CONTENT_UPDATED, "2026-11-19");
  for (const path of ["/", "/learn/how-to-debug-with-ai-without-losing-the-skill"]) {
    assertContentDate(path, "NOVEMBER_CONTENT_UPDATED", NOVEMBER_CONTENT_UPDATED);
  }
});

// `covate sync` replaced `python -m covate.platform_sync` on 19 December 2026. The module form
// only works where `python` itself has Covate installed, which is neither the Claude Code
// plugin nor the one-line installer. The two guides that teach syncing (in both languages)
// and the two llms files give the uvx form, which runs wherever uv is.
const RETIRED_COMMAND = /python -m covate\.platform_sync|COVATE_SYNC_URL=/;
const UVX_SYNC = /uvx --from git\+https:\/\/github\.com\/SunflowersLwtech\/covate covate sync/;

function assertTeachesSync(source: string, name: string) {
  assert.doesNotMatch(source, RETIRED_COMMAND, `${name}: still teaches the module command`);
  assert.match(source, UVX_SYNC, `${name}: the uvx form of covate sync is missing`);
}

const GUIDES = ["onboard-to-a-repo-with-an-mcp-learning-tool", "keep-a-learning-ledger-from-your-commits"];

test("the guides that teach syncing and the llms files say `covate sync`, never the module command", async () => {
  for (const slug of GUIDES) {
    for (const edition of ["page.tsx", "zh-CN.tsx"]) {
      assertTeachesSync(readFileSync(join(root, "[locale]", "learn", slug, edition), "utf8"), `${slug}/${edition}`);
    }
  }
  for (const [name, response] of [["llms.txt", await llms()], ["llms-full.txt", await full()]] as const) {
    assertTeachesSync(await response.text(), name);
  }
});

test("the guides that now teach `covate sync` carry the date of that change", () => {
  assert.equal(DECEMBER_CONTENT_UPDATED, "2026-12-19");
  for (const slug of GUIDES) {
    assertContentDate("/learn/" + slug, "DECEMBER_CONTENT_UPDATED", DECEMBER_CONTENT_UPDATED);
  }
});

// Since 19 December 2026 the coding agent writes the questions (2 to 6 options, usually 3 per
// session). The facts panel under every guide used to promise 7 change-type templates with
// 4 options each.
const QUIZ_FACTS = {
  en: { says: [/coding agent writes the questions/, /usually 3 per session/, /2 to 6 options/], retired: [/template/, /4 options/] },
  "zh-CN": { says: [/题目由你的 AI 编程助手/, /通常 3 道/, /2 到 6 个选项/], retired: [/模板/, /4 个选项/] },
};
const quizFact = (locale: string) =>
  (JSON.parse(readFileSync(join(import.meta.dirname, "messages", locale, "evidence.json"), "utf8")) as { facts: { session: { a: string } } }).facts.session.a;

function assertQuizFact(session: string, locale: string) {
  const want = QUIZ_FACTS[locale as keyof typeof QUIZ_FACTS];
  for (const s of want.retired) assert.doesNotMatch(session, s, `${locale}: facts.session.a still says ${s}`);
  for (const s of want.says) assert.match(session, s, `${locale}: facts.session.a should say ${s}`);
}

test("the facts panel says who writes the questions and how many options they have, in both languages", () => {
  for (const locale of Object.keys(QUIZ_FACTS)) assertQuizFact(quizFact(locale), locale);
});

test("both checks catch the wording they replaced", () => {
  // The sentences as they stood before, each of which must fail.
  const oldSteps = [
    "Sign in with GitHub at covate.org/dashboard, reveal your sync token, and run COVATE_SYNC_URL=https://covate.org COVATE_SYNC_TOKEN=<token> python -m covate.platform_sync from the project.",
    "在项目里运行 COVATE_SYNC_URL=https://covate.org COVATE_SYNC_TOKEN=<token> python -m covate.platform_sync。",
    "python -m covate.platform_sync",
  ];
  for (const old of oldSteps) {
    assert.throws(() => assertTeachesSync(old, "/fixture"), /still teaches the module command/, JSON.stringify(old));
  }
  assert.throws(() => assertTeachesSync("run covate sync", "/fixture"), /uvx form of covate sync is missing/);
  assert.doesNotThrow(() => assertTeachesSync("run covate sync, or uvx --from git+https://github.com/SunflowersLwtech/covate covate sync", "/fixture"));

  // Fixed sentences, not the catalogs: this test is about the checks, the one above about the site.
  const fact = "Your coding agent writes the questions: usually 3 per session, with 2 to 6 options.";
  const factZh = "题目由你的 AI 编程助手（agent）来写：一次会话通常 3 道，有 2 到 6 个选项。";
  assert.doesNotThrow(() => assertQuizFact(fact, "en"));
  assert.doesNotThrow(() => assertQuizFact(factZh, "zh-CN"));
  // One change each: a retired phrase back, or a promised phrase gone.
  for (const [from, to, failure] of [
    ["2 to 6 options", "4 options", /still says \/4 options\//],
    ["usually 3 per session", "usually 3 per session, from templates", /still says \/template\//],
    ["coding agent writes the questions", "questions are chosen", /should say \/coding agent writes the questions\//],
  ] as const) {
    assert.throws(() => assertQuizFact(fact.replace(from, to), "en"), failure);
  }
  for (const [from, to, failure] of [
    ["2 到 6 个选项", "4 个选项", /still says \/4 个选项\//],
    ["通常 3 道", "由模板生成，通常 3 道", /still says \/模板\//],
    ["题目由你的 AI 编程助手（agent）来写", "题目另有来源", /should say \/题目由你的 AI 编程助手\//],
  ] as const) {
    assert.throws(() => assertQuizFact(factZh.replace(from, to), "zh-CN"), failure);
  }
  // The retired sentences themselves.
  assert.throws(
    () => assertQuizFact("A session defaults to 3 questions with 4 options each, generated from 7 change-type templates and aimed at 5 focus areas.", "en"),
    /still says \/template\//,
  );
  assert.throws(() => assertQuizFact("一次会话默认 3 道题、每题 4 个选项，由 7 种变更类型模板生成，聚焦 5 个方面。", "zh-CN"), /still says \/模板\//);
});
