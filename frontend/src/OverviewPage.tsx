import { useEffect, useState } from "react";
import {
  Activity, ArrowRight, ArrowUpRight, CheckCircle2, CircleAlert,
  FileText, RefreshCw, Users, Wallet,
} from "lucide-react";
import { api } from "./api/client";
import type { Buyer, BuyerPage, Job } from "./api/client";
import { PageHero } from "./SupplierUI";
import { invoiceMoney, type BuyerFinancials } from "./Receivables";
import "./workbench-pages.css";
import "./overview.css";

type Ageing = {
  as_of: string;
  outstanding: string;
  overdue: string;
  due_and_overdue: string;
  buckets: Record<string, string>;
  buyers: Record<string, string>;
};

const bucketLabels: Record<string, string> = {
  not_due: "Not due",
  due_today: "Due today",
  "1_30": "1–30 days",
  "31_60": "31–60 days",
  "61_90": "61–90 days",
  "90_plus": "91+ days",
  unknown: "Unknown due date",
};

const errText = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong");

function DonutRing({percent, caption}: {percent?: number; caption: string}) {
  const clamped = percent !== undefined && Number.isFinite(percent) ? Math.min(100, Math.max(0, percent)) : 0;
  const rounded = clamped > 0 && clamped < 1 ? "<1" : Math.round(clamped);
  return <div className="ov-donut" role="img" aria-label={percent === undefined ? caption + " percentage unavailable" :
    `${rounded === "<1" ? "Less than 1" : rounded} percent ${caption}`}>
    <svg viewBox="0 0 160 160" aria-hidden="true">
      <circle className="ov-donut-track" cx="80" cy="80" r="65"/>
      <circle
        className="ov-donut-value"
        cx="80"
        cy="80"
        r="65"
        pathLength="100"
        strokeDasharray={`${clamped} 100`}
        transform="rotate(-90 80 80)"
      />
    </svg>
    <div className="ov-donut-center">
      <strong>{percent === undefined ? "—" : <>{rounded}<small>%</small></>}</strong>
      <span>{caption}</span>
    </div>
  </div>;
}

export function OverviewPage({
  admin,
  openBuyers,
  openCollections,
  openInvoices,
  openDueInvoices,
  dueNotice,
  paymentVersion,
}: {
  admin: boolean;
  openBuyers: () => void;
  openCollections: () => void;
  openInvoices: () => void;
  openDueInvoices: () => void;
  dueNotice: React.ReactNode;
  paymentVersion: string;
}) {
  const [buyerCount, setBuyerCount] = useState<number>();
  const [buyers, setBuyers] = useState<Buyer[]>([]);
  const [financials, setFinancials] = useState<Record<string, BuyerFinancials>>({});
  const [financialsLoaded, setFinancialsLoaded] = useState(false);
  const [ageing, setAgeing] = useState<Ageing>();
  const [refreshing, setRefreshing] = useState(false);
  const [refreshSeq, setRefreshSeq] = useState(0);
  const [error, setError] = useState("");
  const [job, setJob] = useState<Job>();
  const [jobPending, setJobPending] = useState(false);

  useEffect(() => {
    let active = true;
    setRefreshing(true);
    setError("");

    async function loadAll() {
      const [summaryRes, ageingRes] = await Promise.allSettled([
        api<{buyers: number}>("/dashboard/summary"),
        api<Ageing>("/dashboard/ageing"),
      ]);

      if (!active) return;

      if (summaryRes.status === "fulfilled") setBuyerCount(summaryRes.value.buyers);
      else setError(errText(summaryRes.reason));

      if (ageingRes.status === "fulfilled") setAgeing(ageingRes.value);
      else setError(prev => prev || errText(ageingRes.reason));

      try {
        const allBuyers: Buyer[] = [];
        for (let offset = 0; active; offset += 50) {
          const page = await api<BuyerPage>("/buyers?offset=" + offset);
          allBuyers.push(...page.items);
          if (!page.items.length || allBuyers.length >= page.total) break;
        }
        if (!active) return;
        setBuyers(allBuyers);

        const combined: Record<string, BuyerFinancials> = {};
        for (let i = 0; i < allBuyers.length && active; i += 50) {
          const chunk = allBuyers.slice(i, i + 50);
          const params = new URLSearchParams(chunk.map(b => ["buyer_ids", b.id]));
          const res = await api<Record<string, BuyerFinancials>>("/buyer-financials?" + params);
          Object.assign(combined, res);
        }
        if (active) {
          setFinancials(combined);
          setFinancialsLoaded(true);
        }
      } catch (err) {
        if (active) {
          setFinancialsLoaded(false);
          setError(prev => prev || errText(err));
        }
      } finally {
        if (active) setRefreshing(false);
      }
    }

    void loadAll();
    return () => {active = false;};
  }, [paymentVersion, refreshSeq]);

  useEffect(() => {
    if (!job || job.status !== "queued") return;
    const timer = window.setTimeout(() => {
      api<Job>("/jobs/" + job.id).then(setJob).catch(failure => {
        setError(errText(failure));
        setJob(undefined);
      });
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [job]);

  async function runWorkerCheck() {
    setJobPending(true);
    setError("");
    try {
      setJob(await api<Job>("/jobs/foundation-check", "POST"));
    } catch (failure) {
      setError(errText(failure));
    } finally {
      setJobPending(false);
    }
  }

  const totalBilled = Object.values(financials).reduce((sum, f) => sum + Number(f.billed_inr || 0), 0);
  const totalReceived = Object.values(financials).reduce((sum, f) => sum + Number(f.received_inr || 0), 0);
  const totalBills = Object.values(financials).reduce((sum, f) => sum + (f.bill_count || 0), 0);
  const totalOutstanding = Number(ageing?.outstanding ?? 0);
  const dueAndOverdue = ageing?.due_and_overdue;
  const unknown = Number(ageing?.buckets.unknown ?? ageing?.buckets.unknown_due_date ?? 0);

  const billedPct = totalBilled > 0 ? 100 : 0;
  const outstandingPct = totalBilled > 0 ? Math.min(100, Math.max(0, (totalOutstanding / totalBilled) * 100)) : 0;
  const collectedPct = totalBilled > 0 ? Math.min(100, Math.max(0, (totalReceived / totalBilled) * 100)) : 0;
  const duePct = dueAndOverdue === undefined ? undefined : totalOutstanding > 0 ? Number(dueAndOverdue) / totalOutstanding * 100 : 0;
  const totalBuyersCount = buyerCount ?? buyers.length;

  const rankedBuyers = ageing
    ? Object.entries(ageing.buyers).sort((a, b) => Number(b[1]) - Number(a[1])).slice(0, 5)
    : [];

  return <div className="ov-workspace">
    <PageHero
      eyebrow="WORKSPACE"
      title="Overview"
      description="Live receivables balances, buyer accounts, and overdue tracking."
    >
      <button type="button" className="secondary hero-quiet" onClick={openInvoices}>
        Open invoices
      </button>
      <button type="button" className="secondary" onClick={openCollections}>
        Go to Collections <ArrowRight size={16}/>
      </button>
    </PageHero>

    {dueNotice}

    {error && <p role="alert" className="error" style={{margin: 0}}>{error}</p>}

    {/* 4-Card Radial Donut Overview */}
    <section aria-label="Receivables overview">
      <div className="ov-section-head" style={{marginBottom: ".95rem"}}>
        <div>
          <span className="ov-kicker">RECEIVABLES OVERVIEW</span>
          <h2>A clear picture of every balance</h2>
          <p>Live invoices and payments recorded across your workspace{ageing ? ` · As of ${ageing.as_of}` : ""}</p>
        </div>
        <button type="button" className="ov-refresh-btn" disabled={refreshing} onClick={() => setRefreshSeq(v => v + 1)}>
          <RefreshCw size={15} className={refreshing ? "ov-spin" : undefined}/>
          {refreshing ? "Refreshing…" : "Refresh balances"}
        </button>
      </div>

      <div className="ov-ring-grid">
        {/* Card 1: Total amount */}
        <article className="ov-ring-card" data-tone="mint">
          <div className="ov-card-top">
            <span className="ov-card-title"><FileText size={16} aria-hidden="true"/> Total amount</span>
            <span className="ov-pill">{financialsLoaded ? `${totalBills} ${totalBills === 1 ? "bill" : "bills"}` : "Loading"}</span>
          </div>
          <DonutRing percent={billedPct} caption="total billed"/>
          <div className="ov-hero-metric">
            <strong>{financialsLoaded ? invoiceMoney(totalBilled.toFixed(2), "INR") : "—"}</strong>
            <small>Across {totalBuyersCount} {totalBuyersCount === 1 ? "buyer" : "buyers"}</small>
          </div>
          <button type="button" className="ov-card-cta" onClick={openBuyers}>
            <span>View buyer accounts</span>
            <ArrowUpRight size={16} aria-hidden="true"/>
          </button>
        </article>

        {/* Card 2: Collected to date */}
        <article className="ov-ring-card" data-tone="violet">
          <div className="ov-card-top">
            <span className="ov-card-title"><CheckCircle2 size={16} aria-hidden="true"/> Collected to date</span>
            <span className="ov-pill">Allocated</span>
          </div>
          <DonutRing percent={collectedPct} caption="collected"/>
          <div className="ov-hero-metric">
            <strong>{financialsLoaded ? invoiceMoney(totalReceived.toFixed(2), "INR") : "—"}</strong>
            <small>Allocated against invoices</small>
          </div>
          <button type="button" className="ov-card-cta" onClick={openInvoices}>
            <span>Open invoices</span>
            <ArrowUpRight size={16} aria-hidden="true"/>
          </button>
        </article>

        {/* Card 3: Outstanding */}
        <article className="ov-ring-card" data-tone="amber">
          <div className="ov-card-top">
            <span className="ov-card-title"><Wallet size={16} aria-hidden="true"/> Outstanding</span>
            <span className="ov-pill">{totalOutstanding > 0 ? "Open" : "Settled"}</span>
          </div>
          <DonutRing percent={outstandingPct} caption="remaining"/>
          <div className="ov-hero-metric">
            <strong>{ageing ? invoiceMoney(ageing.outstanding, "INR") : "—"}</strong>
            <small>Total left to collect</small>
          </div>
          <button type="button" className="ov-card-cta" onClick={openCollections}>
            <span>Manage collections</span>
            <ArrowUpRight size={16} aria-hidden="true"/>
          </button>
        </article>

        {/* Card 4: Due and overdue */}
        <article className="ov-ring-card" data-tone="rose">
          <div className="ov-card-top">
            <span className="ov-card-title"><CircleAlert size={16} aria-hidden="true"/> Due &amp; overdue</span>
            {dueAndOverdue !== undefined && <span className="ov-pill">{Number(dueAndOverdue) > 0 ? "Action needed" : "On track"}</span>}
          </div>
          <DonutRing percent={duePct} caption="of outstanding"/>
          <div className="ov-hero-metric">
            <strong>{dueAndOverdue === undefined ? "—" : invoiceMoney(dueAndOverdue, "INR")}</strong>
            {ageing && dueAndOverdue !== undefined && <small>
              {invoiceMoney(ageing.buckets.due_today, "INR")} due today · {invoiceMoney(ageing.overdue, "INR")} overdue
            </small>}
          </div>
          <button type="button" className="ov-card-cta" onClick={openDueInvoices}>
            <span>Review due invoices</span>
            <ArrowUpRight size={16} aria-hidden="true"/>
          </button>
        </article>
      </div>
    </section>

    {/* Lower Balanced Breakdown: Ageing & Top Buyers */}
    <div className="wb-overview-grid">
      <section className="wb-panel">
        <div className="wb-panel-head">
          <div>
            <span className="eyebrow">BALANCE BREAKDOWN</span>
            <h2>Receivables ageing</h2>
            <p>Distribution of open receivable balances by due-date window.</p>
          </div>
          <span className="count-pill">INR</span>
        </div>

        {!ageing && !error && <div className="wb-empty" role="status">Loading receivables ageing…</div>}
        {ageing && <div className="wb-ageing-list">
          {Object.entries(ageing.buckets).map(([key, value]) => {
            const num = Number(value);
            const pct = totalOutstanding > 0 ? Math.min(100, Math.max(0, (num / totalOutstanding) * 100)) : 0;
            const toneClass = key === "not_due"
              ? "is-current"
              : (key === "due_today" || key === "1_30" || key === "31_60")
                ? "is-early"
                : (key === "61_90" || key === "90_plus")
                  ? "is-late"
                  : "";
            return <div className="wb-ageing-row" key={key}>
              <div className="wb-ageing-meta">
                <span className="wb-ageing-label">
                  <span>{bucketLabels[key] ?? key}</span>
                  <span className="wb-ageing-share">{pct.toFixed(0)}%</span>
                </span>
                <span className="wb-ageing-amount">{invoiceMoney(value, "INR")}</span>
              </div>
              <div className={"wb-ageing-track " + toneClass} role="meter" aria-label={bucketLabels[key] ?? key}
                aria-valuemin={0} aria-valuemax={Math.max(1, totalOutstanding)} aria-valuenow={num}>
                <i style={{width: `${pct}%`}}/>
              </div>
            </div>;
          })}
        </div>}

        <div className="wb-panel-footer">
          <span>Tracked across standard ageing periods · INR</span>
          {unknown > 0 && <strong style={{color: "#8b5416"}}>{invoiceMoney(String(unknown), "INR")} missing due date</strong>}
        </div>
      </section>

      <section className="wb-panel">
        <div className="wb-panel-head">
          <div>
            <span className="eyebrow">FOLLOW-UP FOCUS</span>
            <h2>Outstanding by buyer</h2>
            <p>Accounts ranked by remaining balance.</p>
          </div>
          {ageing && <span className="count-pill">{rankedBuyers.length} {rankedBuyers.length === 1 ? "account" : "accounts"}</span>}
        </div>

        {ageing && !rankedBuyers.length && <div className="wb-empty">
          <Users size={22} aria-hidden="true"/>
          <strong>No open buyer balances</strong>
          <p>All saved bills are settled or none have been issued yet.</p>
        </div>}

        {ageing && !!rankedBuyers.length && <ol className="wb-rank-list">
          {rankedBuyers.map(([id, value], index) => {
            const name = buyers.find(buyer => buyer.id === id)?.name ?? "Buyer record unavailable";
            const initials = name.split(/\s+/).slice(0, 2).map(word => word[0]).join("");
            const sharePct = totalOutstanding > 0 ? Math.min(100, Math.max(0, (Number(value) / totalOutstanding) * 100)) : 0;
            return <li key={id}>
              <button type="button" className="wb-rank-row" onClick={openBuyers}>
                <span className="wb-rank-num">{index + 1}</span>
                <span className="wb-avatar" aria-hidden="true">{initials}</span>
                <span className="wb-rank-main">
                  <strong>{name}</strong>
                  <div className="wb-bar" aria-hidden="true"><i style={{width: `${sharePct}%`}}/></div>
                </span>
                <span className="wb-rank-val">
                  <span>{invoiceMoney(value, "INR")}</span>
                  <ArrowRight size={14}/>
                </span>
              </button>
            </li>;
          })}
        </ol>}

        <div className="wb-panel-footer">
          <span>Sorted by highest due</span>
          <button type="button" className="text-button" onClick={openCollections}>
            Manage collections <ArrowRight size={14}/>
          </button>
        </div>
      </section>
    </div>

    {admin && <div className="wb-worker-bar">
      <div className="wb-worker-info">
        <span className="wb-kpi-icon" aria-hidden="true"><Activity size={16}/></span>
        <div>
          <strong>Background processing</strong>{" "}
          <span role="status">
            · {job?.status === "succeeded" ? "Worker check completed successfully." : job ? "Check queued — waiting for worker response." : "Verify local worker job execution."}
          </span>
        </div>
      </div>
      <button type="button" className="secondary wb-btn-sm" disabled={jobPending || job?.status === "queued"} onClick={() => void runWorkerCheck()}>
        {job?.status === "queued" ? "Checking…" : "Run worker check"}
      </button>
    </div>}
  </div>;
}
