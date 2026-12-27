import { UnreadDot, type PortalAlerts } from "./PortalNotifications";
import { StatusBadge } from "./SupplierUI";
import { useEffect, useState } from "react";
import {
  AlertTriangle, CalendarCheck2, Check, CheckCircle2, ChevronDown, Clock, Copy, CreditCard,
  Download, ExternalLink, FileText, Plus, RefreshCw, Search, Send, Smartphone,
  Upload, Wallet, X, XCircle,
} from "lucide-react";
import "./workbench-pages.css";
import "./collections.css";
import "./buyer-disputes.css";
import "./buyer-payments.css";
import type { FormEvent } from "react";
import { api, download } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { unpaidDueLabel } from "./invoiceDueStatus";

type Evidence = {id: string; filename: string; reference: string | null; amount_minor: number | null;
  allocated_minor: number; created_at: number};
export type PaymentRequest = {id: string; number: string; buyer: string; currency: string; message: string;
  amount_minor: number; balance_minor: number; created_at: number; due_date: string | null;
  accepted_at: number | null; promised_date: string | null; promised_minor: number | null; promised_at: number | null;
  superseded_at?: number | null;
  upi_id: string | null; upi_uri: string | null; evidence: Evidence[]};
type Page<T> = {items: T[]; has_more: boolean};
type Invoice = {id: string; number: string; buyer_name: string; outstanding: string; currency: string};
type Settings = {upi_id: string | null};

const base = "/buyer-payments";
const problem = (error: unknown) => error instanceof Error ? error.message : "The request failed.";
const when = (stamp: number) => new Date(stamp * 1000).toLocaleString();
const amount = (minor: number, currency: string) => invoiceMoney((minor / 100).toFixed(2), currency);
type PromiseDetails = Pick<PaymentRequest, "promised_date" | "promised_minor" | "promised_at">;
const hasPromise = (item: PromiseDetails) => item.promised_date !== null && item.promised_minor !== null;
type PromiseOutcome = {
  state: "fulfilled" | "failed" | "due_today" | "upcoming";
  label: string;
  tone: "success" | "danger" | "warning";
  detail: string;
  paidMinor: number;
  shortfallMinor: number;
};

function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function promiseOutcome(item: PaymentRequest, asOf?: string): PromiseOutcome | null {
  if (!hasPromise(item)) return null;
  const promisedMinor = item.promised_minor!;
  const promisedDate = item.promised_date!;
  const paidMinor = Math.max(0, item.amount_minor - item.balance_minor);
  const shortfallMinor = Math.max(0, promisedMinor - paidMinor);
  const refDate = asOf || todayIso();

  if (item.balance_minor === 0 || paidMinor >= promisedMinor) {
    return {
      state: "fulfilled",
      label: "Promise completed",
      tone: "success",
      detail: item.balance_minor === 0
        ? `Invoice settled (${amount(paidMinor, item.currency)} paid)`
        : `${amount(paidMinor, item.currency)} paid · met ${amount(promisedMinor, item.currency)} promise`,
      paidMinor,
      shortfallMinor: 0,
    };
  }
  if (promisedDate < refDate) {
    return {
      state: "failed",
      label: "Promise failed",
      tone: "danger",
      detail: `Missed ${promisedDate} deadline · ${amount(shortfallMinor, item.currency)} short (${amount(paidMinor, item.currency)} paid of ${amount(promisedMinor, item.currency)})`,
      paidMinor,
      shortfallMinor,
    };
  }
  if (promisedDate === refDate) {
    return {
      state: "due_today",
      label: "Promise due today",
      tone: "warning",
      detail: `${amount(shortfallMinor, item.currency)} remaining to complete by today (${promisedDate})`,
      paidMinor,
      shortfallMinor,
    };
  }
  return {
    state: "upcoming",
    label: "Promise confirmed",
    tone: "warning",
    detail: `${amount(promisedMinor, item.currency)} promised by ${promisedDate} (${amount(paidMinor, item.currency)} paid so far)`,
    paidMinor,
    shortfallMinor,
  };
}

const requestStatus = (item: PaymentRequest, asOf?: string) => {
  if (item.superseded_at) return "Replaced by a newer request";
  if (item.balance_minor === 0) return "Paid";
  const outcome = promiseOutcome(item, asOf);
  if (outcome) return outcome.label;
  return item.accepted_at ? "Accepted by buyer" : "Awaiting buyer acceptance";
};

const requestTone = (item: PaymentRequest, asOf?: string): "success" | "warning" | "danger" => {
  if (item.balance_minor === 0) return "success";
  const outcome = promiseOutcome(item, asOf);
  if (outcome) return outcome.tone;
  return item.accepted_at ? "success" : "warning";
};

export function ReceivingPaymentSettings({admin}: {admin: boolean}) {
  const [upi, setUpi] = useState<string>();
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    api<Settings>(base + "/settings").then(result => {if (active) setUpi(result.upi_id ?? "");})
      .catch(error => {if (active) setError(problem(error));});
    return () => {active = false;};
  }, []);
  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setStatus("");
    try {
      const result = await api<Settings>(base + "/settings", "PUT", {upi_id: upi?.trim() || null});
      setUpi(result.upi_id ?? "");
      setStatus("Receiving details saved.");
    } catch (error) {setError(problem(error));}
    finally {setBusy(false);}
  }
  return <section className="card"><form onSubmit={save}>
    <h2>Receive INR payments</h2>
    <p>Enter your business UPI ID to let buyers open their UPI app from an INR payment request.</p>
    <label>Business UPI ID<input value={upi ?? ""} autoComplete="off" maxLength={100} disabled={busy || upi === undefined}
      readOnly={!admin} onChange={event => setUpi(event.target.value)}/></label>
    {error && <p className="error" role="alert">{error}</p>}
    {status && <p role="status">{status}</p>}
    {admin && <button disabled={busy || upi === undefined}>Save receiving details</button>}
  </form></section>;
}

function Pager({offset, more, size, onChange}: {offset: number; more?: boolean; size: number; onChange: (offset: number) => void}) {
  if (!offset && !more) return null;
  return <div className="actions">
    <button type="button" className="secondary" disabled={!offset} onClick={() => onChange(offset - size)}>Previous</button>
    <button type="button" className="secondary" disabled={!more} onClick={() => onChange(offset + size)}>Next</button>
  </div>;
}

function SendPaymentRequest({onSent, onClose}: {onSent: () => void; onClose?: () => void}) {
  const [invoices, setInvoices] = useState<Page<Invoice>>();
  const [offset, setOffset] = useState(0);
  const [invoice, setInvoice] = useState<Invoice>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  useEffect(() => {
    let active = true;
    setInvoices(undefined);
    api<Page<Invoice>>("/invoices?offset=" + offset).then(result => {if (active) setInvoices(result);})
      .catch(error => {if (active) setError(problem(error));});
    return () => {active = false;};
  }, [offset]);
  async function send(event: FormEvent) {
    event.preventDefault();
    if (!invoice || busy) return;
    setBusy(true); setError(""); setStatus("");
    try {
      await api(base + "/requests", "POST", {invoice_id: invoice.id, message});
      setInvoice(undefined); setMessage("");
      setStatus("Payment request is available in the buyer’s PayRecover inbox.");
      onSent();
    } catch (error) {setError(problem(error));}
    finally {setBusy(false);}
  }
  return <section className="wb-panel" aria-label="New payment request">
    <div className="wb-panel-head">
      <div>
        <span className="eyebrow">NEW REQUEST</span>
        <h2>Request payment</h2>
        <p>Select a saved invoice to send a payment request directly to the buyer’s portal.</p>
      </div>
      {onClose && <button type="button" className="text-button" aria-label="Close new request" onClick={onClose}><X size={18}/></button>}
    </div>
    <form className="wb-panel-body" onSubmit={send}>
      <label style={{margin: 0}}>Saved invoice
        <select value={invoice?.id ?? ""} disabled={busy} required onChange={event => {
          const selected = invoices?.items.find(item => item.id === event.target.value);
          setInvoice(selected); setStatus(""); setError("");
          setMessage(selected ? "Please review invoice " + selected.number + " and confirm when you can pay." : "");
        }}>
          <option value="">Select an invoice</option>
          {invoice && !invoices?.items.some(item => item.id === invoice.id) && <option value={invoice.id}>{invoice.number}</option>}
          {invoices?.items.filter(item => Number(item.outstanding) > 0).map(item =>
            <option key={item.id} value={item.id}>{item.number} · {item.buyer_name} · {invoiceMoney(item.outstanding, item.currency)}</option>)}
        </select>
      </label>
      <Pager offset={offset} more={invoices?.has_more} size={50} onChange={setOffset}/>
      {invoice && <label style={{margin: 0}}>Message to buyer<textarea value={message} rows={4} maxLength={6000} required
        disabled={busy} onChange={event => setMessage(event.target.value)}/></label>}
      {error && <p className="error" role="alert" style={{margin: 0}}>{error}</p>}
      {status && <p role="status" className="ap-notice" style={{margin: 0}}>{status}</p>}
      <div className="actions">
        <button disabled={busy || !invoice || !message.trim()}><Send size={14}/> {busy ? "Sending…" : "Send payment request"}</button>
        {onClose && <button type="button" className="secondary" onClick={onClose}>Cancel</button>}
      </div>
    </form>
  </section>;
}

export function BuyerActions({item, path, reload, onPromiseSaved}: {
  item: PaymentRequest; path: string; reload: () => void; onPromiseSaved: (promise: PromiseDetails) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [uploadId, setUploadId] = useState(() => crypto.randomUUID());
  const [editingPromise, setEditingPromise] = useState(false);
  const [shareReceipt, setShareReceipt] = useState(true);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [copiedUpi, setCopiedUpi] = useState(false);
  const promised = hasPromise(item);

  async function action(run: () => Promise<unknown>, success: string) {
    if (busy) return false;
    setBusy(true); setError(""); setStatus("");
    try {
      await run();
      setStatus(success);
      reload();
      return true;
    } catch (error) {setError(problem(error)); return false;}
    finally {setBusy(false);}
  }
  async function share(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const file = selectedFile ?? fields.get("file");
    if (!(file instanceof File) || !file.size) {
      setError("Choose a PDF, PNG, JPEG, or WebP file to upload.");
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      setError("Choose a file smaller than 5 MB.");
      return;
    }
    const headers: Record<string, string> = {"X-File-Name": encodeURIComponent(file.name)};
    if (shareReceipt) {
      const reference = String(fields.get("reference") ?? "").trim();
      const paid = Math.round(Number(fields.get("amount")) * 100);
      if (!reference || !Number.isSafeInteger(paid) || paid <= 0) {
        setError("Enter the receipt’s transaction reference and amount.");
        return;
      }
      headers["X-Payment-Reference"] = encodeURIComponent(reference);
      headers["X-Payment-Amount-Minor"] = String(paid);
    }
    if (await action(() => api(path + "/evidence/" + uploadId, "PUT", file, headers), "Attachment shared with the supplier.")) {
      form.reset();
      setSelectedFile(null);
      setUploadId(crypto.randomUUID());
    }
  }
  function copyUpi() {
    if (!item.upi_id) return;
    void navigator.clipboard?.writeText(item.upi_id).then(() => {
      setCopiedUpi(true);
      window.setTimeout(() => setCopiedUpi(false), 1800);
    }).catch(() => {});
  }

  if (item.superseded_at) return <p className="bd-notice">This request is in your history. Open the latest request to pay the remaining balance.</p>;

  return <div className="bp-action-stack">
    {item.promised_date && item.promised_minor !== null && !editingPromise && (
      <div className="bp-promise-banner">
        <div>
          <strong>Payment promise confirmed</strong>
          <small>{amount(item.promised_minor, item.currency)} promised by {item.promised_date}</small>
        </div>
        {item.accepted_at && item.balance_minor > 0 && (
          <button type="button" className="secondary" style={{minHeight: "2rem", padding: ".28rem .65rem", fontSize: ".78rem"}}
            disabled={busy} onClick={() => setEditingPromise(true)}>
            Edit promise
          </button>
        )}
      </div>
    )}

    <div className="bp-action-bar">
      {!item.accepted_at && item.balance_minor > 0 && (
        <button disabled={busy} onClick={() => void action(() => api(path + "/accept", "POST"), "Payment request accepted.")}>
          <CheckCircle2 size={15}/> Accept payment request
        </button>
      )}
      {item.accepted_at && item.balance_minor > 0 && !editingPromise && !promised && (
        <button type="button" className="secondary" disabled={busy} onClick={() => setEditingPromise(true)}>
          <CalendarCheck2 size={15}/> Promise to pay
        </button>
      )}
      <button type="button" className="secondary" onClick={() => download(path + "/invoice").catch(error => setError(problem(error)))}>
        <Download size={15}/> Download invoice
      </button>
    </div>

    {item.accepted_at && item.balance_minor > 0 && editingPromise && (
      <form className="bp-promise-card" onSubmit={event => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        void action(async () => {
          const saved = await api<PromiseDetails>(path + "/promise", "POST", {
            amount_minor: Math.round(Number(fields.get("amount")) * 100), payment_date: fields.get("date"),
          });
          onPromiseSaved(saved);
          setEditingPromise(false);
        }, "Your supplier can now see the payment promise.");
      }}>
        <p className="bd-section-label" style={{margin: 0}}>{promised ? "Update payment promise" : "Confirm payment promise"}</p>
        <div className="form-grid">
          <label>Payment date<input type="date" name="date" defaultValue={item.promised_date ?? ""} required/></label>
          <label>Amount in {item.currency}<input type="number" name="amount" step="0.01" min="0.01" max={item.balance_minor / 100}
            defaultValue={(Math.min(item.promised_minor ?? item.balance_minor, item.balance_minor) / 100).toFixed(2)} required/></label>
        </div>
        <div className="actions">
          <button disabled={busy} style={{minHeight: "2.25rem"}}>{promised ? "Save changes" : "Confirm promise"}</button>
          <button type="button" className="secondary" style={{minHeight: "2.25rem"}} disabled={busy} onClick={() => setEditingPromise(false)}>Cancel</button>
        </div>
      </form>
    )}

    {item.accepted_at && item.balance_minor > 0 && (item.upi_uri ? (
      <div className="bp-upi-card">
        <div className="bp-upi-head">
          <div className="bp-upi-head-left">
            <span className="bp-upi-icon" aria-hidden="true"><Smartphone size={18}/></span>
            <div>
              <strong>Pay {amount(item.balance_minor, item.currency)} via UPI</strong>
              <small>Instant bank transfer to supplier</small>
            </div>
          </div>
          <span className="bd-tag is-mint">UPI ready</span>
        </div>
        {item.upi_id && (
          <div className="bp-upi-id-row">
            <code>{item.upi_id}</code>
            <button type="button" className="bp-copy-btn" onClick={copyUpi}>
              {copiedUpi ? <><Check size={12}/> Copied</> : <><Copy size={12}/> Copy ID</>}
            </button>
          </div>
        )}
        <a className="bp-upi-btn" href={item.upi_uri}>
          Pay now in a UPI app <ExternalLink size={15}/>
        </a>
        <p className="bp-upi-note">You can also copy the UPI ID into any payment app. After transferring, upload the receipt below for verification.</p>
      </div>
    ) : (
      <div className="bd-notice" style={{margin: 0}}>
        Use your supplier’s bank transfer instructions, then upload the payment receipt below.
      </div>
    ))}

    <form className="bp-upload-card" onSubmit={share}>
      <div className="bp-upload-head">
        <strong><Upload size={15}/> Send receipt or document</strong>
        <span className="bd-tag">{shareReceipt ? "Reports payment" : "Supporting file"}</span>
      </div>
      <div className="bp-mode-switch" role="group" aria-label="Attachment type">
        <button type="button" aria-pressed={shareReceipt} onClick={() => setShareReceipt(true)}>Payment receipt</button>
        <button type="button" aria-pressed={!shareReceipt} onClick={() => setShareReceipt(false)}>Bill / document</button>
      </div>
      {shareReceipt && (
        <div className="form-grid">
          <label>Bank or UPI transaction reference
            <input name="reference" maxLength={120} placeholder="e.g. UTR or UPI ref" required/>
          </label>
          <label>Amount paid in {item.currency}
            <input name="amount" type="number" min="0.01" step="0.01"
              defaultValue={item.balance_minor > 0 ? (item.balance_minor / 100).toFixed(2) : ""} required/>
          </label>
        </div>
      )}
      <label className={"bp-dropzone" + (selectedFile ? " has-file" : "")}>
        <input type="file" name="file" accept="application/pdf,image/jpeg,image/png,image/webp" required
          onChange={event => setSelectedFile(event.target.files?.[0] ?? null)}/>
        <Upload size={18} aria-hidden="true"/>
        <strong>{selectedFile ? selectedFile.name : "Click to choose PDF, PNG, JPEG, or WebP"}</strong>
        <small>{selectedFile
          ? `${(selectedFile.size / 1024).toFixed(0)} KB selected · click to change`
          : "Maximum file size 5 MB"}</small>
      </label>
      <p className="bp-upi-note">Your supplier receives this file directly. Reporting a receipt does not clear the balance until bank verification.</p>
      {shareReceipt && !item.accepted_at && (
        <p className="bd-tag is-amber" style={{width: "fit-content"}}>Accept the payment request above to send payment proof.</p>
      )}
      <div>
        <button disabled={busy || (shareReceipt && !item.accepted_at)} style={{width: "100%", minHeight: "2.45rem"}}>
          <Send size={14}/> {busy ? "Sending…" : "Send to supplier"}
        </button>
      </div>
    </form>

    {error && <p className="error" role="alert" style={{margin: 0}}>{error}</p>}
    {status && <p role="status" className="bd-notice" style={{margin: 0}}>{status}</p>}
  </div>;
}

function SupplierRequestDetail({item, asOf, path, fail, openPayments, editor, reload}: {
  item: PaymentRequest; asOf?: string; path: string; fail: (error: unknown) => void; openPayments?: () => void;
  editor?: boolean; reload: () => void;
}) {
  const [confirming, setConfirming] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  async function confirm(event: FormEvent<HTMLFormElement>, id: string) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true); setStatus("");
    try {
      await api(path + "/" + item.id + "/evidence/" + id + "/confirm", "POST", {
        bank_reference: fields.get("reference"), received_date: fields.get("date"),
      });
      setStatus("Payment recorded and balance updated. The buyer was notified.");
      setConfirming(undefined);
      reload();
    } catch (error) {fail(error);}
    finally {setBusy(false);}
  }
  const paidMinor = Math.max(0, item.amount_minor - item.balance_minor);
  const paidPct = item.amount_minor > 0 ? Math.min(100, Math.round((paidMinor / item.amount_minor) * 100)) : 0;
  const outcome = promiseOutcome(item, asOf);

  return <>
    <div className="col-request-strip" aria-label={`Invoice ${item.number} summary`}>
      <div className="col-strip-cell">
        <span>Originally requested</span>
        <strong>{amount(item.amount_minor, item.currency)}</strong>
      </div>
      <div className="col-strip-cell">
        <span>Paid / matched</span>
        <strong style={{color: "#17634c"}}>{amount(paidMinor, item.currency)}</strong>
      </div>
      <div className="col-strip-cell">
        <span>Outstanding</span>
        <strong style={{color: outcome?.state === "failed" ? "#9c2f28" : item.balance_minor > 0 ? "#8a4f0f" : "#17634c"}}>
          {amount(item.balance_minor, item.currency)}
        </strong>
      </div>
      <div className="col-strip-cell">
        <span>Request sent</span>
        <strong>{when(item.created_at)}</strong>
      </div>
      <div className="col-strip-cell">
        <span>Invoice due date</span>
        <strong>{item.due_date ?? "Not specified"}</strong>
      </div>
      <div className="col-strip-progress">
        <div className="wb-bar" aria-hidden="true"><i style={{width: `${paidPct}%`}}/></div>
        <small>{paidPct}% settled</small>
      </div>
    </div>

    <div className="wb-panel-body" style={{display: "grid", gap: "1rem"}}>
      {outcome && <div className={"col-promise-banner is-" + outcome.state} role="status">
        <span className="col-promise-icon" aria-hidden="true">
          {outcome.state === "failed" ? <AlertTriangle size={18}/> : outcome.state === "fulfilled" ? <CheckCircle2 size={18}/> : <Clock size={18}/>}
        </span>
        <div className="col-promise-copy">
          <strong>{outcome.label}</strong>
          <p>{outcome.detail}</p>
        </div>
        <StatusBadge tone={outcome.tone}>
          {outcome.state === "fulfilled" ? "Completed" : outcome.state === "failed" ? "Missed" : outcome.state === "due_today" ? "Due today" : "In progress"}
        </StatusBadge>
      </div>}

      <div className="col-detail-grid">
        <div className="col-subcard">
          <div>
            <span className="col-section-label">Message to buyer</span>
            <p className="col-msg-box">{item.message}</p>
          </div>
          <div>
            <span className="col-section-label">Buyer response</span>
            <ol className="col-timeline">
              <li className={item.accepted_at ? "is-confirmed" : undefined}>
                <strong>{item.accepted_at ? "Request accepted" : "Awaiting acceptance"}</strong>
                <span>{item.accepted_at ? when(item.accepted_at) : "The buyer has not accepted this request yet."}</span>
              </li>
              {outcome && <li className={outcome.state === "failed" ? "is-failed" : outcome.state === "fulfilled" ? "is-confirmed" : "is-pending"}>
                <div style={{display: "flex", flexWrap: "wrap", alignItems: "center", gap: ".45rem"}}>
                  <strong>{outcome.label}</strong>
                  <StatusBadge tone={outcome.tone}>
                    {outcome.state === "fulfilled" ? "Completed" : outcome.state === "failed" ? "Failed" : outcome.state === "due_today" ? "Due today" : "Pending"}
                  </StatusBadge>
                </div>
                <div className={"col-timeline-note " + (outcome.state === "failed" ? "is-failed" : outcome.state === "fulfilled" ? "" : "is-pending")}>
                  <span>{amount(item.promised_minor!, item.currency)} by {item.promised_date}</span>
                  <small>{outcome.detail}</small>
                </div>
                {item.promised_at && <small>Confirmed {when(item.promised_at)}</small>}
              </li>}
              {item.balance_minor === 0 && <li className="is-confirmed">
                <strong>No outstanding balance</strong>
                <span>Payments have been allocated to this invoice.</span>
              </li>}
            </ol>
          </div>
        </div>

        <div className="col-subcard">
          <div style={{display: "flex", alignItems: "center", justifyContent: "space-between", gap: ".5rem"}}>
            <span className="col-section-label" style={{margin: 0}}>Shared files</span>
            <span className="count-pill">{item.evidence.length}</span>
          </div>
          {!item.evidence.length && <p style={{margin: 0, fontSize: ".85rem"}}>The buyer’s bills and payment receipts will appear here when shared.</p>}
          {item.evidence.map(file => {
            const matched = file.amount_minor !== null && file.allocated_minor >= file.amount_minor;
            return <article className={"col-file-card" + (matched ? " is-matched" : "")} key={file.id}>
              <div className="col-file-head">
                <span className="col-orb" style={{width: "2.1rem", height: "2.1rem"}} aria-hidden="true"><FileText size={15}/></span>
                <div style={{flex: 1, minWidth: 0}}>
                  <strong>{file.filename}</strong>
                  <small style={{display: "block"}}>Shared {when(file.created_at)}</small>
                </div>
                {file.amount_minor !== null && (
                  <StatusBadge tone={matched ? "success" : "warning"}>{matched ? "Matched" : "Pending"}</StatusBadge>
                )}
                <button type="button" className="wb-icon-btn" aria-label={"Download " + file.filename}
                  title={"Download " + file.filename}
                  onClick={() => download(path + "/" + item.id + "/evidence/" + file.id, file.filename).catch(fail)}>
                  <Download size={14}/>
                </button>
              </div>
              {file.amount_minor !== null && <dl className="inv-calm-box">
                <div><dt>Buyer reported</dt><dd>{amount(file.amount_minor, item.currency)}</dd></div>
                <div><dt>Transaction ref</dt><dd>{file.reference ?? "Not provided"}</dd></div>
                <div><dt>Matched to invoice</dt><dd>{amount(file.allocated_minor, item.currency)}</dd></div>
              </dl>}
              {file.amount_minor !== null && file.allocated_minor < file.amount_minor && <>
                <span className="file-pending">Awaiting bank reconciliation</span>
                {editor && file.allocated_minor === 0 && file.amount_minor <= item.balance_minor &&
                  (confirming === file.id ? <form className="col-form-card" onSubmit={event => void confirm(event, file.id)}>
                    <p style={{margin: 0, fontSize: ".82rem"}}>Confirm only after seeing {amount(file.amount_minor, item.currency)} credited in your bank account.</p>
                    <div className="form-grid">
                      <label>Bank transaction reference<input name="reference" required maxLength={120} pattern="[^@]+"
                        defaultValue={file.reference?.includes("@") ? "" : file.reference ?? ""}/></label>
                      <label>Date credited<input name="date" type="date" required/></label>
                    </div>
                    <div className="actions">
                      <button disabled={busy} className="wb-btn-sm">Confirm & apply payment</button>
                      <button type="button" className="secondary wb-btn-sm" disabled={busy} onClick={() => setConfirming(undefined)}>Cancel</button>
                    </div>
                  </form> : <button type="button" className="secondary wb-btn-sm" style={{justifySelf: "start"}}
                    onClick={() => setConfirming(file.id)}>Record verified payment</button>)}
              </>}
            </article>;
          })}
          {status && <p role="status" className="ap-notice" style={{margin: 0}}>{status}</p>}
          {openPayments && item.evidence.some(file => file.reference && file.allocated_minor < (file.amount_minor ?? 0)) &&
            <button type="button" className="secondary wb-btn-sm" style={{justifySelf: "start"}} onClick={openPayments}>
              Open Payments to reconcile
            </button>}
        </div>
      </div>
    </div>
  </>;
}

export function LivePaymentRequests({buyerId, editor, openPayments, alerts, paymentVersion}: {
  buyerId?: string; editor?: boolean; openPayments?: () => void; alerts?: PortalAlerts; paymentVersion?: string;
}) {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [composing, setComposing] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [page, setPage] = useState<Page<PaymentRequest> & {as_of: string}>();
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const path = base + (buyerId ? "/inboxes/" + buyerId : "/requests");
  const reload = () => setRevision(value => value + 1);
  useEffect(() => {
    let active = true;
    setError("");
    api<Page<PaymentRequest> & {as_of: string}>(path + "?offset=" + offset).then(result => {if (active) setPage(result);})
      .catch(error => {if (active) setError(problem(error));});
    return () => {active = false;};
  }, [path, offset, revision, paymentVersion]);
  const rows = page?.items ?? [];
  const statusKey = (item: PaymentRequest) => item.superseded_at ? "history" : item.balance_minor === 0 ? "paid" :
    hasPromise(item) ? "promised" : item.accepted_at ? "accepted" : "waiting";
  const visible = buyerId ? rows : rows.filter(item =>
    (filter === "all" || statusKey(item) === filter) &&
    (item.number + " " + item.buyer).toLowerCase().includes(search.toLowerCase())
  );
  const waitingCount = rows.filter(item => statusKey(item) === "waiting").length;
  const promisedCount = rows.filter(item => statusKey(item) === "promised").length;
  const paidCount = rows.filter(item => statusKey(item) === "paid").length;
  const toggleKpi = (key: string) => setFilter(cur => cur === key && key !== "all" ? "all" : key);
  const toggleOpen = (id: string) => setExpanded(prev => ({...prev, [id]: !prev[id]}));

  if (buyerId) {
    const waitingBuyer = rows.filter(item => statusKey(item) === "waiting").length;
    const promisedBuyer = rows.filter(item => statusKey(item) === "promised").length;
    const paidBuyer = rows.filter(item => statusKey(item) === "paid").length;
    const primaryCurrency = rows[0]?.currency ?? "INR";
    const totalDueMinor = rows.reduce((sum, item) => sum +
      (item.currency === primaryCurrency && !item.superseded_at ? item.balance_minor : 0), 0);
    const buyerVisible = rows.filter(item =>
      (filter === "all" || statusKey(item) === filter) &&
      (item.number + " " + item.message).toLowerCase().includes(search.toLowerCase()),
    );

    return <div className="bd-stack">
      <div className="bd-kpis" role="group" aria-label="Payment requests summary">
        <button type="button" className="bd-kpi is-mint" aria-pressed={filter === "all"} onClick={() => toggleKpi("all")}>
          <div className="bd-kpi-top"><span>Total due on page</span><span className="bd-kpi-icon" aria-hidden="true"><Wallet size={15}/></span></div>
          <div className="bd-kpi-value">{page ? amount(totalDueMinor, primaryCurrency) : "—"}</div>
          <div className="bd-kpi-sub">{rows.length} {rows.length === 1 ? "request" : "requests"} received</div>
        </button>
        <button type="button" className="bd-kpi is-violet" aria-pressed={filter === "waiting"} onClick={() => toggleKpi("waiting")}>
          <div className="bd-kpi-top"><span>Awaiting acceptance</span><span className="bd-kpi-icon" aria-hidden="true"><Clock size={15}/></span></div>
          <div className="bd-kpi-value">{page ? waitingBuyer : "—"}</div>
          <div className="bd-kpi-sub">Confirm to unlock UPI &amp; proof</div>
        </button>
        <button type="button" className="bd-kpi is-amber" aria-pressed={filter === "promised"} onClick={() => toggleKpi("promised")}>
          <div className="bd-kpi-top"><span>Promises confirmed</span><span className="bd-kpi-icon" aria-hidden="true"><CalendarCheck2 size={15}/></span></div>
          <div className="bd-kpi-value">{page ? promisedBuyer : "—"}</div>
          <div className="bd-kpi-sub">Scheduled commitments</div>
        </button>
        <button type="button" className="bd-kpi is-rose" aria-pressed={filter === "paid"} onClick={() => toggleKpi("paid")}>
          <div className="bd-kpi-top"><span>Paid &amp; settled</span><span className="bd-kpi-icon" aria-hidden="true"><CheckCircle2 size={15}/></span></div>
          <div className="bd-kpi-value">{page ? paidBuyer : "—"}</div>
          <div className="bd-kpi-sub">Cleared invoices</div>
        </button>
      </div>

      {editor && <SendPaymentRequest onSent={() => {setOffset(0); reload();}}/>}

      <section className="bd-panel" aria-label="Requests from your supplier">
        <div className="bd-panel-head">
          <div>
            <h2>Requests from your supplier <UnreadDot show={!!alerts?.unread.has("requests")}/></h2>
            <p>Review requested amounts, accept or promise a payment date, pay via UPI, and upload transfer receipts.</p>
          </div>
          <button type="button" className="secondary" onClick={() => {alerts?.markSeen("requests"); reload();}}>
            <RefreshCw size={15}/> Refresh
          </button>
        </div>

        <div className="bd-toolbar">
          <div className="bd-search">
            <Search size={15} aria-hidden="true"/>
            <input type="search" aria-label="Search payment requests" placeholder="Search invoice number or message…"
              value={search} onChange={e => setSearch(e.target.value)}/>
          </div>
          <div className="bd-pills" role="group" aria-label="Filter payment requests">
            {([
              ["all", `All (${rows.length})`],
              ["waiting", `Awaiting (${waitingBuyer})`],
              ["accepted", "Accepted"],
              ["promised", `Promised (${promisedBuyer})`],
              ["paid", `Paid (${paidBuyer})`],
              ["history", "History"],
            ] as const).map(([key, text]) => <button key={key} type="button" className="bd-pill"
              aria-pressed={filter === key} onClick={() => setFilter(key)}>{text}</button>)}
          </div>
        </div>

        {error && <p className="error" role="alert" style={{margin: ".85rem 1.3rem 0"}}>{error}</p>}
        {!page && !error && <div className="bd-empty" role="status">Loading payment requests…</div>}
        {page && buyerVisible.length === 0 && <div className="bd-empty">
          <CreditCard size={26} aria-hidden="true"/>
          <strong>{rows.length ? "No matching requests" : "No payment requests yet"}</strong>
          <p>{rows.length ? "Try adjusting your search or filter pills." : "Payment requests your supplier sends will appear here."}</p>
        </div>}

        {buyerVisible.map(item => {
          const isOpen = !!expanded[item.id];
          const state = statusKey(item);
          const paidMinor = Math.max(0, item.amount_minor - item.balance_minor);
          const paidPct = item.amount_minor > 0 ? Math.min(100, Math.round((paidMinor / item.amount_minor) * 100)) : 0;
          const orbClass = state === "waiting" ? " is-amber" : state === "accepted" ? " is-violet" : "";

          const dueLabel = item.superseded_at ? undefined : unpaidDueLabel(item.due_date, item.balance_minor, page?.as_of);
          return <article className={"bd-row" + (isOpen ? " is-open" : "")} data-unpaid-due={dueLabel ? "true" : undefined} key={item.id}>
            <div className="bp-row-summary" onClick={() => toggleOpen(item.id)}>
              <span className={"bd-orb bp-orb" + orbClass} aria-hidden="true"><CreditCard size={18}/></span>

              <div>
                <div className="bd-title-line">
                  <button type="button" className="bd-title-btn" aria-expanded={isOpen}
                    onClick={e => {e.stopPropagation(); toggleOpen(item.id);}}>
                    Invoice {item.number}
                  </button>
                  {dueLabel && <span className="buyer-unpaid-badge">{dueLabel}</span>}
                  {item.upi_uri && item.balance_minor > 0 && <span className="bd-tag is-mint">UPI</span>}
                  {item.evidence.length > 0 && <span className="bd-tag">{item.evidence.length} {item.evidence.length === 1 ? "file" : "files"}</span>}
                </div>
                <div className="bd-subline">
                  <span>{item.due_date ? `Due ${item.due_date}` : "No due date"}</span>
                  <span>· Requested {amount(item.amount_minor, item.currency)}</span>
                </div>
              </div>

              <div className="bp-progress-col">
                <div className="bp-progress-meta">
                  <span>{paidPct}% settled</span>
                  <span>{amount(paidMinor, item.currency)} paid</span>
                </div>
                <div className="bp-progress-track" aria-hidden="true"><i style={{width: `${paidPct}%`}}/></div>
              </div>

              <div className="bd-amount">
                <small>{item.superseded_at ? "Current invoice balance" : item.balance_minor > 0 ? "Remaining due" : "Settled"}</small>
                <strong>{amount(item.balance_minor, item.currency)}</strong>
              </div>

              <div className="actions" style={{flexWrap: "nowrap"}} onClick={e => e.stopPropagation()}>
                <span className={"bd-tag " + (state === "waiting" ? "is-amber" : "is-mint")}>{requestStatus(item)}</span>
                <button type="button" className="secondary" style={{minHeight: "2.1rem", padding: ".32rem .68rem", fontSize: ".8rem"}}
                  aria-expanded={isOpen} onClick={() => toggleOpen(item.id)}>
                  {isOpen ? "Hide" : "Open"} <ChevronDown size={14} className="bd-chevron"/>
                </button>
              </div>
            </div>

            {isOpen && <div className="bd-drawer">
              <section className="bd-drawer-card" aria-label={`Invoice ${item.number} payment details`}>
                <div className="bd-drawer-head">
                  <div className="actions">
                    <h3>Invoice {item.number}</h3>
                    <span className={"bd-tag " + (state === "waiting" ? "is-amber" : "is-mint")}>{requestStatus(item)}</span>
                  </div>
                  <button type="button" className="secondary" style={{minHeight: "2rem", padding: ".28rem .65rem", fontSize: ".8rem"}}
                    onClick={() => toggleOpen(item.id)}><X size={14}/> Close</button>
                </div>

                <dl className="bd-stats">
                  <div className="bd-stat"><dt>Originally requested</dt><dd>{amount(item.amount_minor, item.currency)}</dd></div>
                  <div className="bd-stat"><dt>Paid / allocated</dt><dd>{amount(paidMinor, item.currency)}</dd></div>
                  <div className="bd-stat"><dt>Remaining due</dt><dd style={{color: item.balance_minor > 0 ? "#8a4f0f" : "#17634c"}}>{amount(item.balance_minor, item.currency)}</dd></div>
                  <div className="bd-stat"><dt>Invoice due date</dt><dd>{item.due_date ?? "Not specified"}</dd></div>
                </dl>

                <div className="bp-workspace">
                  <div className="bp-col">
                    <div>
                      <p className="bd-section-label">Message from supplier</p>
                      <p className="bp-msg-box">{item.message}</p>
                    </div>

                    <div>
                      <p className="bd-section-label">Payment progress</p>
                      <ol className="bp-timeline">
                        <li className="is-done">
                          <strong>Request received</strong>
                          <span>{when(item.created_at)}</span>
                        </li>
                        <li className={item.accepted_at ? "is-done" : undefined}>
                          <strong>{item.accepted_at ? "Accepted by you" : "Awaiting your acceptance"}</strong>
                          <span>{item.accepted_at ? when(item.accepted_at) : "Accept to unlock UPI payment & receipt sharing."}</span>
                        </li>
                        {hasPromise(item) && <li className="is-done">
                          <strong>Payment promise confirmed</strong>
                          <span>{amount(item.promised_minor!, item.currency)} by {item.promised_date}{item.promised_at ? ` · ${when(item.promised_at)}` : ""}</span>
                        </li>}
                        <li className={item.balance_minor === 0 ? "is-done" : undefined}>
                          <strong>{item.balance_minor === 0 ? "Fully paid & reconciled" : "Balance settlement"}</strong>
                          <span>{item.balance_minor === 0 ? "No remaining balance due." : `${amount(item.balance_minor, item.currency)} left to verify`}</span>
                        </li>
                      </ol>
                    </div>

                    {item.evidence.length > 0 && <div>
                      <p className="bd-section-label">Shared receipts &amp; files ({item.evidence.length})</p>
                      <div style={{display: "grid", gap: ".55rem"}}>
                        {item.evidence.map(file => {
                          const matched = file.amount_minor !== null && file.allocated_minor >= file.amount_minor;
                          return <article key={file.id} className={"bd-doc-card" + (matched ? " is-done" : "")}>
                            <div style={{display: "flex", alignItems: "center", justifyContent: "space-between", gap: ".5rem"}}>
                              <div style={{minWidth: 0}}>
                                <strong style={{display: "block", overflowWrap: "anywhere"}}>{file.filename}</strong>
                                <small>Shared {when(file.created_at)}</small>
                              </div>
                              {file.amount_minor !== null && (
                                <span className={"bd-tag " + (matched ? "is-mint" : "is-amber")}>
                                  {matched ? "Matched" : "Pending check"}
                                </span>
                              )}
                            </div>
                            {file.amount_minor !== null && <dl className="bp-file-kv">
                              <div><dt>Reference</dt><dd>{file.reference ?? "—"}</dd></div>
                              <div><dt>Reported</dt><dd>{amount(file.amount_minor, item.currency)}</dd></div>
                              <div><dt>Matched</dt><dd>{amount(file.allocated_minor, item.currency)}</dd></div>
                            </dl>}
                          </article>;
                        })}
                      </div>
                    </div>}
                  </div>

                  <div className="bp-col">
                    <BuyerActions item={item} path={path + "/" + item.id} reload={reload} onPromiseSaved={promise => {
                      setPage(current => current && {
                        ...current, items: current.items.map(row => row.id === item.id ? {...row, ...promise} : row),
                      });
                    }}/>
                  </div>
                </div>
              </section>
            </div>}
          </article>;
        })}

        {(offset > 0 || page?.has_more) && <div className="actions" style={{padding: ".85rem 1.3rem", borderTop: "1px solid #e6eee8"}}>
          <Pager offset={offset} more={page?.has_more} size={25} onChange={setOffset}/>
        </div>}
      </section>
    </div>;
  }

  return <div className="col-workspace col-tab-pane">
    <div className="wb-kpis" role="group" aria-label="Payment request totals">
      <button type="button" className="wb-kpi is-highlight" aria-pressed={filter === "all"} onClick={() => toggleKpi("all")}>
        <div className="wb-kpi-top"><span>Requests on this page</span><span className="wb-kpi-icon" aria-hidden="true"><Send size={16}/></span></div>
        <div className="wb-kpi-value">{page ? rows.length : "—"}</div>
        <div className="wb-kpi-sub"><span>Sent to buyer portals</span></div>
      </button>
      <button type="button" className="wb-kpi is-violet" aria-pressed={filter === "waiting"} onClick={() => toggleKpi("waiting")}>
        <div className="wb-kpi-top"><span>Awaiting acceptance</span><span className="wb-kpi-icon" aria-hidden="true"><Clock size={16}/></span></div>
        <div className="wb-kpi-value">{page ? waitingCount : "—"}</div>
        <div className="wb-kpi-sub"><span>On this page</span></div>
      </button>
      <button type="button" className="wb-kpi is-warn" aria-pressed={filter === "promised"} onClick={() => toggleKpi("promised")}>
        <div className="wb-kpi-top"><span>Payment promises</span><span className="wb-kpi-icon" aria-hidden="true"><CalendarCheck2 size={16}/></span></div>
        <div className="wb-kpi-value">{page ? promisedCount : "—"}</div>
        <div className="wb-kpi-sub"><span>Confirmed · outstanding balance</span></div>
      </button>
      <button type="button" className="wb-kpi is-rose" aria-pressed={filter === "paid"} onClick={() => toggleKpi("paid")}>
        <div className="wb-kpi-top"><span>Fully paid</span><span className="wb-kpi-icon" aria-hidden="true"><CheckCircle2 size={16}/></span></div>
        <div className="wb-kpi-value">{page ? paidCount : "—"}</div>
        <div className="wb-kpi-sub"><span>On this page · balance cleared</span></div>
      </button>
    </div>

    {editor && composing && <SendPaymentRequest onSent={() => {setOffset(0); setComposing(false); reload();}} onClose={() => setComposing(false)}/>}

    <section className="wb-panel" aria-label="Buyer payment requests">
      <div className="wb-panel-head">
        <div>
          <span className="eyebrow">PAYMENT FOLLOW-UP</span>
          <h2>Buyer payment requests <UnreadDot show={!!alerts?.unread.has("requests")}/></h2>
          <p>Click any request row to inspect messages, promise timelines, and shared receipts.</p>
        </div>
        <div className="actions">
          <button type="button" className="secondary wb-btn-sm" onClick={() => {alerts?.markSeen("requests"); reload();}}>
            <RefreshCw size={14}/> Refresh
          </button>
          {editor && <button type="button" className="wb-btn-sm" aria-expanded={composing} onClick={() => setComposing(!composing)}>
            <Plus size={15}/> {composing ? "Close request" : "New payment request"}
          </button>}
        </div>
      </div>

      <div className="wb-toolbar">
        <div className="wb-toolbar-left">
          <label className="wb-search" style={{margin: 0}}>
            <Search size={16} aria-hidden="true"/>
            <input aria-label="Search payment requests on this page" placeholder="Search buyer or invoice number…"
              value={search} onChange={e => setSearch(e.target.value)}/>
          </label>
        </div>
        <div className="wb-filter-pills" role="group" aria-label="Request status filter">
          {([
            ["all", "All"],
            ["waiting", "Awaiting"],
            ["accepted", "Accepted"],
            ["promised", "Promised"],
            ["paid", "Paid"],
            ["history", "History"],
          ] as const).map(([key, text]) => <button key={key} type="button" className="wb-filter-pill"
            aria-pressed={filter === key} onClick={() => setFilter(key)}>{text}</button>)}
        </div>
      </div>

      {error && <p className="error" role="alert" style={{margin: ".85rem 1.3rem 0"}}>{error}</p>}
      {!page && !error && <div className="wb-empty" role="status">Loading payment requests…</div>}
      {page && !visible.length && <div className="wb-empty">
        <CreditCard size={24} aria-hidden="true"/>
        <strong>{rows.length ? "No matching requests" : "No requests yet"}</strong>
        <p>{rows.length ? "Try another search or status filter." : "Create a payment request to start a conversation about an outstanding invoice."}</p>
      </div>}

      {!!visible.length && <div className="wb-list">
        {visible.map(item => {
          const isOpen = !!expanded[item.id];
          const state = statusKey(item);
          const outcome = promiseOutcome(item, page?.as_of);
          const failedPromise = outcome?.state === "failed";
          const orbClass = failedPromise ? " is-rose" : state === "waiting" ? " is-amber" : state === "accepted" ? " is-violet" : "";
          const badgeTone = requestTone(item, page?.as_of);
          const badgeText = requestStatus(item, page?.as_of);
          return <article className={"col-row" + (isOpen ? " is-open" : "") + (failedPromise ? " is-promise-failed" : "")} key={item.id}>
            <div className="col-row-summary" onClick={() => toggleOpen(item.id)}>
              <span className={"col-orb" + orbClass} aria-hidden="true"><CreditCard size={18}/></span>
              <div className="col-main">
                <div className="col-title-line">
                  <button type="button" className="col-title-btn" aria-expanded={isOpen}
                    onClick={event => {event.stopPropagation(); toggleOpen(item.id);}}>
                    Invoice {item.number}
                  </button>
                  <span className="col-tag">{item.buyer}</span>
                </div>
                <div className="col-subline">
                  <span>{item.due_date ? `Due ${item.due_date}` : "No due date"}</span>
                  {item.evidence.length > 0 && <span className="col-tag">{item.evidence.length} {item.evidence.length === 1 ? "file" : "files"}</span>}
                  {failedPromise && <span className="col-tag" style={{background: "#fdebe8", borderColor: "#f0cbc5", color: "#9c2f28"}}>
                    {amount(outcome!.shortfallMinor, item.currency)} short
                  </span>}
                </div>
              </div>

              <div className="col-preview-col" style={{justifyItems: "end", textAlign: "right"}}>
                <div className="col-amount-col">
                  <small>Outstanding</small>
                  <strong style={{color: failedPromise ? "#9c2f28" : undefined}}>{amount(item.balance_minor, item.currency)}</strong>
                </div>
              </div>

              <div className="col-actions" onClick={event => event.stopPropagation()}>
                <StatusBadge tone={badgeTone}>{badgeText}</StatusBadge>
                <button type="button" className="secondary wb-toggle-btn" aria-expanded={isOpen}
                  onClick={() => toggleOpen(item.id)}>
                  {isOpen ? "Hide" : "Details"} <ChevronDown size={14} className="wb-chevron"/>
                </button>
              </div>
            </div>

            {isOpen && <div className="col-drawer">
              <section className="wb-ledger-card" aria-label={`Invoice ${item.number} request details`}>
                <div className="wb-ledger-head">
                  <div className="wb-ledger-title-group">
                    <h3>Invoice {item.number} · {item.buyer}</h3>
                    <StatusBadge tone={badgeTone}>{badgeText}</StatusBadge>
                  </div>
                  <button type="button" className="secondary wb-btn-sm" onClick={() => toggleOpen(item.id)}>
                    <X size={14}/> Close
                  </button>
                </div>
                <SupplierRequestDetail item={item} asOf={page?.as_of} path={path} fail={err => setError(problem(err))}
                  openPayments={openPayments} editor={editor} reload={reload}/>
              </section>
            </div>}
          </article>;
        })}
      </div>}

      {(offset > 0 || page?.has_more) && <div className="wb-panel-footer">
        <span>Page {offset / 25 + 1}</span>
        <Pager offset={offset} more={page?.has_more} size={25} onChange={setOffset}/>
      </div>}
    </section>
  </div>;
}
