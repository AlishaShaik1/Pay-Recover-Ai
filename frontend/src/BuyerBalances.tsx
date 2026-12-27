import { useEffect, useState } from "react";
import { CalendarClock, CircleAlert, CircleCheck, RefreshCw, Wallet } from "lucide-react";
import { api } from "./api/client";
import { invoiceMoney } from "./Receivables";

type Totals = {currency: string; billed_minor: number; paid_minor: number; balance_minor: number;
  overdue_minor: number; due_soon_minor: number};
type Due = {id: string; number: string; currency: string; due_date: string; days_until_due: number;
  total_minor: number; paid_minor: number; balance_minor: number};
type Summary = {as_of: string; totals: Totals[]; upcoming: Due[]; overdue: Due[]};

const money = (minor: number, currency: string) => invoiceMoney((minor / 100).toFixed(2), currency);
const dateFormat = new Intl.DateTimeFormat("en-IN", {dateStyle: "medium", timeZone: "UTC"});
const date = (value: string) => dateFormat.format(new Date(value + "T00:00:00Z"));

function DueList({title, rows, overdue}: {title: string; rows: Due[]; overdue?: boolean}) {
  const Icon = overdue ? CircleAlert : CalendarClock;
  return <section className="card buyer-due-card">
    <div className="buyer-due-heading"><span className="buyer-icon" data-overdue={overdue}><Icon size={20}/></span>
      <h3>{title}</h3></div>
    {rows.length ? <ol className="buyer-due-list">{rows.map(row => {
      const days = Math.abs(row.days_until_due);
      const timing = days === 0 ? "Due today" : overdue ? `${days} days overdue` : `Due in ${days} ${days === 1 ? "day" : "days"}`;
      return <li key={row.id}>
        <div><strong>Invoice {row.number}</strong><small>{date(row.due_date)} · {timing}</small></div>
        <div className="buyer-due-amount"><strong>{money(row.balance_minor, row.currency)}</strong>
          <small>{row.paid_minor ? money(row.paid_minor, row.currency) + " paid" : "Outstanding"}</small></div>
      </li>;
    })}</ol> : <p>{overdue ? "No overdue invoices." : "No upcoming due dates."}</p>}
  </section>;
}

export function BuyerBalances({buyerId, activityVersion}: {buyerId: string; activityVersion: string}) {
  const [summary, setSummary] = useState<Summary>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [currency, setCurrency] = useState("");
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    api<Summary>("/buyer-payments/summary/" + buyerId)
      .then(data => {if (active) setSummary(data);})
      .catch(() => {if (active) setError("Could not refresh payment balances.");})
      .finally(() => {if (active) setLoading(false);});
    return () => {active = false;};
  }, [buyerId, activityVersion, refresh]);
  const totals = summary?.totals.find(row => row.currency === currency) ?? summary?.totals[0];
  const metrics = totals && [
    {title: "Outstanding", value: totals.balance_minor, icon: Wallet, note: "Total left to pay"},
    {title: "Paid to date", value: totals.paid_minor, icon: CircleCheck, note: "Recorded against invoices"},
    {title: "Due in the next 5 days", value: totals.due_soon_minor, icon: CalendarClock, note: "Includes invoices due today"},
    {title: "Overdue", value: totals.overdue_minor, icon: CircleAlert, note: "Included in outstanding"},
  ];
  return <section className="buyer-balances" aria-label="Payment overview" aria-busy={loading}>
    <div className="buyer-balances-heading"><div><h2>Payment overview</h2>
      <p>Shared invoices and payments recorded by your supplier{summary ? ` · As of ${date(summary.as_of)}` : ""}</p></div>
      <div className="buyer-balance-controls">
        {summary && summary.totals.length > 1 && <label>Currency<select value={totals?.currency}
          onChange={event => setCurrency(event.target.value)}>
          {summary.totals.map(row => <option key={row.currency}>{row.currency}</option>)}
        </select></label>}
        <button className="secondary" type="button" disabled={loading} onClick={() => setRefresh(value => value + 1)}>
          <RefreshCw size={15}/> Refresh balances
        </button>
      </div>
    </div>
    {error && <p role="alert" className="error">{error}</p>}
    {!summary && loading && <p role="status">Loading payment overview…</p>}
    {summary && !totals && <div className="card">Your payment balances will appear here when the supplier shares an invoice.</div>}
    {metrics && totals && summary && <>
      <div className="buyer-balance-grid">
        {metrics.map(({title, value, icon: Icon, note}, index) => <article className="card buyer-balance-card" key={title} data-tone={index}>
          <span className="buyer-icon"><Icon size={19}/></span><h3>{title}</h3>
          <strong>{money(value, totals.currency)}</strong><small>{note}</small>
        </article>)}
      </div>
      <section className="card buyer-payment-progress"><div><h3>Payment progress</h3>
        <p>{money(totals.paid_minor, totals.currency)} paid out of {money(totals.billed_minor, totals.currency)} billed</p></div>
        <progress aria-label="Share of billed amount paid" max={totals.billed_minor || 1} value={totals.paid_minor}/>
      </section>
      <div className="buyer-due-grid">
        <DueList title="Closest due dates" rows={summary.upcoming}/>
        <DueList title="Overdue invoices" rows={summary.overdue} overdue/>
      </div>
    </>}
  </section>;
}
