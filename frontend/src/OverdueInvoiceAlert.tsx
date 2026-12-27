import { useEffect, useState } from "react";
import { ArrowRight, CalendarClock, CircleAlert } from "lucide-react";
import { api } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { unpaidDueLabel } from "./invoiceDueStatus";
import { WorkbenchAlertDialog } from "./WorkbenchAlertDialog";

type DueInvoice = {
  id: string; number: string; buyer_name: string; due_date: string; currency: string; balance_minor: number;
};
type DueAlert = DueInvoice & {dueToday: boolean; label: string};
type DuePage = {items: DueInvoice[]; as_of: string; next_offset: number | null};
const alertKey = (invoice: DueAlert) => invoice.id + ":" + invoice.due_date + (invoice.dueToday ? ":today" : "");
const storageKey = (scope: string) => scope + ":seen-overdue-invoices";

function seenInvoices(scope: string): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(storageKey(scope)) ?? "[]");
    return Array.isArray(saved) ? saved.filter(value => typeof value === "string") : [];
  } catch {
    return [];
  }
}

export function useOverdueInvoices(scope: string, paymentVersion: string) {
  const [invoices, setInvoices] = useState<DueAlert[]>();
  const [seen, setSeen] = useState(() => new Set(seenInvoices(scope)));
  const [showAll, setShowAll] = useState(false);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision(value => value + 1);

  useEffect(() => {
    setInvoices(undefined);
    setSeen(new Set(seenInvoices(scope)));
    setShowAll(false);
    setFailed(false);
  }, [scope]);

  useEffect(() => {
    let timeout: number;
    function onReturn() {
      if (document.visibilityState !== "visible") return;
      window.clearTimeout(timeout);
      timeout = window.setTimeout(refresh, 150);
    }
    window.addEventListener("focus", onReturn);
    document.addEventListener("visibilitychange", onReturn);
    return () => {
      window.clearTimeout(timeout);
      window.removeEventListener("focus", onReturn);
      document.removeEventListener("visibilitychange", onReturn);
    };
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      const due = new Map<string, DueAlert>();
      let offset: number | null = 0;
      while (active && offset !== null) {
        const page: DuePage = await api<DuePage>("/buyer-payments/due-alerts?offset=" + offset);
        for (const invoice of page.items) {
          const label = unpaidDueLabel(invoice.due_date, invoice.balance_minor, page.as_of);
          if (label) due.set(invoice.id, {...invoice, label, dueToday: invoice.due_date === page.as_of});
        }
        offset = page.next_offset;
      }
      if (active) {
        setInvoices([...due.values()]);
        setFailed(false);
      }
    }
    void load().catch(() => {if (active) setFailed(true);});
    return () => {active = false;};
  }, [scope, paymentVersion, revision]);

  const visible = (invoices ?? []).filter(invoice => showAll || !seen.has(alertKey(invoice)));
  function dismiss() {
    const next = new Set([...seen, ...seenInvoices(scope), ...visible.map(alertKey)]);
    try {localStorage.setItem(storageKey(scope), JSON.stringify([...next]));} catch { /* Storage may be unavailable. */ }
    setSeen(next);
    setShowAll(false);
  }

  return {count: invoices?.length ?? 0, visible, failed, loading: invoices === undefined && !failed, dismiss,
    refresh, showAll: () => setShowAll(true)};
}

export function DueInvoiceNotice({count, failed, onReview, onRetry}: {
  count: number; failed: boolean; onReview: () => void; onRetry: () => void;
}) {
  if (!count && !failed) return null;
  return <section className="due-invoice-notice" aria-label="Payment due alerts">
    <span className="workbench-alert-icon"><CircleAlert size={21} aria-hidden="true"/></span>
    <div>
      <strong>{failed ? "Payment due alerts are unavailable" : count === 1 ? "1 unpaid invoice needs attention" : count + " unpaid invoices need attention"}</strong>
      {!failed && <p>These invoices are due today or overdue.</p>}
    </div>
    <button type="button" className="secondary" onClick={failed ? onRetry : onReview}>
      {failed ? "Retry" : "Review unpaid invoices"}{!failed && <ArrowRight size={16} aria-hidden="true"/>}
    </button>
  </section>;
}

export function OverdueInvoiceAlert({invoices, onDismiss, onView}: {
  invoices: DueAlert[]; onDismiss: () => void; onView: () => void;
}) {
  return <WorkbenchAlertDialog title="Unpaid invoices due"
    description={`${invoices.length === 1 ? "1 invoice is" : invoices.length + " invoices are"} due today or overdue with a balance remaining.`}
    icon={<CalendarClock size={23} aria-hidden="true"/>} onDismiss={onDismiss}
    action={<button type="button" onClick={onView}>View due &amp; overdue invoices <ArrowRight size={16} aria-hidden="true"/></button>}>
    <ul aria-label="Unpaid invoice details">
      {invoices.map(invoice => <li key={alertKey(invoice)}>
        <div>
          <strong>{invoice.buyer_name}</strong>
          <span>Invoice {invoice.number} · Due {invoice.due_date}</span>
          <span className="due-alert-label">{invoice.label}</span>
        </div>
        <div className="overdue-alert-amount">
          <strong>{invoiceMoney((invoice.balance_minor / 100).toFixed(2), invoice.currency)}</strong>
          <span>Unpaid balance</span>
        </div>
      </li>)}
    </ul>
  </WorkbenchAlertDialog>;
}
