import { NotificationSound, UnreadDot, usePortalNotifications } from "./PortalNotifications";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, MouseEvent, ReactNode } from "react";
import { AlertTriangle, ArrowLeft, ArrowRight, Building2, Check, CheckCheck, CheckCircle2, ChevronDown, CircleCheck, Clock,
  Copy, CreditCard, Download, FileText, LayoutGrid, LogOut, Mail, Paperclip, RefreshCw, Scale, Search, Send, Settings,
  Sparkles, Wallet, X } from "lucide-react";
import { ApiError, api, authenticateBuyer, download, signOut } from "./api/client";
import type { Buyer } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { unpaidDueLabel } from "./invoiceDueStatus";
import { BuyerUpdates } from "./BuyerUpdates";
import { BuyerDocuments } from "./BuyerDocuments";
import { BuyerDisputes } from "./BuyerDisputes";
import { BuyerAttendant } from "./BuyerAttendant";
import { BuyerInvoiceCards } from "./BuyerInvoiceCards";
import { BuyerActivityAlert, NewInvoiceAlertDialog, NewInvoiceBanner, useNewBuyerInvoices } from "./BuyerInvoiceAlert";
import { BuyerBalances } from "./BuyerBalances";
import { LivePaymentRequests } from "./LivePaymentRequests";
import { usePaymentUpdates } from "./usePaymentUpdates";
import { displaySubject, useMessageClock, useMessageReads } from "./MessageRow";
import { PhoneField, PhoneSettings } from "./PhoneSettings";
import "./buyer-portal.css";
import "./buyer-messages.css";
import "./buyer-disputes.css";
import "./buyer-payments.css";

const errorText = (error: unknown) => error instanceof Error ? error.message : "Request failed";
type Access = {status: string; email: string | null};
type Account = {id: string; buyer: string; supplier: string};
type Reply = {id: string; body: string; created_at: number};
type InboxItem = {id: string; invoice_id: string; number: string; subject: string; body: string; kind: string; created_at: number;
  sent_at?: number | null; has_document: boolean; replies: Reply[]};
type Inbox = {items: InboxItem[]; has_more: boolean};
type PortalUpdate = {id: string; kind: "payment_update" | "extension_request" | "general"; body: string;
  requested_date: string | null; created_at: number};
type SubmissionPage = {items: {id: string; number: string; total_minor: number; currency: string;
  paid_minor: number; balance_minor: number; due_date: string | null;
  status: string; submitted_at: number}[]; has_more: boolean; as_of: string};

const sections = {
  overview: {label: "Overview", icon: LayoutGrid},
  invoices: {label: "Invoices", icon: FileText},
  payments: {label: "Payment requests", icon: CreditCard},
  messages: {label: "Messages", icon: Mail},
  disputes: {label: "Disputes", icon: Scale},
  documents: {label: "Documents", icon: FileText},
  settings: {label: "Contact settings", icon: Settings},
};
type PortalSection = keyof typeof sections;
type Destination = "payments" | "invoices" | "disputes" | "messages";
const destinations: Destination[] = ["payments", "invoices", "disputes", "messages"];
const sectionLinks = Object.entries(sections) as [PortalSection, (typeof sections)[PortalSection]][];

function currentSection(): PortalSection {
  const value = new URLSearchParams(window.location.search).get("view");
  return sectionLinks.find(([section]) => section === value)?.[0] ?? "overview";
}

function portalHref(section: PortalSection, accountId = "", signup = false) {
  const query = new URLSearchParams("buyer=");
  if (section !== "overview") query.set("view", section);
  if (accountId) query.set("account", accountId);
  if (signup) query.set("signup", "");
  return "?" + query.toString();
}

const dateLabel = (stamp: number) => new Intl.DateTimeFormat(undefined, {dateStyle: "medium"}).format(stamp * 1000);
const timeLabel = (stamp: number) => new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"})
  .format(stamp * 1000);

function PortalBrand() {
  return <div className="buyer-brand"><span className="buyer-brand-mark"><Wallet size={21}/></span>
    <div><strong>PayRecover</strong><small>Buyer portal</small></div>
  </div>;
}

function EmptyState({icon: Icon, title, children}: {
  icon: typeof Mail; title: string; children?: ReactNode;
}) {
  return <div className="buyer-empty">
    <span className="buyer-icon"><Icon size={23}/></span><strong>{title}</strong>
    {children && <p>{children}</p>}
  </div>;
}

function SubmittedInvoices({path, paymentVersion, onReviewed}: {
  path: string; paymentVersion: string; onReviewed?: () => void;
}) {
  const [page, setPage] = useState<SubmissionPage>();
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<"all" | "pending" | "accepted" | "rejected" | "due">("all");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [copiedId, setCopiedId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState<string>();
  const load = () => api<SubmissionPage>(path + "?offset=" + offset).then(setPage);
  const fail = (failure: unknown) => setError(errorText(failure));
  useEffect(() => {void load().catch(fail);}, [path, offset, paymentVersion]);
  async function review(id: string, status: "accepted" | "rejected", reason?: string) {
    setBusy(true); setError("");
    try {
      await api(path + "/" + id + "/decision", "POST", {status, reason});
      setRejecting(undefined);
      await load();
      onReviewed?.();
    } catch (failure) {fail(failure);}
    finally {setBusy(false);}
  }
  function copyReceipt(id: string) {
    void navigator.clipboard?.writeText(id).then(() => {
      setCopiedId(id);
      window.setTimeout(() => setCopiedId(""), 1800);
    }).catch(() => {});
  }
  const rows = page?.items ?? [];
  const pendingCount = rows.filter(item => item.status === "pending").length;
  const acceptedCount = rows.filter(item => item.status === "accepted").length;
  const rejectedCount = rows.filter(item => item.status === "rejected").length;
  const dueNowCount = page ? rows.filter(item => !!unpaidDueLabel(item.due_date, item.balance_minor, page.as_of)).length : 0;
  const primaryCurrency = rows[0]?.currency ?? "INR";
  const totalDueMinor = rows.reduce((sum, item) => sum + (item.currency === primaryCurrency ? item.balance_minor : 0), 0);
  const query = search.trim().toLowerCase();
  const visible = rows.filter(item => {
    const dueLabel = page ? unpaidDueLabel(item.due_date, item.balance_minor, page.as_of) : undefined;
    if (filter === "due" && !dueLabel) return false;
    if (filter !== "all" && filter !== "due" && item.status !== filter) return false;
    if (!query) return true;
    return [item.number, `invoice ${item.number}`, item.id, item.due_date ?? ""].some(value => value.toLowerCase().includes(query));
  });
  const toggleKpi = (next: typeof filter) => setFilter(cur => cur === next && next !== "all" ? "all" : next);
  const toggleOpen = (id: string) => setExpanded(prev => ({...prev, [id]: !prev[id]}));
  const statusTagClass = (status: string) =>
    status === "accepted" ? "bd-tag is-mint" : status === "rejected" ? "bd-tag is-rose" : "bd-tag is-amber";
  const statusText = (status: string) =>
    status === "pending" ? "Needs review" : status === "accepted" ? "Accepted" : status === "rejected" ? "Rejected" : status;

  return <div className="bd-stack" style={{marginTop: ".25rem"}}>
    <div className="bd-kpis" role="group" aria-label="Submitted invoices summary">
      <button type="button" className="bd-kpi is-mint" aria-pressed={filter === "all"} onClick={() => toggleKpi("all")}>
        <div className="bd-kpi-top"><span>Submitted invoices</span><span className="bd-kpi-icon" aria-hidden="true"><FileText size={15}/></span></div>
        <div className="bd-kpi-value">{page ? rows.length : "—"}</div>
        <div className="bd-kpi-sub">{page ? `${invoiceMoney((totalDueMinor / 100).toFixed(2), primaryCurrency)} due on page` : "Loading totals"}</div>
      </button>
      <button type="button" className="bd-kpi is-violet" aria-pressed={filter === "pending"} onClick={() => toggleKpi("pending")}>
        <div className="bd-kpi-top"><span>Needs review</span><span className="bd-kpi-icon" aria-hidden="true"><Clock size={15}/></span></div>
        <div className="bd-kpi-value">{page ? pendingCount : "—"}</div>
        <div className="bd-kpi-sub">Awaiting your decision</div>
      </button>
      <button type="button" className="bd-kpi is-amber" aria-pressed={filter === "accepted"} onClick={() => toggleKpi("accepted")}>
        <div className="bd-kpi-top"><span>Accepted</span><span className="bd-kpi-icon" aria-hidden="true"><CheckCircle2 size={15}/></span></div>
        <div className="bd-kpi-value">{page ? acceptedCount : "—"}</div>
        <div className="bd-kpi-sub">Approved invoices</div>
      </button>
      <button type="button" className="bd-kpi is-rose" aria-pressed={filter === (dueNowCount > 0 ? "due" : "rejected")}
        onClick={() => toggleKpi(dueNowCount > 0 ? "due" : "rejected")}>
        <div className="bd-kpi-top"><span>{dueNowCount > 0 ? "Due / overdue" : "Rejected"}</span><span className="bd-kpi-icon" aria-hidden="true"><AlertTriangle size={15}/></span></div>
        <div className="bd-kpi-value">{page ? (dueNowCount > 0 ? dueNowCount : rejectedCount) : "—"}</div>
        <div className="bd-kpi-sub">{dueNowCount > 0 ? `${rejectedCount} rejected on page` : "No invoices overdue"}</div>
      </button>
    </div>

    <section className="bd-panel" aria-label="Submitted invoices">
      <div className="bd-panel-head">
        <div>
          <h2>Submitted invoices</h2>
          <p>Click any invoice row to inspect receipt details, download copies, or accept and reject pending bills.</p>
        </div>
        <button type="button" className="secondary" onClick={() => {setError(""); void load().catch(fail);}}>
          <RefreshCw size={15}/> Refresh
        </button>
      </div>

      <div className="bd-toolbar">
        <div className="bd-search">
          <Search size={15} aria-hidden="true"/>
          <input type="search" aria-label="Search submitted invoices" placeholder="Search invoice number or receipt ID…"
            value={search} onChange={e => setSearch(e.target.value)}/>
        </div>
        <div className="bd-pills" role="group" aria-label="Filter submitted invoices">
          {([
            ["all", `All (${rows.length})`],
            ["pending", `Needs review (${pendingCount})`],
            ["accepted", `Accepted (${acceptedCount})`],
            ...(dueNowCount > 0 ? ([["due", `Due now (${dueNowCount})`]] as const) : []),
            ["rejected", `Rejected (${rejectedCount})`],
          ] as const).map(([key, text]) => <button key={key} type="button" className="bd-pill"
            aria-pressed={filter === key} onClick={() => setFilter(key)}>{text}</button>)}
        </div>
      </div>

      {error && <p role="alert" className="error" style={{margin: ".85rem 1.3rem 0"}}>{error}</p>}
      {!page && !error && <div className="bd-empty" role="status">Loading invoices…</div>}
      {page && visible.length === 0 && <div className="bd-empty">
        <FileText size={26} aria-hidden="true"/>
        <strong>{rows.length ? "No matching invoices" : "No submitted invoices yet"}</strong>
        <p>{rows.length ? "Try clearing your search or choosing another filter." : "Invoices your supplier submits for review will appear here."}</p>
      </div>}

      {page && visible.map(item => {
        const isOpen = !!expanded[item.id];
        const dueLabel = unpaidDueLabel(item.due_date, item.balance_minor, page.as_of);
        const paidPct = item.total_minor > 0 ? Math.min(100, Math.round((item.paid_minor / item.total_minor) * 100)) : 0;
        const orbClass = item.status === "pending" ? " is-violet" : item.status === "rejected" ? " is-amber" : "";

        return <article className={"bd-row" + (isOpen ? " is-open" : "")} data-unpaid-due={dueLabel ? "true" : undefined} key={item.id}>
          <div className="bp-row-summary" onClick={() => toggleOpen(item.id)}>
            <span className={"bd-orb bp-orb" + orbClass} aria-hidden="true"><FileText size={18}/></span>

            <div>
              <div className="bd-title-line">
                <button type="button" className="bd-title-btn" aria-expanded={isOpen}
                  onClick={e => {e.stopPropagation(); toggleOpen(item.id);}}>
                  Invoice {item.number}
                </button>
                {dueLabel && <span className="buyer-unpaid-badge">{dueLabel}</span>}
              </div>
              <div className="bd-subline">
                <span>{item.due_date ? `Due ${item.due_date}` : `Received ${dateLabel(item.submitted_at)}`}</span>
                <span>· Total {invoiceMoney((item.total_minor / 100).toFixed(2), item.currency)}</span>
              </div>
            </div>

            <div className="bp-progress-col">
              <div className="bp-progress-meta">
                <span>{paidPct}% settled</span>
                <span>{invoiceMoney((item.paid_minor / 100).toFixed(2), item.currency)} paid</span>
              </div>
              <div className="bp-progress-track" aria-hidden="true"><i style={{width: `${paidPct}%`}}/></div>
            </div>

            <div className="bd-amount">
              <small>{item.balance_minor > 0 ? "Due now" : "Settled"}</small>
              <strong>{item.balance_minor > 0 ? invoiceMoney((item.balance_minor / 100).toFixed(2), item.currency) : "Paid"}</strong>
            </div>

            <div className="actions" style={{flexWrap: "nowrap"}} onClick={e => e.stopPropagation()}>
              <span className={statusTagClass(item.status)}>{statusText(item.status)}</span>
              <button type="button" className="secondary" style={{minHeight: "2.1rem", padding: ".32rem .68rem", fontSize: ".8rem"}}
                aria-expanded={isOpen} onClick={() => toggleOpen(item.id)}>
                {isOpen ? "Hide" : "Open"} <ChevronDown size={14} className="bd-chevron"/>
              </button>
            </div>
          </div>

          {isOpen && <div className="bd-drawer">
            <section className="bd-drawer-card" aria-label={`Invoice ${item.number} details`}>
              <div className="bd-drawer-head">
                <div className="actions">
                  <h3>Invoice {item.number}</h3>
                  <span className={statusTagClass(item.status)}>{statusText(item.status)}</span>
                  {dueLabel && <span className="buyer-unpaid-badge">{dueLabel}</span>}
                </div>
                <button type="button" className="secondary" style={{minHeight: "2rem", padding: ".28rem .65rem", fontSize: ".8rem"}}
                  onClick={() => toggleOpen(item.id)}><X size={14}/> Close</button>
              </div>

              <dl className="bd-stats">
                <div className="bd-stat"><dt>Invoice total</dt><dd>{invoiceMoney((item.total_minor / 100).toFixed(2), item.currency)}</dd></div>
                <div className="bd-stat"><dt>Paid so far</dt><dd>{invoiceMoney((item.paid_minor / 100).toFixed(2), item.currency)}</dd></div>
                <div className="bd-stat"><dt>Remaining due</dt><dd style={{color: dueLabel ? "#8f2534" : item.balance_minor > 0 ? "#8a4f0f" : "#17634c"}}>
                  {item.balance_minor > 0 ? invoiceMoney((item.balance_minor / 100).toFixed(2), item.currency) : "Paid"}
                </dd></div>
                <div className="bd-stat"><dt>Due date</dt><dd>{item.due_date ?? "Not specified"}</dd></div>
              </dl>

              <div className="bp-workspace">
                <div className="bp-col">
                  <div>
                    <p className="bd-section-label">Submission receipt</p>
                    <div className="bp-upi-id-row">
                      <code>{item.id}</code>
                      <button type="button" className="bp-copy-btn" onClick={() => copyReceipt(item.id)}>
                        {copiedId === item.id ? <><Check size={12}/> Copied</> : <><Copy size={12}/> Copy ID</>}
                      </button>
                    </div>
                  </div>
                  <div className="bd-subline" style={{marginTop: 0}}>
                    <span>Submitted {dateLabel(item.submitted_at)}</span>
                    <span>· {paidPct}% paid</span>
                  </div>
                </div>

                <div className="bp-col">
                  <div className="bp-action-stack">
                    <div className="bp-action-bar">
                      <button type="button" className="secondary" onClick={() => download(path + "/" + item.id + "/document").catch(fail)}>
                        <Download size={15}/> Download invoice
                      </button>
                      {item.status === "pending" && <>
                        <button type="button" disabled={busy} onClick={() => review(item.id, "accepted")}>
                          <CheckCircle2 size={15}/> Accept invoice
                        </button>
                        <button type="button" className="danger" disabled={busy} onClick={() => setRejecting(item.id)}>
                          Reject invoice
                        </button>
                      </>}
                    </div>

                    {item.status === "pending" && rejecting === item.id && <form className="bp-promise-card" onSubmit={event => {
                      event.preventDefault();
                      void review(item.id, "rejected", String(new FormData(event.currentTarget).get("reason") || "").trim());
                    }}>
                      <p className="bd-section-label" style={{margin: 0}}>Reject invoice</p>
                      <label style={{margin: 0}}>Why are you rejecting this invoice?
                        <textarea name="reason" rows={3} maxLength={500} required
                          style={{width: "100%", marginTop: ".35rem", padding: ".6rem .75rem", border: "1px solid #cbdad2", borderRadius: ".6rem", font: "inherit", fontSize: ".86rem"}}/>
                      </label>
                      <div className="actions">
                        <button className="danger" disabled={busy} style={{minHeight: "2.25rem"}}>Confirm rejection</button>
                        <button type="button" className="secondary" disabled={busy} style={{minHeight: "2.25rem"}} onClick={() => setRejecting(undefined)}>Cancel</button>
                      </div>
                    </form>}
                  </div>
                </div>
              </div>
            </section>
          </div>}
        </article>;
      })}

      {(offset > 0 || page?.has_more) && <div className="actions" style={{padding: ".85rem 1.3rem", borderTop: "1px solid #e6eee8"}}>
        <button type="button" className="secondary" disabled={!offset} onClick={() => setOffset(value => value - 25)}>Previous</button>
        <button type="button" className="secondary" disabled={!page?.has_more} onClick={() => setOffset(value => value + 25)}>Next</button>
      </div>}
    </section>
  </div>;
}

const quickReplies = [
  {label: "Payment sent", text: "Hi, we have arranged this payment. I can share the payment reference if needed."},
  {label: "Need a few days", text: "Hi, could we have a few extra days to complete this payment? Thank you for understanding."},
  {label: "Received, thank you", text: "Thank you for the update — we have noted this on our side."},
  {label: "Question about balance", text: "Hi, could you please confirm the breakdown of the remaining balance on this invoice?"},
];

function partyInitials(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (parts[0]?.slice(0, 2) || "SP").toUpperCase();
}

function classifyMessage(subject: string): "payment" | "reminder" | "urgent" | "general" {
  const text = subject.toLowerCase();
  if (/received|paid|receipt|settled|thank/.test(text)) return "payment";
  if (/overdue|past due|urgent|final|escalat/.test(text)) return "urgent";
  if (/due|reminder|upcoming|soon/.test(text)) return "reminder";
  return "general";
}

const shortRelative = new Intl.RelativeTimeFormat("en", {numeric: "always", style: "short"});
const shortDate = new Intl.DateTimeFormat(undefined, {month: "short", day: "numeric"});

function compactTime(timestamp: number, now: number) {
  const age = Math.max(0, now - timestamp);
  if (age < 60) return "Now";
  if (age < 3600) return shortRelative.format(-Math.floor(age / 60), "minute");
  if (age < 86400) return shortRelative.format(-Math.floor(age / 3600), "hour");
  if (age < 7 * 86400) return shortRelative.format(-Math.floor(age / 86400), "day");
  return shortDate.format(timestamp * 1000);
}

function messageSnippet(body?: string) {
  const line = body?.replace(/^\s*(?:hello|hi)[,!]?\s*\n/i, "").replace(/\s+/g, " ").trim() || "";
  return line.length > 140 ? line.slice(0, 137).trimEnd() + "…" : line;
}

function ReplyForm({path, onSent}: {path: string; onSent: (reply: Reply) => void}) {
  const [body, setBody] = useState("");
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sentFlash, setSentFlash] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 88) + "px";
  }, [body]);

  async function sendReply() {
    if (!body.trim() || busy) return;
    setBusy(true); setError(""); setSentFlash(false);
    try {
      const reply = await api<Reply>(path, "POST", {body, request_id: requestId});
      onSent(reply);
      setBody("");
      setRequestId(crypto.randomUUID());
      setSentFlash(true);
      window.setTimeout(() => setSentFlash(false), 2800);
    } catch (error) {setError(errorText(error));}
    finally {setBusy(false);}
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendReply();
  }
  return <form className="bmsg-composer is-compact" onSubmit={submit} aria-label="Reply to supplier">
    <div className="bmsg-quick-replies" role="group" aria-label="Quick replies">
      <span className="bmsg-quick-label">Quick reply:</span>
      {quickReplies.map(preset => <button key={preset.label} type="button" className="bmsg-quick-chip"
        disabled={busy} onClick={() => {
          setBody(current => current.trim() ? current.trimEnd() + "\n" + preset.text : preset.text);
          inputRef.current?.focus();
        }}>
        {preset.label}
      </button>)}
    </div>
    <div className="bmsg-composer-box is-inline">
      <textarea ref={inputRef} aria-label="Reply to supplier" rows={1} maxLength={6000} required value={body}
        placeholder="Write a reply to your supplier…" disabled={busy}
        onChange={event => {setBody(event.target.value); if (sentFlash) setSentFlash(false);}}
        onKeyDown={event => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            void sendReply();
          }
        }}/>
      <div className="bmsg-composer-inline-end">
        {sentFlash && <span className="bmsg-inline-notice" role="status"><Check size={13}/> Sent</span>}
        <button type="submit" className="bmsg-send-btn" disabled={busy || !body.trim()}>
          <Send size={14}/> {busy ? "Sending…" : "Send reply"}
        </button>
      </div>
    </div>
    {error && <p className="error" role="alert" style={{margin: ".5rem 0 0"}}>{error}</p>}
  </form>;
}

type InboxFilter = "all" | "unread" | "replied" | "attachments";

type BuyerThreadMessage = {
  key: string; fromYou: boolean; author: string; timestamp: number; body: string;
  promiseConfirmation?: boolean;
};

type BuyerThread = {
  uid: string;
  invoiceId: string | null;
  invoiceNumber: string | null;
  subject: string;
  mails: InboxItem[];
  messages: BuyerThreadMessage[];
  latest: BuyerThreadMessage;
  hasDocument: boolean;
  downloadMailId: string | null;
  replyMailId: string | null;
  replyCount: number;
  isUnread: boolean;
  requestedDate: string | null;
};

function buildBuyerThreads(
  mails: InboxItem[],
  updates: PortalUpdate[],
  supplier: string,
  isNewFn: (id: string, ts?: number) => boolean,
): BuyerThread[] {
  const byInvoice = new Map<string, InboxItem[]>();
  for (const mail of mails) {
    const key = mail.invoice_id || mail.number || mail.id;
    const list = byInvoice.get(key) ?? [];
    list.push(mail);
    byInvoice.set(key, list);
  }

  const matchedUpdates = new Set<string>();
  const threads: BuyerThread[] = [];

  for (const [key, group] of byInvoice) {
    const sortedMails = [...group].sort((a, b) => (a.sent_at ?? a.created_at) - (b.sent_at ?? b.created_at));
    const latestMail = sortedMails[sortedMails.length - 1];
    const rootMail = sortedMails.find(m => !/^re:\s*/i.test(m.subject)) ?? sortedMails[0];
    const invNum = latestMail.number;

    const messages: BuyerThreadMessage[] = [];
    for (const mail of sortedMails) {
      messages.push({
        key: "m:" + mail.id,
        fromYou: false,
        author: supplier,
        timestamp: mail.sent_at ?? mail.created_at,
        body: mail.body,
        promiseConfirmation: mail.kind === "payment_promise",
      });
      for (const reply of mail.replies ?? []) {
        messages.push({
          key: "r:" + reply.id,
          fromYou: true,
          author: "You",
          timestamp: reply.created_at,
          body: reply.body,
        });
      }
    }

    if (invNum) {
      const needle = `invoice ${invNum}`.toLowerCase();
      for (const upd of updates) {
        if (upd.body.toLowerCase().includes(needle)) {
          matchedUpdates.add(upd.id);
          messages.push({
            key: "u:" + upd.id,
            fromYou: true,
            author: "You",
            timestamp: upd.created_at,
            body: upd.body,
          });
        }
      }
    }

    messages.sort((a, b) => a.timestamp - b.timestamp || Number(!!a.promiseConfirmation) - Number(!!b.promiseConfirmation));
    const latest = messages[messages.length - 1];
    const docMail = [...sortedMails].reverse().find(m => m.has_document);
    const replyCount = messages.filter(m => m.fromYou).length;
    const isUnread = sortedMails.some(m => isNewFn(m.id, m.sent_at ?? m.created_at));

    threads.push({
      uid: "inv:" + key,
      invoiceId: latestMail.invoice_id,
      invoiceNumber: invNum,
      subject: displaySubject(rootMail.subject),
      mails: sortedMails,
      messages,
      latest,
      hasDocument: !!docMail,
      downloadMailId: docMail?.id ?? null,
      replyMailId: latestMail.id,
      replyCount,
      isUnread,
      requestedDate: null,
    });
  }

  for (const upd of updates) {
    if (matchedUpdates.has(upd.id)) continue;
    const invMatch = upd.body.match(/\bfor\s+invoice\s+([A-Za-z0-9_-]+)/i);
    const label = upd.kind === "extension_request" ? "Request more time"
      : upd.kind === "payment_update" ? "Payment update" : "Message sent to " + supplier;
    const msg: BuyerThreadMessage = {
      key: "u:" + upd.id,
      fromYou: true,
      author: "You",
      timestamp: upd.created_at,
      body: upd.body,
    };
    threads.push({
      uid: "upd:" + upd.id,
      invoiceId: null,
      invoiceNumber: invMatch?.[1] ?? null,
      subject: label,
      mails: [],
      messages: [msg],
      latest: msg,
      hasDocument: false,
      downloadMailId: null,
      replyMailId: null,
      replyCount: 1,
      isUnread: false,
      requestedDate: upd.requested_date,
    });
  }

  return threads.sort((a, b) => b.latest.timestamp - a.latest.timestamp);
}

function MessageInbox({path, supplier, activityVersion, onUnreadChange}: {
  path: string; supplier: string; activityVersion: string;
  onUnreadChange?: (counts: {total: number; unread: number}) => void;
}) {
  const [inbox, setInbox] = useState<Inbox>();
  const [updates, setUpdates] = useState<PortalUpdate[]>([]);
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [selectedUid, setSelectedUid] = useState("");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<InboxFilter>("all");
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const clock = useMessageClock();
  const reads = useMessageReads(`${path}:supplier-messages`);
  const recentActivity = offset === 0 ? activityVersion : "";
  const threadEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let active = true;
    setRefreshing(true);
    const mailReq = api<Inbox>(path + "?offset=" + offset);
    const updReq = offset === 0 ? api<{items: PortalUpdate[]}>(path + "/updates?offset=0").catch(() => ({items: []}))
      : Promise.resolve({items: []});
    Promise.all([mailReq, updReq])
      .then(([mailRes, updRes]) => {
        if (!active) return;
        setInbox(mailRes);
        setUpdates(updRes.items);
      })
      .catch(error => {if (active) setError(errorText(error));})
      .finally(() => {if (active) setRefreshing(false);});
    return () => {active = false;};
  }, [path, offset, revision, recentActivity]);

  const threads = inbox ? buildBuyerThreads(inbox.items, offset === 0 ? updates : [], supplier, reads.isNew) : [];
  const unreadCount = threads.filter(thread => thread.isUnread).length;
  const repliedCount = threads.filter(thread => thread.replyCount > 0).length;
  const attachmentCount = threads.filter(thread => thread.hasDocument).length;

  useEffect(() => {
    if (inbox && onUnreadChange) onUnreadChange({total: threads.length, unread: unreadCount});
  }, [inbox, threads.length, unreadCount, onUnreadChange]);

  const normalizedQuery = query.trim().toLowerCase();
  const filteredThreads = threads.filter(thread => {
    if (filter === "unread" && !thread.isUnread) return false;
    if (filter === "replied" && !thread.replyCount) return false;
    if (filter === "attachments" && !thread.hasDocument) return false;
    if (!normalizedQuery) return true;
    return [
      thread.subject,
      thread.invoiceNumber ?? "",
      thread.invoiceNumber ? `invoice ${thread.invoiceNumber}` : "",
      supplier,
      ...thread.messages.map(m => m.body),
    ].some(value => value.toLowerCase().includes(normalizedQuery));
  });

  const activeThread = threads.find(thread => thread.uid === selectedUid);
  function changePage(next: number) {
    setOffset(next); setInbox(undefined); setSelectedUid(""); setError("");
  }
  function openThread(thread: BuyerThread) {
    for (const mail of thread.mails) reads.markOpened(mail.id);
    setSelectedUid(thread.uid);
  }
  const hasActiveFilter = filter !== "all" || normalizedQuery.length > 0;
  const initials = partyInitials(supplier);

  return <section className={"bmsg-shell " + (activeThread ? "reading" : "") + (inbox && threads.length === 0 && offset === 0 ? " is-full" : "")}
    aria-label="Supplier inbox">
    {!inbox && !error && <div className="bmsg-list-pane" role="status" aria-label="Loading messages">
      <div className="bmsg-list-header"><div className="bmsg-list-title"><h2>Inbox</h2></div></div>
      <div className="bmsg-skeleton-list">
        <div className="bmsg-skeleton"/><div className="bmsg-skeleton"/><div className="bmsg-skeleton"/><div className="bmsg-skeleton"/>
      </div>
    </div>}
    {error && !inbox && <div className="bmsg-list-pane" style={{padding: "1.25rem"}}>
      <p className="error" role="alert">{error}</p>
      <button type="button" className="secondary" onClick={() => {setError(""); setRevision(value => value + 1);}}>
        <RefreshCw size={15}/> Retry
      </button>
    </div>}
    {inbox && threads.length === 0 && (offset > 0
      ? <div className="bmsg-welcome">
        <span className="bmsg-welcome-icon"><Mail size={26}/></span>
        <h3>No more messages</h3>
        <p>You have reached the end of your inbox.</p>
        <button type="button" className="secondary" onClick={() => changePage(offset - 25)}>
          <ArrowLeft size={15}/> Previous messages
        </button>
      </div>
      : <div className="bmsg-welcome">
        <span className="bmsg-welcome-icon"><Mail size={28}/></span>
        <h3>Your inbox is all caught up</h3>
        <p>Messages, receipts, and invoice reminders from {supplier} will appear here.</p>
      </div>)}
    {threads.length > 0 && <>
      <div className="bmsg-list-pane">
        <div className="bmsg-list-header">
          <div className="bmsg-list-title">
            <h2>Inbox</h2>
            {unreadCount > 0
              ? <span className="bmsg-count-badge is-unread">{unreadCount} new</span>
              : <span className="bmsg-count-badge">{threads.length}</span>}
          </div>
          <button type="button" className="bmsg-icon-btn" title="Refresh inbox" aria-label="Refresh inbox"
            disabled={refreshing} onClick={() => {setError(""); setRevision(value => value + 1);}}>
            <RefreshCw size={15} className={refreshing ? "bmsg-spin" : undefined}/>
          </button>
        </div>
        <div className="bmsg-search-wrap">
          <div className="bmsg-search">
            <Search size={15} aria-hidden="true"/>
            <input type="search" value={query} placeholder="Search invoice or message…"
              aria-label="Search inbox messages" onChange={event => setQuery(event.target.value)}/>
            {query && <button type="button" className="bmsg-search-clear" aria-label="Clear search"
              onClick={() => setQuery("")}><X size={14}/></button>}
          </div>
        </div>
        <div className="bmsg-filters" role="group" aria-label="Filter messages">
          {([
            ["all", `All (${threads.length})`],
            ["unread", `Unread${unreadCount ? ` (${unreadCount})` : ""}`],
            ["replied", `Replied${repliedCount ? ` (${repliedCount})` : ""}`],
            ["attachments", `Invoice${attachmentCount ? ` (${attachmentCount})` : ""}`],
          ] as [InboxFilter, string][]).map(([key, label]) => <button key={key} type="button"
            className="bmsg-filter-chip" aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}
        </div>
        {error && <p className="error" role="alert" style={{margin: ".5rem .8rem 0"}}>{error}</p>}
        {filteredThreads.length === 0 ? <div className="bmsg-list-empty">
          <Search size={22}/>
          <p>No messages match your current filter.</p>
          {hasActiveFilter && <button type="button" className="bmsg-filter-chip"
            onClick={() => {setQuery(""); setFilter("all");}}>Reset filters</button>}
        </div> : <ul className="bmsg-list" aria-label="Inbox messages">
          {filteredThreads.map(thread => {
            const isSelected = thread.uid === selectedUid;
            const kind = classifyMessage(thread.subject);
            const dateObj = new Date(thread.latest.timestamp * 1000);
            return <li className="bmsg-list-item" key={thread.uid}>
              <button type="button" className={"bmsg-row-btn" + (thread.isUnread ? " is-unread" : "")}
                aria-pressed={isSelected} onClick={() => openThread(thread)}>
                <span className={"bmsg-avatar is-" + kind} aria-hidden="true">
                  {kind === "payment" ? <CircleCheck size={17}/> : kind === "reminder" || kind === "urgent" ? <Clock size={17}/> : initials}
                  {thread.isUnread && <span className="bmsg-unread-dot"/>}
                </span>
                <span className="bmsg-row-body">
                  <span className="bmsg-row-top">
                    <span className="bmsg-row-sender">{thread.latest.fromYou ? `You → ${supplier}` : supplier}</span>
                    <time className="bmsg-row-time" dateTime={dateObj.toISOString()} title={dateObj.toLocaleString()}>
                      {compactTime(thread.latest.timestamp, clock)}
                    </time>
                  </span>
                  <span className="bmsg-row-subject" title={thread.subject}>{thread.subject}</span>
                  <span className="bmsg-row-snippet">{messageSnippet(thread.latest.body)}</span>
                  <span className="bmsg-row-tags">
                    {thread.isUnread && <span className="bmsg-chip is-new">New</span>}
                    {thread.invoiceNumber && <span className={"bmsg-chip " + (kind === "payment" ? "is-mint" : kind === "reminder" ? "is-amber" : kind === "urgent" ? "is-rose" : "")}>
                      Inv {thread.invoiceNumber}
                    </span>}
                    {thread.hasDocument && <span className="bmsg-chip"><Paperclip size={11}/> File</span>}
                    {thread.messages.length > 1 && <span className="bmsg-chip is-mint"><CheckCheck size={11}/> {thread.messages.length}</span>}
                  </span>
                </span>
              </button>
            </li>;
          })}
        </ul>}
        {(offset > 0 || inbox?.has_more) && <div className="bmsg-pagination">
          <button type="button" className="secondary" disabled={!offset} onClick={() => changePage(offset - 25)}>
            <ArrowLeft size={14}/> Previous
          </button>
          <button type="button" className="secondary" disabled={!inbox?.has_more} onClick={() => changePage(offset + 25)}>
            Next <ArrowRight size={14}/>
          </button>
        </div>}
      </div>
      <div className="bmsg-reader-pane">
        {activeThread ? (() => {
          const kind = classifyMessage(activeThread.subject);
          return <>
            <header className="bmsg-reader-header">
              <div className="bmsg-reader-title-group">
                <button type="button" className="secondary bmsg-back-btn" onClick={() => setSelectedUid("")}>
                  <ArrowLeft size={15}/> Back to inbox
                </button>
                <h3>{activeThread.subject}</h3>
                <div className="bmsg-reader-meta-row">
                  {activeThread.invoiceNumber && <span className="bmsg-chip is-mint"><FileText size={11}/> Invoice {activeThread.invoiceNumber}</span>}
                  {kind === "payment" && <span className="bmsg-chip is-mint">Payment update</span>}
                  {kind === "reminder" && <span className="bmsg-chip is-amber">Upcoming due</span>}
                  {kind === "urgent" && <span className="bmsg-chip is-rose">Action needed</span>}
                  {activeThread.messages.length > 1 && <span className="bmsg-chip is-mint"><CheckCheck size={11}/> {activeThread.messages.length} messages</span>}
                  <span>·</span>
                  <span><strong>{supplier}</strong> · {timeLabel(activeThread.latest.timestamp)}</span>
                </div>
              </div>
              {activeThread.hasDocument && activeThread.downloadMailId && <div className="bmsg-reader-actions">
                <button type="button" className="secondary bmsg-download-btn" onClick={() =>
                  download(path + "/" + activeThread.downloadMailId + "/document").catch(error => setError(errorText(error)))}>
                  <Download size={15}/> Download invoice
                </button>
              </div>}
            </header>
            <div className="bmsg-thread">
              {activeThread.messages.map((msg, idx) => <article className={"bmsg-bubble-group" + (msg.fromYou ? " is-you" : "")} key={msg.key}>
                <span className={"bmsg-avatar is-sm " + (msg.fromYou ? "is-you" : "is-supplier")} aria-hidden="true">
                  {msg.fromYou ? "You" : initials}
                </span>
                <div className="bmsg-bubble-wrap">
                  <div className="bmsg-bubble-meta">
                    <strong>{msg.author}</strong>
                    <span>{timeLabel(msg.timestamp)}</span>
                  </div>
                  <div className="bmsg-bubble">{msg.body}</div>
                  {idx === 0 && activeThread.hasDocument && activeThread.downloadMailId && <div className="bmsg-attachment-card">
                    <span className="bmsg-attachment-icon"><FileText size={18}/></span>
                    <div className="bmsg-attachment-info">
                      <strong>Invoice {activeThread.invoiceNumber}</strong>
                      <small>Attached supplier document</small>
                    </div>
                    <button type="button" className="secondary bmsg-attachment-dl" onClick={() =>
                      download(path + "/" + activeThread.downloadMailId + "/document").catch(error => setError(errorText(error)))}>
                      <Download size={13}/> Download
                    </button>
                  </div>}
                </div>
              </article>)}
              <div ref={threadEndRef}/>
            </div>
            {activeThread.replyMailId && <ReplyForm key={activeThread.uid} path={path + "/" + activeThread.replyMailId + "/replies"} onSent={reply => {
              setInbox(current => current && ({
                ...current, items: current.items.map(message => message.id === activeThread.replyMailId &&
                  !message.replies?.some(previous => previous.id === reply.id)
                  ? {...message, replies: [...(message.replies ?? []), reply]} : message),
              }));
              window.setTimeout(() => threadEndRef.current?.scrollIntoView({behavior: "smooth", block: "end"}), 120);
            }}/>}
          </>;
        })() : <div className="bmsg-welcome">
          <span className="bmsg-welcome-icon"><Mail size={30}/></span>
          <h3>Select a message</h3>
          <p>Choose any conversation from {supplier} on the left to read details, download attached invoices, or send a quick reply.</p>
          <div className="bmsg-welcome-stats">
            <span className="bmsg-stat-pill"><strong>{unreadCount}</strong> unread</span>
            <span className="bmsg-stat-pill"><strong>{repliedCount}</strong> replied</span>
            <span className="bmsg-stat-pill"><strong>{attachmentCount}</strong> with invoice</span>
          </div>
          {threads[0] && <button type="button" className="bmsg-send-btn" style={{marginTop: ".45rem"}}
            onClick={() => openThread(threads[0])}>
            Open latest message <ArrowRight size={15}/>
          </button>}
        </div>}
      </div>
    </>}
  </section>;
}

function BuyerMessages({path, buyerId, supplier, activityVersion}: {path: string; buyerId: string; supplier: string; activityVersion: string}) {
  const [view, setView] = useState<"inbox" | "updates" | "assistant">("inbox");
  const [visitedUpdates, setVisitedUpdates] = useState(false);
  const [counts, setCounts] = useState<{total: number; unread: number}>();
  const [updatesSeq, setUpdatesSeq] = useState(0);
  return <>
    <div className="bmsg-topbar">
      <div className="bmsg-title-group">
        <h1 tabIndex={-1}>Messages</h1>
        <span className="bmsg-title-sub" aria-hidden="true">
          <span className="bmsg-status-dot"/>
          <span>{supplier}</span>
        </span>
      </div>
      <div className="bmsg-tabs" role="group" aria-label="Messages view">
        <button type="button" aria-pressed={view === "inbox"} onClick={() => setView("inbox")}>
          <Mail size={16}/> <span>Inbox</span>
          {counts && (counts.unread > 0 || counts.total > 0) &&
            <span className="bmsg-tab-count">{counts.unread > 0 ? counts.unread : counts.total}</span>}
        </button>
        <button type="button" aria-pressed={view === "updates"} onClick={() => {
          setVisitedUpdates(true); setView("updates");
        }}><Send size={16}/> <span>Contact supplier</span></button>
        <button type="button" aria-pressed={view === "assistant"} onClick={() => setView("assistant")}>
          <Sparkles size={16}/> <span>Invoice assistant</span>
        </button>
      </div>
    </div>
    <div hidden={view !== "inbox"}>
      <MessageInbox path={path} supplier={supplier} activityVersion={activityVersion + "|" + updatesSeq} onUnreadChange={setCounts}/>
    </div>
    {visitedUpdates && <div hidden={view !== "updates"}><BuyerUpdates path={path + "/updates"} supplier={supplier}
      onSent={() => setUpdatesSeq(v => v + 1)}/></div>}
    {view === "assistant" && <BuyerAttendant key={buyerId} buyerId={buyerId}/>}
  </>;
}

type OverviewActivity = {title: string; text: string; time: number};
type OverviewPayment = {number: string; balance_minor: number; currency: string; created_at: number};
const overviewCards = {
  payments: {action: "View payment requests", empty: "No payment requests yet"},
  invoices: {action: "Review invoices", empty: "No submitted invoices yet"},
  disputes: {action: "Open disputes", empty: "No disputes or complaints"},
  messages: {action: "Open inbox", empty: "No supplier messages yet"},
};

function BuyerOverview({account, portalLink, activityVersion}: {
  account: Account; activityVersion: string;
  portalLink: (section: PortalSection, className: string, children: ReactNode) => ReactNode;
}) {
  const [recent, setRecent] = useState<Partial<Record<Destination, OverviewActivity | null>>>();
  const [unavailable, setUnavailable] = useState<Destination[]>([]);
  useEffect(() => {
    let active = true;
    const inboxPath = "/buyer-portal/inboxes/" + account.id;
    const requests = api<{items: OverviewPayment[]}>("/buyer-payments/inboxes/" + account.id).then(({items: [item]}) =>
      item ? {title: "Invoice " + item.number, text: item.balance_minor > 0
        ? invoiceMoney((item.balance_minor / 100).toFixed(2), item.currency) + " due" : "Paid", time: item.created_at} : null);
    const invoices = api<SubmissionPage>(inboxPath + "/submissions").then(({items: [item]}) =>
      item ? {title: "Invoice " + item.number, text: item.status === "pending" ? "Needs review"
        : item.status === "accepted" ? "Accepted" : item.status === "rejected" ? "Rejected" : item.status, time: item.submitted_at} : null);
    const disputes = api<{items: {invoice_number: string; status: string; opened_at: number}[]}>("/recovery/buyer/" + account.id + "/disputes")
      .then(({items: [item]}) => item ? {title: "Invoice " + item.invoice_number,
        text: item.status === "open" ? "Open complaint" : item.status === "closed_paid" ? "Closed · paid" : "Resolved",
        time: item.opened_at} : null);
    const messages = api<Inbox>(inboxPath).then(({items: [item]}) =>
      item ? {title: item.subject, text: "Invoice " + item.number, time: item.created_at} : null);
    void Promise.allSettled([requests, invoices, disputes, messages]).then(results => {
      if (!active) return;
      const next: Partial<Record<Destination, OverviewActivity | null>> = {};
      const failed: Destination[] = [];
      results.forEach((result, index) => {
        if (result.status === "fulfilled") next[destinations[index]] = result.value;
        else failed.push(destinations[index]);
      });
      setRecent(next);
      setUnavailable(failed);
    });
    return () => {active = false;};
  }, [account.id, activityVersion]);

  return <>
    <section className="buyer-hero">
      <div className="buyer-hero-content">
        <h1 tabIndex={-1}>{account.buyer}</h1>
        <p>Review invoices and manage payments with {account.supplier}.</p>
        <span className="buyer-hero-caption">YOUR SUPPLIER WORKSPACE · PAYMENT OVERVIEW</span>
      </div>
    </section>
    <BuyerInvoiceCards buyerId={account.id} version={activityVersion}/>
    <BuyerBalances buyerId={account.id} activityVersion={activityVersion}/>
    <section className="buyer-activity" aria-labelledby="buyer-activity-title">
      <h2 id="buyer-activity-title">Latest activity</h2>
      <div className="buyer-activity-grid">
        {destinations.map(section => {
          const Icon = sections[section].icon;
          const item = recent?.[section];
          return <article className="card buyer-activity-card" key={section}>
            <span className="buyer-icon"><Icon size={23}/></span>
            <h3>{sections[section].label}</h3>
            {item ? <div className="buyer-latest"><strong>{item.title}</strong><small>{item.text} · {dateLabel(item.time)}</small></div>
              : <p className="buyer-latest">{!recent ? "Loading…" : unavailable.includes(section)
                ? "Latest activity unavailable" : overviewCards[section].empty}</p>}
            {portalLink(section, "buyer-activity-link", <>{overviewCards[section].action}<ArrowRight size={16}/></>)}
          </article>;
        })}
      </div>
    </section>
  </>;
}

export function BuyerInvitation({buyer, embedded = false}: {buyer: Buyer; embedded?: boolean}) {
  const [access, setAccess] = useState<Access>();
  const [link, setLink] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const path = "/buyer-portal/access/" + buyer.id;
  useEffect(() => {
    let active = true;
    api<Access>(path).then(result => {if (active) setAccess(result);})
      .catch(error => {if (active) setError(errorText(error));});
    return () => {active = false;};
  }, [path, buyer.email]);
  async function change(revoke: boolean) {
    setBusy(true); setLink(""); setError("");
    try {
      if (revoke) {
        await api(path, "DELETE");
        setAccess({status: "none", email: buyer.email ?? null});
      } else {
        const result = await api<Access & {token: string}>(path, "POST");
        setAccess(result);
        setLink(window.location.origin + "/?buyer#invite=" + encodeURIComponent(result.token));
      }
    } catch (error) {setError(errorText(error));}
    finally {setBusy(false);}
  }
  const inner = <>
    <div style={{display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: ".5rem"}}>
      <div>
        <strong style={{display: "block", fontSize: ".9rem", color: "#143a2c"}}>Portal sign-in access</strong>
        <small>{access?.email ?? "Add a sign-in email using the Edit button."}{access ? ` · Status: ${access.status}` : ""}</small>
      </div>
      {access && <span className="count-pill" style={{textTransform: "capitalize"}}>{access.status}</span>}
    </div>
    {error && <p role="alert" className="error" style={{margin: 0}}>{error}</p>}
    <div className="actions">
      {access?.status !== "active" && <button type="button" disabled={busy || !buyer.email}
        onClick={() => change(false)}>{access?.status === "invited" ? "Replace invitation" : "Create invitation"}</button>}
      {access && access.status !== "none" && <button type="button" className="secondary" disabled={busy}
        onClick={() => change(true)}>{access.status === "active" ? "Revoke access" : "Cancel invitation"}</button>}
    </div>
    {link && <label style={{margin: 0}}>Share this one-time link privately. It expires in 24 hours.
      <input readOnly value={link} style={{marginTop: ".35rem"}} onFocus={event => event.currentTarget.select()}/>
    </label>}
  </>;
  if (embedded) return <div style={{display: "grid", gap: ".85rem"}}>{inner}</div>;
  return <section className="wb-panel">
    <div className="wb-panel-head">
      <div>
        <span className="eyebrow">PORTAL INVITATION</span>
        <h2>Buyer portal access · {buyer.name}</h2>
        <p>{access?.email ?? "Add a sign-in email in Edit buyer."}{access ? ` · Status: ${access.status}` : ""}</p>
      </div>
      {access && <span className="count-pill">{access.status}</span>}
    </div>
    <div className="wb-panel-body">{inner}</div>
  </section>;
}

const pageDescriptions: Record<Exclude<PortalSection, "overview">, string> = {
  payments: "Respond to payment requests, record commitments, or share receipts with your supplier.",
  invoices: "Download and review the invoices your supplier has submitted.",
  disputes: "Raise an invoice complaint, attach proof, and follow resolution updates with your supplier.",
  messages: "Read supplier messages, send replies, or request more time to pay.",
  documents: "Share requested documents and follow their review status.",
  settings: "Manage your phone number and the contact number your supplier can use.",
};

function BuyerWorkspace({accounts, error, onSignOut}: {accounts: Account[]; error: string; onSignOut: () => void}) {
  const [section, setSection] = useState(currentSection);
  const [accountId, setAccountId] = useState(() => new URLSearchParams(window.location.search).get("account") ?? "");
  const account = accounts.find(item => item.id === accountId) ?? accounts[0];
  const {markSeen, ...alerts} = usePortalNotifications(account && "/portal-notifications/buyer/" + account.id);
  const paymentVersion = usePaymentUpdates(account && "/buyer-payments/events/" + account.id);
  const invoiceAlert = useNewBuyerInvoices(account?.id, paymentVersion + "|" + alerts.version("invoices"));
  const [viewRevision, setViewRevision] = useState(0);
  useEffect(() => {
    if (section !== "overview") markSeen(section);
  }, [markSeen, section]);
  useEffect(() => {
    function syncLocation() {
      setSection(currentSection());
      setAccountId(new URLSearchParams(window.location.search).get("account") ?? "");
    }
    window.addEventListener("popstate", syncLocation);
    return () => window.removeEventListener("popstate", syncLocation);
  }, []);

  const href = (target: PortalSection) => portalHref(target, accounts.length > 1 ? account?.id : "");
  function goToSection(target: PortalSection) {
    if (target === section) {
      if (target !== "overview" && alerts.unread.has(target)) {
        markSeen(target);
        setViewRevision(value => value + 1);
      }
      return;
    }
    window.history.pushState(null, "", href(target));
    setSection(target);
    window.scrollTo(0, 0);
    requestAnimationFrame(() => document.querySelector<HTMLElement>("#buyer-main h1")?.focus({preventScroll: true}));
  }
  function navigate(event: MouseEvent<HTMLAnchorElement>, target: PortalSection) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    goToSection(target);
  }
  function reviewInvoicesFromAlert() {
    invoiceAlert.dismiss();
    markSeen("invoices");
    goToSection("invoices");
  }
  function portalLink(target: PortalSection, className: string, children: ReactNode) {
    return <a href={href(target)} className={className} onClick={event => navigate(event, target)}>{children}</a>;
  }
  const path = "/buyer-portal/inboxes/" + account?.id;
  return <div className="buyer-shell dashboard-shell">
    <a className="buyer-skip-link" href="#buyer-main">Skip to content</a>
    <aside className="buyer-sidebar">
      <PortalBrand/>
      {account && <nav aria-label="Buyer portal">
        {sectionLinks.map(([target, {label, icon: Icon}]) => <a key={target} href={href(target)}
          aria-current={section === target ? "page" : undefined} onClick={event => navigate(event, target)}>
          <Icon size={19}/><span>{label}</span><UnreadDot show={alerts.unread.has(target)}/>
        </a>)}
      </nav>}
      <button className="buyer-signout" type="button" onClick={onSignOut}><LogOut size={18}/> <span>Sign out</span></button>
    </aside>
    <div className="buyer-body">
      {section !== "messages" && <header className="buyer-topbar">
        <div className="buyer-context"><span className="buyer-icon"><Building2 size={19}/></span>
          <div><strong>{account?.buyer ?? "Buyer portal"}</strong>
            {account && <small>Supplier · {account.supplier}</small>}</div>
        </div>
        {accounts.length > 1 && account && <label className="buyer-account-picker">
          <span>Buyer account</span>
          <select value={account.id} onChange={event => {
            const next = event.target.value;
            window.history.replaceState(null, "", portalHref(section, next));
            setAccountId(next);
          }}>{accounts.map(item => <option key={item.id} value={item.id}>{item.buyer} · {item.supplier}</option>)}</select>
        </label>}
        {account && <NotificationSound {...alerts}/>}
      </header>}
      <main id="buyer-main" className={"content buyer-content" + (section === "messages" ? " buyer-content-compact" : "")} tabIndex={-1}>
        {account && section !== "invoices" && invoiceAlert.unseen.length > 0 && (
          <NewInvoiceBanner supplier={account.supplier} count={invoiceAlert.unseen.length}
            onInvoicesPage={false} onOpen={reviewInvoicesFromAlert}/>
        )}
        {account && invoiceAlert.unseen.length > 0 && (
          <NewInvoiceAlertDialog supplier={account.supplier} invoices={invoiceAlert.unseen}
            onDismiss={invoiceAlert.dismiss} onReview={reviewInvoicesFromAlert}/>
        )}
        {account && <BuyerActivityAlert key={account.id} accountId={account.id} supplier={account.supplier}
          notices={alerts.buyerNotices} paused={invoiceAlert.unseen.length > 0}
          onOpen={target => {
            if (target === section) {
              markSeen(target);
              setViewRevision(value => value + 1);
              window.scrollTo(0, 0);
            }
            else goToSection(target);
          }}/>}
        {account && section === "invoices" && invoiceAlert.pending.length > 0 && (
          <NewInvoiceBanner supplier={account.supplier} count={invoiceAlert.pending.length}
            onInvoicesPage onOpen={() => {}}/>
        )}
        {account && section !== "invoices" && invoiceAlert.unseen.length === 0 && invoiceAlert.pending.length > 0 && (
          <NewInvoiceBanner supplier={account.supplier} count={invoiceAlert.pending.length}
            onInvoicesPage={false} onOpen={() => goToSection("invoices")}/>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        {!account ? <section className="card buyer-panel">
          <h1 tabIndex={-1}>No linked buyer account</h1>
          <p>Ask your supplier to send you a Buyer Portal invitation.</p>
        </section> : <div key={account.id + section + viewRevision}>
          {section === "overview" ? <BuyerOverview account={account} portalLink={portalLink}
            activityVersion={[paymentVersion, alerts.version("payments"), alerts.version("invoices"), alerts.version("disputes"), alerts.version("messages")].join("|")}/> : <>
            {section !== "messages" && <div className="buyer-page-heading">
              <span className="buyer-kicker">{account.supplier} / BUYER PORTAL</span>
              <h1 tabIndex={-1}>{sections[section].label}</h1>
              <p>{pageDescriptions[section]}</p>
            </div>}
            {section === "payments" && <LivePaymentRequests buyerId={account.id} paymentVersion={paymentVersion}/>}
            {section === "invoices" && <><BuyerInvoiceCards buyerId={account.id} version={paymentVersion}/><SubmittedInvoices path={path + "/submissions"} paymentVersion={paymentVersion} onReviewed={invoiceAlert.refresh}/></>}
            {section === "disputes" && <BuyerDisputes buyerId={account.id} supplier={account.supplier}
              activityVersion={paymentVersion + "|" + alerts.version("disputes")}/>}
            {section === "messages" && <BuyerMessages path={path} buyerId={account.id} supplier={account.supplier}
              activityVersion={paymentVersion + "|" + alerts.version("messages")}/>}
            {section === "documents" && <BuyerDocuments buyerId={account.id}/>}
            {section === "settings" && <>
              <PhoneSettings description="Manage the phone number associated with your own sign-in account."/>
              <PhoneSettings path={path + "/phone"} title="Buyer contact phone"
                description={account.supplier + " can see this number when following up on a callback request."}/>
            </>}
          </>}
        </div>}
      </main>
    </div>
  </div>;
}

export function BuyerPortal() {
  const [invitation, setInvitation] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("invite") ?? "");
  const [signingUp, setSigningUp] = useState(() =>
    new URLSearchParams(window.location.search).has("signup") ||
      new URLSearchParams(window.location.hash.slice(1)).has("invite"));
  const [accounts, setAccounts] = useState<Account[] | null>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function loadAccounts() {
    setAccounts(await api<Account[]>("/buyer-portal/me"));
  }
  useEffect(() => {
    if (signingUp) return;
    void loadAccounts().catch(error => {
      setAccounts(null);
      if (!(error instanceof ApiError && error.status === 401)) setError(errorText(error));
    });
  }, [signingUp]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(""); setBusy(true);
    try {
      let code = invitation.trim();
      if (signingUp && code.includes("#")) {
        code = new URLSearchParams(code.slice(code.indexOf("#") + 1)).get("invite") ?? "";
      }
      if (signingUp && !code) {
        setError("Enter the invitation link or code from your supplier.");
        return;
      }
      await authenticateBuyer(Object.fromEntries(new FormData(event.currentTarget)), signingUp ? code : undefined);
      if (signingUp) {
        window.history.replaceState(null, "", portalHref(currentSection()));
        setInvitation("");
        setSigningUp(false);
      } else await loadAccounts();
    } catch (error) {setError(errorText(error));}
    finally {setBusy(false);}
  }
  if (accounts === undefined && !signingUp) return <main className="center" role="status">Loading buyer portal…</main>;
  if (!accounts || signingUp) return <main className="auth-layout buyer-auth">
    <section className="auth-brand"><PortalBrand/>
      <h1>Manage your supplier invoices</h1>
      <p>Review bills, respond to payment requests, and keep supplier conversations together.</p>
    </section>
    <section className="auth-form"><form onSubmit={submit}>
      <h2>{signingUp ? "Sign up as a buyer" : "Sign in as a buyer"}</h2>
      {signingUp && <label>Invitation link or code<input value={invitation}
        onChange={event => setInvitation(event.target.value)} required autoComplete="off"/></label>}
      <label>Sign-in email<input name="email" type="email" autoComplete="email" required/></label>
      <label>Password<input name="password" type="password" minLength={10} maxLength={128}
        autoComplete={signingUp ? "new-password" : "current-password"} required/></label>
      <PhoneField label={signingUp ? "Phone number" : "Phone number (optional for first-time setup)"} required={signingUp}/>
      {signingUp && <p>Use the email your supplier invited. If you already have an account, use its password.</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <button disabled={busy}>{signingUp ? "Create buyer account" : "Sign in"}</button>
      <button type="button" className="text-button" disabled={busy} onClick={() => {
        setError(""); setSigningUp(!signingUp);
        window.history.replaceState(null, "", portalHref(currentSection(), "", !signingUp));
      }}>{signingUp ? "Already registered? Sign in" : "Have an invitation? Sign up as a buyer"}</button>
      <p><a href="/">Supplier workspace</a></p>
    </form></section>
  </main>;

  return <BuyerWorkspace accounts={accounts} error={error} onSignOut={() => {
    void signOut().then(() => {setAccounts(null); setError("");}).catch(failure => setError(errorText(failure)));
  }}/>;
}
