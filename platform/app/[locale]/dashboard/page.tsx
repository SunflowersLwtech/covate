import type { Metadata } from "next";
import { cookies } from "next/headers";
import { getTranslations } from "next-intl/server";
import { authConfigured, SESSION_COOKIE, verifySession, webAuthConfigured } from "../../lib/auth";
import DeviceSignIn from "./DeviceSignIn";
import { LedgerBody, type SessionRow, type TopicRow } from "./LedgerBody";
import SyncToken from "./SyncToken";
import { db } from "../../lib/db";
import { GITHUB } from "../../lib/site";
import { NAV, SIGN_OUT, SiteHeader } from "../../_components/SiteHeader";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("dashboard.meta");
  return {
    title: t("title"),
    description: t("description"),
    alternates: { canonical: "/dashboard" },
    robots: { index: false, follow: false },
  };
}

type UserRow = { name: string | null; github_login: string; avatar_url: string | null };

async function loadData(userId: string) {
  const sql = db();
  const [users, sessions, topics] = await Promise.all([
    sql`select name, github_login, avatar_url from platform_user where id = ${userId}`,
    sql`select project, change_summary, question_count, correct_count, completed_at
        from learning_session where user_id = ${userId}
        order by synced_at desc limit 20`,
    sql`select topic, count(*)::int as total, sum(case when is_correct then 1 else 0 end)::int as correct
        from quiz_answer where user_id = ${userId} and topic is not null
        group by topic order by (sum(case when is_correct then 1 else 0 end)::float / count(*)) asc limit 8`,
  ]);
  return {
    user: (users as unknown as UserRow[])[0] ?? null,
    sessions: sessions as unknown as SessionRow[],
    topics: topics as unknown as TopicRow[],
  };
}

function Shell({ children, signedIn = false }: { children: React.ReactNode; signedIn?: boolean }) {
  return (
    <div className="min-h-screen bg-deep text-primary">
      <SiteHeader items={signedIn ? [...NAV.dashboard, SIGN_OUT] : NAV.dashboard} width="5xl" />
      <main className="mx-auto max-w-5xl px-6 pb-20 pt-6">{children}</main>
    </div>
  );
}

// The error codes the OAuth callback and the sign-in route actually redirect with.
const SIGN_IN_ERRORS = ["not_configured", "bad_state", "login_failed"] as const;

async function SignIn({ configured, error }: { configured: boolean; error?: string }) {
  const t = await getTranslations("dashboard");
  const webConfigured = webAuthConfigured();
  const known = SIGN_IN_ERRORS.find((code) => code === error);
  const message = error ? (known ? t(`errors.${known}`) : t("errors.generic")) : null;
  return (
    <Shell>
      <div className="mx-auto max-w-xl pt-16 text-center">
        <p className="font-mono text-[11px] uppercase tracking-[0.28em] text-accent">{t("signIn.eyebrow")}</p>
        <h1 className="mt-4 text-4xl font-semibold leading-[1.1] tracking-tight text-primary">
          {t.rich("signIn.title", { brand: (chunks) => <span className="text-brand">{chunks}</span> })}
        </h1>
        <p className="mt-5 text-lg leading-8 text-secondary">
          {t("signIn.body")}
        </p>
        {message ? (
          <p
            role="alert"
            className="mt-6 rounded-xl border border-border bg-surface/40 p-4 text-sm text-secondary"
          >
            {message}
          </p>
        ) : null}
        {configured ? (
          webConfigured ? (
            <a
              href="/api/auth/github"
              className="btn-primary mt-8 inline-flex items-center gap-2 bg-accent px-6 py-3 font-mono text-xs font-semibold uppercase tracking-wider transition"
            >
              {t("signIn.continue")}
            </a>
          ) : (
            <DeviceSignIn />
          )
        ) : (
          <div className="mt-8 rounded-xl border border-border bg-surface/40 p-5 text-sm text-secondary">
            {t.rich("signIn.unavailable", {
              link: (chunks) => (
                <a href={GITHUB} target="_blank" rel="noopener noreferrer" className="text-accent underline underline-offset-4 hover:text-accent-soft">
                  {chunks}
                </a>
              ),
            })}
          </div>
        )}
      </div>
    </Shell>
  );
}

export default async function DashboardPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const errorParam = (await searchParams).error;
  const error = Array.isArray(errorParam) ? errorParam[0] : errorParam;
  // Signed-out (or unconfigured) → sign-in view.
  if (!authConfigured() || !process.env.DATABASE_URL) {
    return <SignIn configured={authConfigured() && Boolean(process.env.DATABASE_URL)} error={error} />;
  }
  const jar = await cookies();
  const userId = await verifySession(jar.get(SESSION_COOKIE)?.value);
  if (!userId) return <SignIn configured error={error} />;

  let data: Awaited<ReturnType<typeof loadData>> | null = null;
  try {
    data = await loadData(userId);
  } catch {
    return <SignIn configured error={error} />;
  }
  if (!data?.user) return <SignIn configured error={error} />;

  const t = await getTranslations("dashboard");
  const { user, sessions, topics } = data;

  return (
    <Shell signedIn>
      <div className="flex items-center gap-4">
        {user.avatar_url ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={user.avatar_url} alt="" className="h-12 w-12 rounded-full border border-border" />
        ) : null}
        <div>
          <h1 className="text-2xl font-semibold text-primary">{user.name ?? user.github_login}</h1>
          <p className="font-mono text-xs text-dim">@{user.github_login}</p>
        </div>
      </div>

      <LedgerBody sessions={sessions} topics={topics} />

      {/* Sync token — always reachable, not a one-time reveal */}
      <section className="mt-10">
        <h2 className="text-lg font-semibold text-primary">{t("syncToken.title")}</h2>
        <SyncToken />
      </section>
    </Shell>
  );
}
