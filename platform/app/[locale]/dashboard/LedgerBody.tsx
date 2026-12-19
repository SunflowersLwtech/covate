import { useTranslations } from "next-intl";
import { SectionFigure } from "../../_components/SectionFigure";
import { GITHUB } from "../../lib/site";
import { INSTALL_COMMANDS, SYNC_COMMAND } from "./commands";

export type SessionRow = {
  project: string | null;
  change_summary: string | null;
  question_count: number;
  correct_count: number;
  completed_at: string | null;
};
export type TopicRow = { topic: string; total: number; correct: number };

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-border bg-surface/40 p-5">
      <p className="text-3xl font-semibold text-primary">{value}</p>
      <p className="mt-1 font-mono text-[11px] uppercase tracking-[0.2em] text-dim">{label}</p>
    </div>
  );
}

// A command to type, one per line, so it can be selected and copied whole. A line too long
// for the page wraps instead of scrolling sideways: a phone shows no scrollbar on the box,
// so the rest of the command only looked cut off. A wrapped line still copies as one.
function Command({ lines }: { lines: readonly string[] }) {
  return (
    <pre className="mt-3 overflow-x-auto whitespace-pre-wrap break-words rounded-lg bg-deep px-3 py-2 font-mono text-[11px] leading-6 text-accent">
      <code>{lines.join("\n")}</code>
    </pre>
  );
}

/**
 * What a signed-in account with nothing synced sees: the three steps to a first session
 * here. It used to see four zero tiles and a one-line `python -m covate.platform_sync`
 * hint, which fails for anyone who installed Covate through the plugin or uvx.
 */
export function FirstRun() {
  const t = useTranslations("dashboard.firstRun");
  const link = (chunks: React.ReactNode) => (
    <a href={GITHUB} target="_blank" rel="noopener noreferrer" className="text-accent underline underline-offset-4 hover:text-accent-soft">
      {chunks}
    </a>
  );
  const steps = [
    { key: "install", body: t.rich("install.body", { link }), lines: INSTALL_COMMANDS },
    { key: "quiz", body: t.rich("quiz.body", { q: (chunks) => <q className="text-primary">{chunks}</q> }), lines: null },
    { key: "sync", body: t.rich("sync.body"), lines: [SYNC_COMMAND] },
  ] as const;
  return (
    <section aria-labelledby="first-run-title" className="mt-8 rounded-xl border border-border bg-surface/40 p-6">
      <p className="font-mono text-[11px] uppercase tracking-[0.28em] text-accent">{t("eyebrow")}</p>
      <h2 id="first-run-title" className="mt-3 text-2xl font-semibold text-primary">
        {t("title")}
      </h2>
      <p className="mt-3 text-sm leading-6 text-secondary">{t("intro")}</p>
      <ol className="mt-6 space-y-6">
        {steps.map((step, i) => (
          <li key={step.key} className="flex gap-4">
            <span
              aria-hidden="true"
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-border font-mono text-xs text-accent"
            >
              {i + 1}
            </span>
            <div className="min-w-0 flex-1">
              <h3 className="text-base font-semibold text-primary">{t(`${step.key}.title`)}</h3>
              <p className="mt-1 text-sm leading-6 text-secondary">{step.body}</p>
              {step.lines ? <Command lines={step.lines} /> : null}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

/** The signed-in dashboard below the account header: first-run steps, or the ledger itself. */
export function LedgerBody({ sessions, topics }: { sessions: SessionRow[]; topics: TopicRow[] }) {
  const t = useTranslations("dashboard");
  if (sessions.length === 0) return <FirstRun />;

  const totalQ = sessions.reduce((n, s) => n + (s.question_count || 0), 0);
  const totalC = sessions.reduce((n, s) => n + (s.correct_count || 0), 0);
  const accuracy = totalQ > 0 ? Math.round((totalC / totalQ) * 100) : 0;

  return (
    <>
      <div className="mt-8 grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Stat label={t("stats.sessions")} value={String(sessions.length)} />
        <Stat label={t("stats.questions")} value={String(totalQ)} />
        <Stat label={t("stats.correct")} value={String(totalC)} />
        <Stat label={t("stats.accuracy")} value={`${accuracy}%`} />
      </div>

      <SectionFigure src="/media/still-3.webp" className="mt-8" />

      {/* Weak topics */}
      <section className="mt-10">
        <h2 className="text-lg font-semibold text-primary">{t("topics.title")}</h2>
        {topics.length ? (
          <ul className="mt-4 space-y-2">
            {topics.map((tp) => {
              const pct = tp.total > 0 ? Math.round((tp.correct / tp.total) * 100) : 0;
              return (
                <li key={tp.topic} className="flex items-center justify-between rounded-lg border border-border bg-surface/30 px-4 py-3">
                  <span className="text-sm text-secondary">{tp.topic}</span>
                  <span className="font-mono text-xs text-dim">{tp.correct}/{tp.total} · {pct}%</span>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="mt-3 text-sm text-dim">{t("topics.empty")}</p>
        )}
      </section>

      {/* Recent sessions */}
      <section className="mt-10">
        <h2 className="text-lg font-semibold text-primary">{t("sessions.title")}</h2>
        <div className="mt-4 divide-y divide-border border-y border-border">
          {sessions.map((s, i) => (
            <div key={i} className="flex items-center justify-between py-3">
              <div className="min-w-0">
                <p className="truncate text-sm text-primary">{s.change_summary ?? s.project ?? t("sessions.fallbackName")}</p>
                {s.project ? <p className="font-mono text-[11px] text-dim">{s.project}</p> : null}
              </div>
              <span className="ml-4 shrink-0 font-mono text-xs text-secondary">{s.correct_count}/{s.question_count}</span>
            </div>
          ))}
        </div>
      </section>
    </>
  );
}
