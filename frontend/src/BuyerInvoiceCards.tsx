import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, ChevronLeft, ChevronRight, FileText, X } from "lucide-react";
import { api } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { BuyerActions, type PaymentRequest } from "./LivePaymentRequests";
import { unpaidDueLabel } from "./invoiceDueStatus";

type Invoice = {id: string; number: string; currency: string; due_date: string | null;
  total_minor: number; paid_minor: number; balance_minor: number};
type InvoicePage = {items: Invoice[]; has_more: boolean; as_of: string};
const money = (value: number, currency: string) => invoiceMoney((value / 100).toFixed(2), currency);

export function BuyerInvoiceCards({buyerId, version}: {buyerId: string; version: string}) {
  const [page, setPage] = useState<InvoicePage>();
  const track = useRef<HTMLDivElement>(null);
  const slides = (page?.items.length ?? 0) > 3;
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Invoice>();
  const [payment, setPayment] = useState<PaymentRequest>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    api<InvoicePage>(`/buyer-payments/invoices/${buyerId}?offset=${offset}`)
      .then(value => {if (active) {setPage(value); setError("");}})
      .catch(err => {if (active) setError(err.message);});
    return () => {active = false;};
  }, [buyerId, offset, version, revision]);
  useEffect(() => {
    if (!selected) return;
    const previous = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {document.body.style.overflow = overflow; previous?.focus();};
  }, [selected?.id]);
  useEffect(() => {
    const updated = page?.items.find(item => item.id === selected?.id);
    if (updated) setPayment(current => current && ({...current, balance_minor: updated.balance_minor}));
  }, [page, selected?.id]);
  useEffect(() => {
    if (track.current) track.current.scrollLeft = 0;
  }, [offset]);
  function slide(direction: number) {
    const row = track.current;
    const card = row?.firstElementChild;
    if (!row || !card) return;
    const gap = parseFloat(getComputedStyle(row).columnGap);
    row.scrollBy({left: direction * (card.getBoundingClientRect().width + gap),
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
  }
  async function open(invoice: Invoice) {
    setSelected(invoice); setPayment(undefined); setBusy(true); setError("");
    try {setPayment(await api<PaymentRequest>(`/buyer-payments/invoices/${buyerId}/${invoice.id}/payment`, "POST"));}
    catch (err) {setError(err instanceof Error ? err.message : "Could not open payment details.");}
    finally {setBusy(false);}
  }
  async function reload() {
    setRevision(value => value + 1);
    if (selected) {
      try {setPayment(await api<PaymentRequest>(`/buyer-payments/invoices/${buyerId}/${selected.id}/payment`, "POST"));}
      catch (err) {setError(err instanceof Error ? err.message : "Could not refresh payment.");}
    }
  }
  return <section className="buyer-invoice-studio" aria-label="Your invoice balances">
    <div className="buyer-studio-heading"><div><span className="buyer-kicker">YOUR INVOICES</span>
      <h2>A clear picture of every payment</h2><p>Pay your supplier or send a receipt, right from an invoice.</p></div>
      {slides && <div className="buyer-slide-controls">
        <button type="button" className="secondary" onClick={() => slide(-1)} aria-label="Scroll invoices left"><ChevronLeft size={20}/></button>
        <button type="button" className="secondary" onClick={() => slide(1)} aria-label="Scroll invoices right"><ChevronRight size={20}/></button>
      </div>}</div>
    {error && <p role="alert" className="error">{error}</p>}
    {!page && !error && <p role="status">Loading invoices…</p>}
    {page?.items.length === 0 && <div className="card">Shared invoices will appear here.</div>}
    <div ref={track} className={"buyer-invoice-grid" + (slides ? " buyer-invoice-slider" : "")}>{page?.items.map((item, index) => {
      const percent = item.total_minor > 0 ? Math.min(100, Math.max(0, item.paid_minor / item.total_minor * 100)) : 0;
      const dueLabel = unpaidDueLabel(item.due_date, item.balance_minor, page.as_of);
      return <article className="buyer-invoice-tile" data-tone={index % 3} data-unpaid-due={dueLabel ? "true" : undefined} key={item.id}>
        <div className="buyer-tile-heading"><span><FileText size={17}/> Invoice {item.number}</span>
          <small>{dueLabel ?? (item.balance_minor <= 0 ? "Paid" : item.paid_minor > 0 ? "Part paid" : "To pay")}</small></div>
        <div className="buyer-ring" role="img" aria-label={`${Math.round(percent)} percent paid`}>
          <svg viewBox="0 0 160 160" aria-hidden="true"><circle className="buyer-ring-track" cx="80" cy="80" r="65"/>
            <circle className="buyer-ring-value" cx="80" cy="80" r="65" pathLength="100"
              strokeDasharray={`${percent} 100`} transform="rotate(-90 80 80)"/></svg>
          <div><strong>{Math.round(percent)}<small>%</small></strong><span>paid</span></div>
        </div>
        <div className="buyer-tile-balance"><small>Remaining due</small><strong>{money(item.balance_minor, item.currency)}</strong></div>
        <dl className="buyer-tile-totals"><div><dt>Invoice total</dt><dd>{money(item.total_minor, item.currency)}</dd></div>
          <div><dt>Paid</dt><dd>{money(item.paid_minor, item.currency)}</dd></div></dl>
        <p className="buyer-tile-date">{item.due_date ? `Due ${item.due_date}` : "No due date provided"}</p>
        <button disabled={busy || item.balance_minor <= 0} onClick={() => void open(item)}>
          {item.balance_minor <= 0 ? "Fully paid" : "Pay / send receipt"}<ArrowUpRight size={17}/></button>
      </article>;
    })}</div>
    {(offset > 0 || page?.has_more) && <div className="actions">
      <button className="secondary" disabled={!offset} onClick={() => setOffset(value => value - 12)}>Previous invoices</button>
      <button className="secondary" disabled={!page?.has_more} onClick={() => setOffset(value => value + 12)}>Next invoices</button>
    </div>}
    {selected && <div className="buyer-payment-overlay"><section role="dialog" aria-modal="true" aria-label={`Payment for invoice ${selected.number}`}
      className="buyer-payment-sheet" onKeyDown={event => {
        if (event.key === "Escape" && !busy) setSelected(undefined);
        if (event.key === "Tab") {
          const nodes = event.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select, textarea, a[href], summary');
          const first = nodes[0], last = nodes[nodes.length - 1];
          if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last?.focus();}
          else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first?.focus();}
        }
      }}>
      <div className="toolbar"><div><span className="buyer-kicker">PAYMENT DESK</span><h2>Invoice {selected.number}</h2></div>
        <button autoFocus className="secondary" disabled={busy} aria-label="Close payment details" onClick={() => setSelected(undefined)}><X size={19}/></button></div>
      {busy && <p role="status">Opening payment details…</p>}
      {error && <p role="alert" className="error">{error}</p>}
      {payment && <><p className="buyer-payment-outstanding">{money(payment.balance_minor, payment.currency)} outstanding</p>
        <BuyerActions item={payment} path={`/buyer-payments/inboxes/${buyerId}/${payment.id}`} reload={() => void reload()}
          onPromiseSaved={promise => setPayment(current => current && ({...current, ...promise}))}/>
        {!!payment.evidence.length && <div className="buyer-receipt-history"><h3>Receipts & documents sent</h3>
          {payment.evidence.map(file => <p key={file.id}><strong>{file.filename}</strong><br/>
            {file.amount_minor ? money(file.amount_minor, payment.currency) : "Document"} · {file.allocated_minor >= (file.amount_minor || Infinity) ? "Payment recorded" : "Shared with supplier"}</p>)}
        </div>}</>}
    </section></div>}
  </section>;
}
