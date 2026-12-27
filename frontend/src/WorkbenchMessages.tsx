import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  ArrowDownLeft, ArrowLeft, ArrowRight, ArrowUpRight, Building2, Check, CheckCheck, CircleCheck, Clock,
  CreditCard, Download, FileText, Mail, MessageSquare, Paperclip, PenLine, RefreshCw, Search, Send, Sparkles, X,
} from "lucide-react";
import { api, download } from "./api/client";
import type { Buyer } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { displaySubject, useMessageClock, useMessageReads } from "./MessageRow";
import type { PortalAlerts } from "./PortalNotifications";
import type { MessageSection } from "./workspaceNavigation";
import "./buyer-messages.css";

type IncomingKind = "reply" | "payment_update" | "extension_request" | "general";
type IncomingItem = {
  id: string; created_at: number; body: string; buyer: string; kind: IncomingKind;
  invoice_number: string | null; subject: string | null; requested_date: string | null;
  buyer_id: string; invoice_id: string | null; message_id: string | null; has_document: boolean;
  invoice_currency: string | null; invoice_total: string | null; invoice_outstanding: string | null;
  invoice_due_date: string | null; invoice_status: string | null;
};
type IncomingFeed = {items: IncomingItem[]; has_more: boolean};

type SentReply = {id: string; body: string; created_at: number};
type SentMail = {
  id: string; invoice_id: string; number: string; buyer_name: string; recipient: string;
  subject: string; body: string; kind: string; status: string; created_at: number; sent_at: number | null;
  has_document?: boolean;
  invoice_currency?: string | null; invoice_total?: string | null; invoice_outstanding?: string | null;
  invoice_due_date?: string | null; invoice_status?: string | null;
  replies?: SentReply[];
};
type SentHistory = {
  sent: number;
  companies: {name: string; buyer_id: string; sent: number}[];
  items: SentMail[];
  has_more: boolean;
};

type ThreadBubble = {
  key: string;
  fromYou: boolean;
  author: string;
  timestamp: number;
  body: string;
  avatarClass: string;
  promiseConfirmation?: boolean;
};

type ConversationThread = {
  uid: string;
  buyer: string;
  buyerId: string;
  invoiceId: string | null;
  invoiceNumber: string | null;
  title: string;
  messages: ThreadBubble[];
  latest: ThreadBubble;
  hasIncoming: boolean;
  hasSent: boolean;
  hasDocument: boolean;
  documentMessageId: string | null;
  unreadIncomingIds: string[];
  isUnread: boolean;
  primaryKind: IncomingKind | "sent";
  latestSentMail?: SentMail;
  requestedDate: string | null;
  requestedKind: IncomingKind | null;
  invoiceCurrency: string | null;
  invoiceTotal: string | null;
  invoiceOutstanding: string | null;
  invoiceDueDate: string | null;
  invoiceStatus: string | null;
};

type Invoice = {id: string; buyer_id: string; number: string; currency: string; outstanding: string; due_date: string | null};
type SendKind = "invoice" | "reminder" | "follow_up" | "update";

const errorText = (error: unknown) => error instanceof Error ? error.message : "Request failed.";
const fullTimeLabel = (stamp: number) =>
  new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"}).format(stamp * 1000);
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

function partyInitials(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (parts[0]?.slice(0, 2) || "BY").toUpperCase();
}

function messageSnippet(body?: string) {
  const line = body?.replace(/^\s*(?:hello|hi)[,!]?\s*\n/i, "").replace(/\s+/g, " ").trim() || "";
  return line.length > 140 ? line.slice(0, 137).trimEnd() + "…" : line;
}

function statusChip(status?: string | null): {label: string; tone: string} | undefined {
  if (!status) return undefined;
  if (status === "paid") return {label: "Paid", tone: "is-mint"};
  if (status === "overdue") return {label: "Overdue", tone: "is-rose"};
  if (status === "open") return {label: "Open", tone: "is-mint"};
  return {label: status.replaceAll("_", " "), tone: ""};
}

const incomingKindMeta: Record<IncomingKind, {label: string; tone: string; avatar: string}> = {
  reply: {label: "Invoice reply", tone: "is-mint", avatar: "payment"},
  payment_update: {label: "Payment update", tone: "is-mint", avatar: "payment"},
  extension_request: {label: "Request more time", tone: "is-amber", avatar: "reminder"},
  general: {label: "General message", tone: "", avatar: "general"},
};

const sendKindMeta: Record<SendKind, {label: string; hint: string; icon: typeof FileText}> = {
  invoice: {label: "Send invoice", hint: "Share balance & request confirmation", icon: FileText},
  reminder: {label: "Payment reminder", hint: "Follow up on upcoming or due payment", icon: Clock},
  follow_up: {label: "Earlier payment", hint: "Request an accelerated payment date", icon: Sparkles},
  update: {label: "Payment update", hint: "Ask buyer for current payment status", icon: MessageSquare},
};

function buildWorkbenchThreads(
  incomingItems: IncomingItem[],
  sentItems: SentMail[],
  localUpdateReplies: Record<string, {id: string; body: string; timestamp: number}[]>,
  isNewFn: (id: string, ts?: number) => boolean,
): ConversationThread[] {
  type Bucket = {
    uid: string;
    buyer: string;
    buyerId: string;
    invoiceId: string;
    invoiceNumber: string;
    sent: SentMail[];
    incoming: IncomingItem[];
  };
  const buckets = new Map<string, Bucket>();
  const standaloneIncoming: IncomingItem[] = [];

  for (const mail of sentItems) {
    const key = `${mail.recipient}:${mail.invoice_id}`;
    const bucket = buckets.get(key) ?? {
      uid: `conv:${key}`,
      buyer: mail.buyer_name,
      buyerId: mail.recipient,
      invoiceId: mail.invoice_id,
      invoiceNumber: mail.number,
      sent: [],
      incoming: [],
    };
    bucket.sent.push(mail);
    buckets.set(key, bucket);
  }

  for (const item of incomingItems) {
    if (item.invoice_id) {
      const key = `${item.buyer_id}:${item.invoice_id}`;
      const bucket = buckets.get(key) ?? {
        uid: `conv:${key}`,
        buyer: item.buyer || "Buyer",
        buyerId: item.buyer_id,
        invoiceId: item.invoice_id,
        invoiceNumber: item.invoice_number ?? "",
        sent: [],
        incoming: [],
      };
      bucket.incoming.push(item);
      buckets.set(key, bucket);
    } else {
      standaloneIncoming.push(item);
    }
  }

  // Merge buyer updates that reference a known invoice number for the same buyer into that invoice thread
  const remainingUpdates: IncomingItem[] = [];
  for (const upd of standaloneIncoming) {
    const match = [...buckets.values()].find(b =>
      b.buyerId === upd.buyer_id && b.invoiceNumber &&
      upd.body.toLowerCase().includes(`invoice ${b.invoiceNumber}`.toLowerCase()),
    );
    if (match) match.incoming.push(upd);
    else remainingUpdates.push(upd);
  }

  const threads: ConversationThread[] = [];

  for (const bucket of buckets.values()) {
    const seen = new Set<string>();
    const messages: ThreadBubble[] = [];
    const sortedSent = [...bucket.sent].sort((a, b) => (a.sent_at ?? a.created_at) - (b.sent_at ?? b.created_at));
    const latestMail = sortedSent[sortedSent.length - 1];
    const rootMail = sortedSent.find(m => !/^re:\s*/i.test(m.subject)) ?? sortedSent[0];

    for (const mail of sortedSent) {
      if (!seen.has("m:" + mail.id)) {
        seen.add("m:" + mail.id);
        messages.push({
          key: "m:" + mail.id,
          fromYou: true,
          author: "You",
          timestamp: mail.sent_at ?? mail.created_at,
          body: mail.body,
          avatarClass: "is-you",
          promiseConfirmation: mail.kind === "payment_promise",
        });
      }
      for (const reply of mail.replies ?? []) {
        if (!seen.has("r:" + reply.id)) {
          seen.add("r:" + reply.id);
          messages.push({
            key: "r:" + reply.id,
            fromYou: false,
            author: bucket.buyer,
            timestamp: reply.created_at,
            body: reply.body,
            avatarClass: "is-supplier",
          });
        }
      }
    }

    const unreadIds: string[] = [];
    for (const item of bucket.incoming) {
      if (isNewFn(item.id, item.created_at)) unreadIds.push(item.id);
      const key = (item.kind === "reply" ? "r:" : "u:") + item.id;
      if (!seen.has(key)) {
        seen.add(key);
        const meta = incomingKindMeta[item.kind];
        messages.push({
          key,
          fromYou: false,
          author: bucket.buyer,
          timestamp: item.created_at,
          body: item.body,
          avatarClass: "is-" + meta.avatar,
        });
      }
    }

    messages.sort((a, b) => a.timestamp - b.timestamp || Number(!!a.promiseConfirmation) - Number(!!b.promiseConfirmation));
    const latest = messages[messages.length - 1];
    const sortedIncoming = [...bucket.incoming].sort((a, b) => a.created_at - b.created_at);
    const latestIncoming = sortedIncoming[sortedIncoming.length - 1];
    const docMail = [...sortedSent].reverse().find(m => m.has_document);
    const docIncoming = [...sortedIncoming].reverse().find(i => i.has_document && i.message_id);
    const infoSource = latestMail ?? latestIncoming;

    threads.push({
      uid: bucket.uid,
      buyer: bucket.buyer,
      buyerId: bucket.buyerId,
      invoiceId: bucket.invoiceId,
      invoiceNumber: bucket.invoiceNumber || latestIncoming?.invoice_number || null,
      title: rootMail ? displaySubject(rootMail.subject)
        : latestIncoming?.subject ? displaySubject(latestIncoming.subject)
        : `Invoice ${bucket.invoiceNumber}`,
      messages,
      latest,
      hasIncoming: messages.some(m => !m.fromYou),
      hasSent: messages.some(m => m.fromYou),
      hasDocument: !!(docMail?.has_document || docIncoming?.has_document),
      documentMessageId: docMail?.id ?? docIncoming?.message_id ?? null,
      unreadIncomingIds: unreadIds,
      isUnread: unreadIds.length > 0,
      primaryKind: latest.fromYou ? "sent" : (latestIncoming?.kind ?? "reply"),
      latestSentMail: latestMail,
      requestedDate: latestIncoming?.requested_date ?? null,
      requestedKind: latestIncoming?.kind ?? null,
      invoiceCurrency: infoSource?.invoice_currency ?? null,
      invoiceTotal: infoSource?.invoice_total ?? null,
      invoiceOutstanding: infoSource?.invoice_outstanding ?? null,
      invoiceDueDate: infoSource?.invoice_due_date ?? null,
      invoiceStatus: infoSource?.invoice_status ?? null,
    });
  }

  for (const item of remainingUpdates) {
    const uid = `upd:${item.id}`;
    const meta = incomingKindMeta[item.kind];
    const invMatch = item.body.match(/\bfor\s+invoice\s+([A-Za-z0-9_-]+)/i);
    const extra = (localUpdateReplies[uid] ?? []).map((rep): ThreadBubble => ({
      key: rep.id, fromYou: true, author: "You", timestamp: rep.timestamp, body: rep.body, avatarClass: "is-you",
    }));
    const messages: ThreadBubble[] = [
      {
        key: "u:" + item.id,
        fromYou: false,
        author: item.buyer || "Buyer",
        timestamp: item.created_at,
        body: item.body,
        avatarClass: "is-" + meta.avatar,
      },
      ...extra,
    ].sort((a, b) => a.timestamp - b.timestamp);
    const unread = isNewFn(item.id, item.created_at);
    threads.push({
      uid,
      buyer: item.buyer || "Buyer",
      buyerId: item.buyer_id,
      invoiceId: null,
      invoiceNumber: invMatch?.[1] ?? null,
      title: item.subject ? displaySubject(item.subject) : meta.label,
      messages,
      latest: messages[messages.length - 1],
      hasIncoming: true,
      hasSent: extra.length > 0,
      hasDocument: false,
      documentMessageId: null,
      unreadIncomingIds: unread ? [item.id] : [],
      isUnread: unread,
      primaryKind: item.kind,
      requestedDate: item.requested_date,
      requestedKind: item.kind,
      invoiceCurrency: null,
      invoiceTotal: null,
      invoiceOutstanding: null,
      invoiceDueDate: null,
      invoiceStatus: null,
    });
  }

  return threads.sort((a, b) => b.latest.timestamp - a.latest.timestamp);
}

function quickRepliesFor(thread: ConversationThread, selectedInvoice?: Invoice) {
  const inv = thread.invoiceNumber || selectedInvoice?.number;
  const invLabel = inv ? `Invoice ${inv}` : "this invoice";
  const currency = thread.invoiceCurrency || selectedInvoice?.currency;
  const outstanding = thread.invoiceOutstanding || selectedInvoice?.outstanding;
  const due = thread.requestedDate || thread.invoiceDueDate || selectedInvoice?.due_date;
  const amount = currency && outstanding ? invoiceMoney(outstanding, currency) : "";

  return [
    {
      label: "Payment confirmed",
      text: outstanding === "0.00"
        ? `Thank you. We have confirmed full payment for ${invLabel}. Your account balance is now settled.`
        : `Thank you for the update on ${invLabel}. We have noted this on your account.${amount ? ` Remaining balance is ${amount}.` : ""}`,
    },
    {
      label: "Extension approved",
      text: `Thank you for reaching out. We have noted your request for extra time on ${invLabel}.${due ? ` Please arrange payment by ${due}.` : ""}`,
    },
    {
      label: "Share payment ref",
      text: `Hi ${thread.buyer}, thank you for the update on ${invLabel}. Could you please share the payment reference or UTR once the transfer is completed?`,
    },
    {
      label: "Balance reminder",
      text: `Hi ${thread.buyer}, quick reminder regarding ${invLabel}${amount ? ` (${amount} remaining)` : ""}${due ? ` with due date ${due}` : ""}. Please let us know when payment is scheduled.`,
    },
  ];
}

function InboxReplyForm({
  thread,
  onSent,
}: {
  thread: ConversationThread;
  onSent: (sentBody: string) => void;
}) {
  const [body, setBody] = useState("");
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sentFlash, setSentFlash] = useState(false);
  const [buyerInvoices, setBuyerInvoices] = useState<Invoice[]>();
  const [pickedInvoiceId, setPickedInvoiceId] = useState("");
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  const needsInvoicePick = !thread.invoiceId;

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 88) + "px";
  }, [body]);

  useEffect(() => {
    setError("");
    setSentFlash(false);
    if (!needsInvoicePick) {
      setBuyerInvoices(undefined);
      setPickedInvoiceId("");
      return;
    }
    let active = true;
    api<{items: Invoice[]}>("/invoices?offset=0")
      .then(result => {
        if (!active) return;
        const matching = result.items.filter(inv => inv.buyer_id === thread.buyerId);
        setBuyerInvoices(matching);
        const preferred = thread.invoiceNumber
          ? matching.find(inv => inv.number.toLowerCase() === thread.invoiceNumber!.toLowerCase())
          : undefined;
        setPickedInvoiceId(preferred?.id ?? matching[0]?.id ?? "");
      })
      .catch(() => {if (active) setBuyerInvoices([]);});
    return () => {active = false;};
  }, [thread.uid, thread.buyerId, thread.invoiceNumber, needsInvoicePick]);

  const targetInvoiceId = thread.invoiceId || pickedInvoiceId;
  const targetInvoice = buyerInvoices?.find(inv => inv.id === targetInvoiceId);
  const rawSubject = thread.invoiceNumber
    ? (thread.title.toLowerCase().includes("invoice") ? thread.title : `Re: Invoice ${thread.invoiceNumber}`)
    : targetInvoice ? `Re: Invoice ${targetInvoice.number}` : thread.title;
  const replySubject = (/^re:\s*/i.test(rawSubject) ? rawSubject : `Re: ${rawSubject}`).slice(0, 180);
  const presets = quickRepliesFor(thread, targetInvoice);

  async function sendReply() {
    if (!body.trim() || !targetInvoiceId || busy) return;
    setBusy(true); setError(""); setSentFlash(false);
    try {
      const sentText = body.trim();
      await api<{status: string}>("/buyer-mail/send", "POST", {
        request_id: requestId,
        invoice_id: targetInvoiceId,
        recipient: thread.buyerId,
        subject: replySubject,
        body: sentText,
        kind: "update",
      });
      setBody("");
      setRequestId(crypto.randomUUID());
      setSentFlash(true);
      onSent(sentText);
      window.setTimeout(() => setSentFlash(false), 3200);
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendReply();
  }

  return <form className="bmsg-composer is-compact" onSubmit={submit} aria-label={`Reply to ${thread.buyer}`}>
    {needsInvoicePick && <div className="bmsg-composer-invoice">
      {buyerInvoices === undefined ? <span>Loading buyer invoices…</span>
        : buyerInvoices.length > 0 ? <>
          <label htmlFor="wb-reply-invoice"><strong>Link invoice:</strong></label>
          <select id="wb-reply-invoice" value={pickedInvoiceId} disabled={busy}
            onChange={event => setPickedInvoiceId(event.target.value)}>
            {buyerInvoices.map(inv => <option key={inv.id} value={inv.id}>
              Invoice {inv.number} · {invoiceMoney(inv.outstanding, inv.currency)} due
            </option>)}
          </select>
        </> : <span>Create an invoice for {thread.buyer} first to send a portal reply.</span>}
    </div>}

    <div className="bmsg-quick-replies" role="group" aria-label="Quick replies">
      <span className="bmsg-quick-label">Quick reply:</span>
      {presets.map(preset => <button key={preset.label} type="button" className="bmsg-quick-chip"
        disabled={busy || !targetInvoiceId}
        onClick={() => {
          setBody(current => current.trim() ? current.trimEnd() + "\n" + preset.text : preset.text);
          inputRef.current?.focus();
        }}>
        {preset.label}
      </button>)}
    </div>

    <div className="bmsg-composer-box is-inline">
      <textarea ref={inputRef} aria-label={`Reply to ${thread.buyer}`} rows={1} maxLength={6000} required value={body}
        placeholder={`Write a reply to ${thread.buyer}…`} disabled={busy || !targetInvoiceId}
        onChange={event => {setBody(event.target.value); if (sentFlash) setSentFlash(false);}}
        onKeyDown={event => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            void sendReply();
          }
        }}/>
      <div className="bmsg-composer-inline-end">
        {sentFlash && <span className="bmsg-inline-notice" role="status"><Check size={13}/> Sent</span>}
        <button type="submit" className="bmsg-send-btn" disabled={busy || !body.trim() || !targetInvoiceId}>
          <Send size={14}/> {busy ? "Sending…" : "Send reply"}
        </button>
      </div>
    </div>
    {error && <p className="error" role="alert" style={{margin: ".5rem 0 0"}}>{error}</p>}
  </form>;
}

function InvoiceInfoCard({
  thread,
  onDownload,
}: {
  thread: ConversationThread;
  onDownload: (messageId: string) => void;
}) {
  const status = statusChip(thread.invoiceStatus);
  if (!thread.invoiceNumber && !thread.requestedDate) return null;

  return <div className="bmsg-info-card">
    <div className="bmsg-info-card-head">
      <span className="bmsg-attachment-icon"><FileText size={18}/></span>
      <div className="bmsg-attachment-info">
        <strong>{thread.invoiceNumber ? `Invoice ${thread.invoiceNumber}` : "Buyer request details"}</strong>
        <small>
          {thread.hasDocument ? "Attached invoice document"
            : thread.invoiceNumber ? `${thread.buyer} · Invoice details`
            : `${thread.buyer} · Portal update`}
        </small>
      </div>
      {thread.hasDocument && thread.documentMessageId && <button type="button" className="secondary bmsg-attachment-dl"
        onClick={() => onDownload(thread.documentMessageId!)}>
        <Download size={13}/> Download
      </button>}
    </div>
    {(thread.invoiceOutstanding || thread.invoiceTotal || thread.invoiceDueDate || status || thread.requestedDate) && <dl className="bmsg-info-grid">
      {thread.invoiceCurrency && thread.invoiceOutstanding && <div>
        <dt>Remaining due</dt>
        <dd>{invoiceMoney(thread.invoiceOutstanding, thread.invoiceCurrency)}</dd>
      </div>}
      {thread.invoiceCurrency && thread.invoiceTotal && <div>
        <dt>Invoice total</dt>
        <dd>{invoiceMoney(thread.invoiceTotal, thread.invoiceCurrency)}</dd>
      </div>}
      {thread.invoiceDueDate && <div>
        <dt>Due date</dt>
        <dd>{thread.invoiceDueDate}</dd>
      </div>}
      {status && <div>
        <dt>Invoice status</dt>
        <dd><span className={"bmsg-chip " + status.tone}>{status.label}</span></dd>
      </div>}
      {thread.requestedDate && <div>
        <dt>{thread.requestedKind === "extension_request" ? "Requested due date" : "Expected pay date"}</dt>
        <dd>{thread.requestedDate}</dd>
      </div>}
    </dl>}
  </div>;
}

export type InboxSubFilter = "all" | "unread" | "incoming" | "sent";

function UnifiedInbox({
  scope, activityVersion, editor, history, historyRefreshing, historyError,
  initialFilter, onUnreadChange, onRefreshHistory, onGoCompose, onFollowUp,
}: {
  scope: string;
  activityVersion: string;
  editor: boolean;
  history?: SentHistory;
  historyRefreshing: boolean;
  historyError: string;
  initialFilter?: {sub: InboxSubFilter; query: string; seq: number};
  onUnreadChange: (counts: {total: number; unread: number}) => void;
  onRefreshHistory: () => void;
  onGoCompose: () => void;
  onFollowUp: (mail: SentMail) => Promise<void>;
}) {
  const [incomingFeed, setIncomingFeed] = useState<IncomingFeed>();
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [incomingRefreshing, setIncomingRefreshing] = useState(false);
  const [incomingError, setIncomingError] = useState("");
  const [selectedUid, setSelectedUid] = useState("");
  const [query, setQuery] = useState(initialFilter?.query ?? "");
  const [subFilter, setSubFilter] = useState<InboxSubFilter>(initialFilter?.sub ?? "all");
  const [followUpBusy, setFollowUpBusy] = useState(false);
  const [downloadError, setDownloadError] = useState("");
  const [localUpdateReplies, setLocalUpdateReplies] = useState<Record<string, {id: string; body: string; timestamp: number}[]>>({});
  const clock = useMessageClock();
  const reads = useMessageReads(`${scope}:inbox`);
  const recentActivity = offset === 0 ? activityVersion : "";
  const threadEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (initialFilter?.seq) {
      setSubFilter(initialFilter.sub);
      setQuery(initialFilter.query);
      setSelectedUid("");
    }
  }, [initialFilter]);

  useEffect(() => {
    let active = true;
    setIncomingRefreshing(true);
    api<IncomingFeed>("/buyer-mail/incoming?offset=" + offset)
      .then(result => {if (active) {setIncomingFeed(result); setIncomingError("");}})
      .catch(failure => {if (active) setIncomingError(errorText(failure));})
      .finally(() => {if (active) setIncomingRefreshing(false);});
    return () => {active = false;};
  }, [offset, revision, recentActivity]);

  const [pagedSent, setPagedSent] = useState<SentHistory>();
  useEffect(() => {
    if (offset === 0) {
      setPagedSent(undefined);
      return;
    }
    let active = true;
    api<SentHistory>("/buyer-mail?offset=" + offset)
      .then(result => {if (active) setPagedSent(result);})
      .catch(() => {});
    return () => {active = false;};
  }, [offset, revision]);

  const activeSent = offset === 0 ? history : pagedSent;
  const incomingItems = incomingFeed?.items ?? [];
  const sentItems = activeSent?.items ?? [];

  const threads = buildWorkbenchThreads(incomingItems, sentItems, localUpdateReplies, reads.isNew);
  const unreadCount = threads.filter(thread => thread.isUnread).length;
  const incomingCount = threads.filter(thread => thread.hasIncoming).length;
  const sentCount = threads.filter(thread => thread.hasSent).length;

  useEffect(() => {
    if (incomingFeed || activeSent) {
      onUnreadChange({total: threads.length, unread: unreadCount});
    }
  }, [incomingFeed, activeSent, threads.length, unreadCount, onUnreadChange]);

  const normalizedQuery = query.trim().toLowerCase();
  const filtered = threads.filter(thread => {
    if (subFilter === "unread" && !thread.isUnread) return false;
    if (subFilter === "incoming" && !thread.hasIncoming) return false;
    if (subFilter === "sent" && !thread.hasSent) return false;
    if (!normalizedQuery) return true;
    return [
      thread.buyer,
      thread.title,
      thread.invoiceNumber ?? "",
      thread.invoiceNumber ? `invoice ${thread.invoiceNumber}` : "",
      ...thread.messages.map(m => m.body),
    ].some(value => value.toLowerCase().includes(normalizedQuery));
  });

  const selected = threads.find(thread => thread.uid === selectedUid);
  const loading = !incomingFeed && !activeSent && !incomingError && !historyError;
  const combinedError = incomingError || historyError;
  const refreshing = incomingRefreshing || historyRefreshing;
  const hasMore = Boolean(
    subFilter === "sent" ? activeSent?.has_more
      : subFilter === "incoming" || subFilter === "unread" ? incomingFeed?.has_more
      : incomingFeed?.has_more || activeSent?.has_more,
  );
  const hasFilter = subFilter !== "all" || normalizedQuery.length > 0;

  function refreshAll() {
    setIncomingError("");
    setDownloadError("");
    setRevision(v => v + 1);
    onRefreshHistory();
  }
  function changePage(next: number) {
    setOffset(next); setIncomingFeed(undefined); setSelectedUid(""); setIncomingError(""); setDownloadError("");
  }
  function openThread(thread: ConversationThread) {
    for (const id of thread.unreadIncomingIds) reads.markOpened(id);
    setDownloadError("");
    setSelectedUid(thread.uid);
  }
  function downloadInvoice(messageId: string) {
    setDownloadError("");
    void download("/buyer-mail/" + messageId + "/document").catch(failure => setDownloadError(errorText(failure)));
  }
  async function handleFollowUp(mail: SentMail) {
    setFollowUpBusy(true);
    try { await onFollowUp(mail); }
    finally { setFollowUpBusy(false); }
  }

  return <section className={"bmsg-shell " + (selected ? "reading" : "") + (!loading && threads.length === 0 && offset === 0 ? " is-full" : "")}
    aria-label="Messages inbox">
    {loading && <div className="bmsg-list-pane" role="status" aria-label="Loading messages">
      <div className="bmsg-list-header"><div className="bmsg-list-title"><h2>Inbox</h2></div></div>
      <div className="bmsg-skeleton-list">
        <div className="bmsg-skeleton"/><div className="bmsg-skeleton"/><div className="bmsg-skeleton"/><div className="bmsg-skeleton"/>
      </div>
    </div>}

    {!loading && combinedError && threads.length === 0 && <div className="bmsg-list-pane" style={{padding: "1.25rem"}}>
      <p className="error" role="alert">{combinedError}</p>
      <button type="button" className="secondary" onClick={refreshAll}>
        <RefreshCw size={15}/> Retry
      </button>
    </div>}

    {!loading && threads.length === 0 && !combinedError && (offset > 0
      ? <div className="bmsg-welcome">
        <span className="bmsg-welcome-icon"><Mail size={26}/></span>
        <h3>No more messages</h3>
        <p>You have reached the end of your message history.</p>
        <button type="button" className="secondary" onClick={() => changePage(offset - 25)}>
          <ArrowLeft size={15}/> Previous messages
        </button>
      </div>
      : <div className="bmsg-welcome">
        <span className="bmsg-welcome-icon"><Mail size={28}/></span>
        <h3>Your inbox is all caught up</h3>
        <p>Incoming buyer replies, portal updates, and messages you send to buyers will appear together here.</p>
        {editor && <button type="button" className="bmsg-send-btn" style={{marginTop: ".35rem"}} onClick={onGoCompose}>
          <Send size={14}/> Send a buyer message
        </button>}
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
            disabled={refreshing} onClick={refreshAll}>
            <RefreshCw size={15} className={refreshing ? "bmsg-spin" : undefined}/>
          </button>
        </div>

        <div className="bmsg-search-wrap">
          <div className="bmsg-search">
            <Search size={15} aria-hidden="true"/>
            <input type="search" value={query} placeholder="Search buyer, invoice, or message…"
              aria-label="Search inbox messages" onChange={event => setQuery(event.target.value)}/>
            {query && <button type="button" className="bmsg-search-clear" aria-label="Clear search"
              onClick={() => setQuery("")}><X size={14}/></button>}
          </div>
        </div>

        <div className="bmsg-filters" role="group" aria-label="Inbox sections">
          {([
            ["all", `All (${threads.length})`],
            ["unread", `Unread${unreadCount ? ` (${unreadCount})` : ""}`],
            ["incoming", `Incoming (${incomingCount})`],
            ["sent", `Sent (${sentCount})`],
          ] as [InboxSubFilter, string][]).map(([key, label]) => <button key={key} type="button"
            className="bmsg-filter-chip" aria-pressed={subFilter === key} onClick={() => setSubFilter(key)}>{label}</button>)}
        </div>

        {combinedError && <p className="error" role="alert" style={{margin: ".5rem .8rem 0"}}>{combinedError}</p>}

        {filtered.length === 0 ? <div className="bmsg-list-empty">
          <Search size={22}/>
          <p>{subFilter === "sent" ? "No sent messages match your filter." : "No messages match your current filter."}</p>
          {hasFilter && <button type="button" className="bmsg-filter-chip"
            onClick={() => {setQuery(""); setSubFilter("all");}}>Show all messages</button>}
        </div> : <ul className="bmsg-list" aria-label="All conversations">
          {filtered.map(thread => {
            const dateObj = new Date(thread.latest.timestamp * 1000);
            const isSelected = thread.uid === selectedUid;
            const kindMeta = thread.primaryKind === "sent" ? null : incomingKindMeta[thread.primaryKind];
            const avatarTone = kindMeta ? kindMeta.avatar : "payment";
            return <li className="bmsg-list-item" key={thread.uid}>
              <button type="button" className={"bmsg-row-btn" + (thread.isUnread ? " is-unread" : "")}
                aria-pressed={isSelected} onClick={() => openThread(thread)}>
                <span className={"bmsg-avatar is-" + avatarTone} aria-hidden="true">
                  {thread.primaryKind === "payment_update" ? <CreditCard size={16}/>
                    : thread.primaryKind === "extension_request" ? <Clock size={16}/>
                    : <CircleCheck size={16}/>}
                  {thread.isUnread && <span className="bmsg-unread-dot"/>}
                </span>
                <span className="bmsg-row-body">
                  <span className="bmsg-row-top">
                    <span className="bmsg-row-sender">{thread.latest.fromYou ? `To ${thread.buyer}` : thread.buyer}</span>
                    <time className="bmsg-row-time" dateTime={dateObj.toISOString()} title={dateObj.toLocaleString()}>
                      {compactTime(thread.latest.timestamp, clock)}
                    </time>
                  </span>
                  <span className="bmsg-row-subject" title={thread.title}>{thread.title}</span>
                  <span className="bmsg-row-snippet">{messageSnippet(thread.latest.body)}</span>
                  <span className="bmsg-row-tags">
                    {thread.isUnread && <span className="bmsg-chip is-new">New</span>}
                    {thread.invoiceNumber && <span className="bmsg-chip is-mint">Inv {thread.invoiceNumber}</span>}
                    {thread.hasDocument && <span className="bmsg-chip"><Paperclip size={11}/> File</span>}
                    {thread.hasSent && thread.hasIncoming ? <span className="bmsg-chip is-mint"><CheckCheck size={11}/> {thread.messages.length}</span>
                      : thread.hasSent ? <span className="bmsg-chip"><ArrowUpRight size={11}/> Sent</span>
                      : kindMeta ? <span className={"bmsg-chip " + kindMeta.tone}><ArrowDownLeft size={11}/> {kindMeta.label}</span> : null}
                    {thread.requestedDate && <span className="bmsg-chip is-amber">{thread.requestedDate}</span>}
                  </span>
                </span>
              </button>
            </li>;
          })}
        </ul>}

        {(offset > 0 || hasMore) && <div className="bmsg-pagination">
          <button type="button" className="secondary" disabled={!offset} onClick={() => changePage(Math.max(0, offset - 25))}>
            <ArrowLeft size={14}/> Previous
          </button>
          <button type="button" className="secondary" disabled={!hasMore} onClick={() => changePage(offset + 25)}>
            Next <ArrowRight size={14}/>
          </button>
        </div>}
      </div>

      <div className="bmsg-reader-pane">
        {selected ? (() => {
          const invStatus = statusChip(selected.invoiceStatus);
          return <>
            <header className="bmsg-reader-header">
              <div className="bmsg-reader-title-group">
                <button type="button" className="secondary bmsg-back-btn" onClick={() => setSelectedUid("")}>
                  <ArrowLeft size={15}/> Back to inbox
                </button>
                <h3>{selected.title}</h3>
                <div className="bmsg-reader-meta-row">
                  {selected.invoiceNumber && <span className="bmsg-chip is-mint"><FileText size={11}/> Invoice {selected.invoiceNumber}</span>}
                  {selected.hasSent && <span className="bmsg-chip"><ArrowUpRight size={11}/> Sent</span>}
                  {invStatus && <span className={"bmsg-chip " + invStatus.tone}>{invStatus.label}</span>}
                  {selected.messages.length > 1 && <span className="bmsg-chip is-mint"><CheckCheck size={11}/> {selected.messages.length} messages</span>}
                  <span>·</span>
                  <span><strong>{selected.buyer}</strong> · {fullTimeLabel(selected.latest.timestamp)}</span>
                </div>
              </div>
              <div className="bmsg-reader-actions">
                {selected.hasDocument && selected.documentMessageId && <button type="button" className="secondary bmsg-download-btn"
                  onClick={() => downloadInvoice(selected.documentMessageId!)}>
                  <Download size={15}/> Download invoice
                </button>}
                {editor && selected.latestSentMail && <button type="button" className="secondary bmsg-download-btn" disabled={followUpBusy}
                  onClick={() => void handleFollowUp(selected.latestSentMail!)}>
                  <PenLine size={14}/> Follow-up
                </button>}
              </div>
            </header>

            <div className="bmsg-thread">
              {downloadError && <p className="error" role="alert">{downloadError}</p>}
              {selected.messages.map((bubble, idx) => <article className={"bmsg-bubble-group" + (bubble.fromYou ? " is-you" : "")} key={bubble.key}>
                <span className={"bmsg-avatar is-sm " + bubble.avatarClass} aria-hidden="true">
                  {bubble.fromYou ? "You" : partyInitials(selected.buyer)}
                </span>
                <div className="bmsg-bubble-wrap">
                  <div className="bmsg-bubble-meta">
                    <strong>{bubble.author}</strong>
                    <span>{fullTimeLabel(bubble.timestamp)}</span>
                  </div>
                  <div className="bmsg-bubble">{bubble.body}</div>
                  {idx === 0 && <InvoiceInfoCard thread={selected} onDownload={downloadInvoice}/>}
                </div>
              </article>)}
              <div ref={threadEndRef}/>
            </div>

            {editor && <InboxReplyForm key={selected.uid} thread={selected} onSent={sentText => {
              if (!selected.invoiceId) {
                setLocalUpdateReplies(prev => ({
                  ...prev,
                  [selected.uid]: [...(prev[selected.uid] ?? []), {
                    id: crypto.randomUUID(), body: sentText, timestamp: Math.floor(Date.now() / 1000),
                  }],
                }));
              }
              onRefreshHistory();
              window.setTimeout(() => threadEndRef.current?.scrollIntoView({behavior: "smooth", block: "end"}), 180);
            }}/>}
          </>;
        })() : <div className="bmsg-welcome">
          <span className="bmsg-welcome-icon"><Mail size={30}/></span>
          <h3>Select a message</h3>
          <p>Read buyer updates, view invoice details &amp; attached documents, or reply right away with quick templates.</p>
          <div className="bmsg-welcome-stats">
            <span className="bmsg-stat-pill"><strong>{unreadCount}</strong> unread</span>
            <span className="bmsg-stat-pill"><strong>{incomingCount}</strong> incoming</span>
            <span className="bmsg-stat-pill"><strong>{sentCount}</strong> sent</span>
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

function WorkbenchCompose({draft, organization, onSent, onClearDraft}: {
  draft?: {invoice: Invoice; kind: SendKind};
  organization: string;
  onSent: () => void;
  onClearDraft: () => void;
}) {
  const [page, setPage] = useState<{items: Invoice[]; has_more: boolean}>();
  const [invoiceOffset, setInvoiceOffset] = useState(0);
  const [invoice, setInvoice] = useState<Invoice | undefined>(draft?.invoice);
  const [buyer, setBuyer] = useState<Buyer>();
  const [kind, setKind] = useState<SendKind>(draft?.kind ?? "invoice");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  function applyTemplate(row: Invoice, type: SendKind) {
    setInvoice(row); setKind(type); setRequestId(crypto.randomUUID()); setNotice(""); setError("");
    setSubject((type === "invoice" ? "Invoice " : "Re: Invoice ") + row.number);
    const amount = invoiceMoney(row.outstanding, row.currency);
    const details = "Invoice " + row.number + " has an outstanding balance of " + amount +
      (row.due_date ? " and a due date of " + row.due_date : "") + ".";
    const request = type === "invoice" ? "Please confirm receipt and let us know your expected payment date."
      : type === "reminder" ? "Could you confirm when payment will be made?"
      : type === "follow_up" ? "Would it be possible to release payment earlier? Please let us know the earliest date you can arrange."
      : "Could you share the current payment status and let us know if you need anything from us?";
    setBody("Hello,\n\n" + details + "\n\n" + request + "\n\nThank you.");
  }

  useEffect(() => {
    if (draft) {
      applyTemplate(draft.invoice, draft.kind);
      onClearDraft();
    }
  }, [draft, onClearDraft]);

  useEffect(() => {
    let active = true;
    api<{items: Invoice[]; has_more: boolean}>("/invoices?offset=" + invoiceOffset)
      .then(result => {if (active) setPage(result);})
      .catch(failure => {if (active) setError(errorText(failure));});
    return () => {active = false;};
  }, [invoiceOffset]);

  useEffect(() => {
    setBuyer(undefined);
    if (!invoice) return;
    let active = true;
    api<Buyer>("/buyers/" + invoice.buyer_id)
      .then(result => {if (active) setBuyer(result);})
      .catch(failure => {if (active) setError(errorText(failure));});
    return () => {active = false;};
  }, [invoice]);

  async function sendNow() {
    if (!invoice || !buyer || busy || !subject.trim() || !body.trim()) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await api<{status: string}>("/buyer-mail/send", "POST", {
        request_id: requestId, invoice_id: invoice.id, recipient: buyer.id, subject, body, kind,
      });
      setNotice(result.status === "sent"
        ? "Message sent to " + buyer.name + " in their PayRecover inbox."
        : "Message could not be delivered.");
      setInvoice(undefined);
      setSubject("");
      setBody("");
      onSent();
    } catch (failure) {setError(errorText(failure));}
    finally {setBusy(false);}
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendNow();
  }

  return <div className="bmsg-compose-grid">
    <section className="bmsg-surface-card" aria-label="Send a buyer message">
      <div className="bmsg-card-head">
        <div>
          <h2>Send a buyer message</h2>
          <p>Select a saved invoice and send an update straight to the buyer’s PayRecover inbox.</p>
        </div>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="bmsg-sent-banner" role="status"><CircleCheck size={16}/> {notice}</p>}
      <form onSubmit={submit}>
        <label className="bmsg-field-label">
          <span>Saved invoice</span>
          <select value={invoice?.id ?? ""} disabled={busy} onChange={event => {
            const row = page?.items.find(item => item.id === event.target.value);
            if (row) applyTemplate(row, kind);
            else {setInvoice(undefined); setSubject(""); setBody("");}
          }}>
            <option value="">Select an invoice</option>
            {invoice && !page?.items.some(row => row.id === invoice.id) && <option value={invoice.id}>Invoice {invoice.number}</option>}
            {page?.items.map(row => <option key={row.id} value={row.id}>
              Invoice {row.number} · {invoiceMoney(row.outstanding, row.currency)} due
            </option>)}
          </select>
        </label>
        {(invoiceOffset > 0 || page?.has_more) && <div className="actions" style={{marginBottom: ".9rem"}}>
          <button type="button" className="secondary" disabled={!invoiceOffset || busy} onClick={() => setInvoiceOffset(v => v - 50)}>
            <ArrowLeft size={14}/> Previous invoices
          </button>
          <button type="button" className="secondary" disabled={!page?.has_more || busy} onClick={() => setInvoiceOffset(v => v + 50)}>
            Next invoices <ArrowRight size={14}/>
          </button>
        </div>}

        <div className="bmsg-kind-grid is-four" role="group" aria-label="Message type">
          {(Object.keys(sendKindMeta) as SendKind[]).map(key => {
            const meta = sendKindMeta[key];
            const Icon = meta.icon;
            return <button key={key} type="button" className="bmsg-kind-card" disabled={busy || !invoice}
              aria-pressed={kind === key} onClick={() => {if (invoice) applyTemplate(invoice, key);}}>
              <span className="bmsg-kind-icon"><Icon size={16}/></span>
              <strong>{meta.label}</strong>
              <small>{meta.hint}</small>
            </button>;
          })}
        </div>

        {invoice && <>
          <div className="bmsg-recipient-bar">
            <span><strong>To:</strong> {buyer ? buyer.name : "Loading buyer…"}</span>
            <span className="bmsg-chip is-mint">PayRecover Buyer Portal</span>
          </div>
          <label className="bmsg-field-label">
            <span>Subject</span>
            <input type="text" value={subject} onChange={event => setSubject(event.target.value)} maxLength={180} required disabled={busy}/>
          </label>
          <div className="bmsg-field-label">
            <label htmlFor="workbench-compose-body" style={{margin: 0}}>Message</label>
            <div className="bmsg-composer-box">
              <textarea id="workbench-compose-body" value={body} onChange={event => setBody(event.target.value)}
                maxLength={6000} rows={6} required disabled={busy}
                onKeyDown={event => {
                  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
                    event.preventDefault();
                    void sendNow();
                  }
                }}/>
              <div className="bmsg-composer-footer">
                <span className="bmsg-composer-hint">
                  <span><kbd>Ctrl</kbd> + <kbd>Enter</kbd> to send</span>
                  {body.length > 0 && <span>{body.length.toLocaleString()} / 6,000</span>}
                </span>
                <button type="submit" className="bmsg-send-btn" disabled={busy || !buyer || !subject.trim() || !body.trim()}>
                  <Send size={14}/> {busy ? "Sending…" : "Send to buyer"}
                </button>
              </div>
            </div>
          </div>
        </>}
      </form>
    </section>

    <section className="bmsg-surface-card" aria-label="Message preview">
      <div className="bmsg-card-head">
        <div>
          <h2>Buyer inbox preview</h2>
          <p>How this message will appear to your buyer.</p>
        </div>
        <span className="bmsg-chip is-mint">{sendKindMeta[kind].label}</span>
      </div>
      {invoice ? <div className="bmsg-preview-card">
        <div className="bmsg-row-tags" style={{marginTop: 0}}>
          <span className="bmsg-chip is-mint"><FileText size={11}/> Invoice {invoice.number}</span>
          {invoice.due_date && <span className="bmsg-chip is-amber"><Clock size={11}/> Due {invoice.due_date}</span>}
        </div>
        <h3>{subject || "Subject"}</h3>
        <div className="bmsg-bubble-meta" style={{justifyContent: "flex-start", paddingInline: 0}}>
          <strong>{organization}</strong>
          <span>→</span>
          <span>{buyer?.name ?? "Buyer"}</span>
        </div>
        <p className="bmsg-preview-body">{body}</p>
      </div> : <div className="bmsg-welcome" style={{borderRadius: "1rem", padding: "2rem 1.25rem"}}>
        <span className="bmsg-welcome-icon" style={{width: "3.4rem", height: "3.4rem"}}><Mail size={22}/></span>
        <h3>Choose an invoice</h3>
        <p>Select a saved invoice on the left to pre-fill the balance, due date, and buyer details automatically.</p>
      </div>}
    </section>
  </div>;
}

function WorkbenchCompanies({history, refreshing, error, onRefresh, onOpenCompany}: {
  history?: SentHistory; refreshing: boolean; error: string;
  onRefresh: () => void; onOpenCompany: (name: string) => void;
}) {
  const [search, setSearch] = useState("");
  const companies = history?.companies ?? [];
  const filtered = companies.filter(company => company.name.toLowerCase().includes(search.trim().toLowerCase()));

  return <section className="bmsg-surface-card" aria-label="Companies contacted">
    <div className="bmsg-card-head">
      <div>
        <div className="bmsg-list-title">
          <h2>Companies contacted</h2>
          {history && <span className="bmsg-count-badge">{companies.length}</span>}
        </div>
        <p>Active buyer accounts you have reached through the PayRecover Buyer Portal.</p>
      </div>
      <button type="button" className="bmsg-icon-btn" title="Refresh companies" aria-label="Refresh companies"
        disabled={refreshing} onClick={onRefresh}>
        <RefreshCw size={15} className={refreshing ? "bmsg-spin" : undefined}/>
      </button>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {!!companies.length && <div className="bmsg-search" style={{maxWidth: "24rem", marginBottom: "1rem"}}>
      <Search size={15} aria-hidden="true"/>
      <input type="search" value={search} placeholder="Search company name…" aria-label="Search companies contacted"
        onChange={event => setSearch(event.target.value)}/>
      {search && <button type="button" className="bmsg-search-clear" aria-label="Clear search"
        onClick={() => setSearch("")}><X size={14}/></button>}
    </div>}
    {!history && !error && <div className="bmsg-skeleton-list" style={{padding: 0}}>
      <div className="bmsg-skeleton"/><div className="bmsg-skeleton"/>
    </div>}
    {history && !companies.length && <div className="bmsg-welcome" style={{borderRadius: "1rem"}}>
      <span className="bmsg-welcome-icon"><Building2 size={26}/></span>
      <h3>No companies contacted yet</h3>
      <p>Once you send a message to a buyer account, their company summary will appear here.</p>
    </div>}
    {!!companies.length && filtered.length === 0 && <div className="bmsg-list-empty">
      <Search size={22}/>
      <p>No companies match “{search}”.</p>
      <button type="button" className="bmsg-filter-chip" onClick={() => setSearch("")}>Clear search</button>
    </div>}
    {!!filtered.length && <div className="bmsg-company-grid">
      {filtered.map(company => <article className="bmsg-company-card" key={company.buyer_id + company.name}>
        <div className="bmsg-company-head">
          <span className="bmsg-avatar is-supplier" aria-hidden="true">{partyInitials(company.name)}</span>
          <div style={{minWidth: 0}}>
            <strong title={company.name}>{company.name}</strong>
            <small>{company.sent} {company.sent === 1 ? "message" : "messages"} sent</small>
          </div>
        </div>
        <div style={{marginTop: "auto", display: "flex", justifyContent: "space-between", alignItems: "center", gap: ".5rem"}}>
          <span className="bmsg-chip is-mint"><Check size={11}/> Portal active</span>
          <button type="button" className="secondary" style={{minHeight: "2rem", padding: ".35rem .7rem", fontSize: ".78rem"}}
            onClick={() => onOpenCompany(company.name)}>
            View sent <ArrowRight size={13}/>
          </button>
        </div>
      </article>)}
    </div>}
  </section>;
}

export function WorkbenchMessages({editor, view, onNavigate, alerts, scope, organization, paymentVersion = ""}: {
  editor: boolean;
  view: MessageSection;
  onNavigate: (view: MessageSection) => void;
  alerts: PortalAlerts;
  scope: string;
  organization: string;
  paymentVersion?: string;
}) {
  const [counts, setCounts] = useState<{total: number; unread: number}>();
  const [history, setHistory] = useState<SentHistory>();
  const [historyRevision, setHistoryRevision] = useState(0);
  const [historyRefreshing, setHistoryRefreshing] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [inboxFilter, setInboxFilter] = useState<{sub: InboxSubFilter; query: string; seq: number}>();
  const [composeDraft, setComposeDraft] = useState<{invoice: Invoice; kind: SendKind}>();
  const inboxVersion = alerts.version("inbox") + "|" + paymentVersion;

  useEffect(() => {
    let active = true;
    setHistoryRefreshing(true);
    api<SentHistory>("/buyer-mail?offset=0")
      .then(result => {if (active) {setHistory(result); setHistoryError("");}})
      .catch(failure => {if (active) setHistoryError(errorText(failure));})
      .finally(() => {if (active) setHistoryRefreshing(false);});
    return () => {active = false;};
  }, [historyRevision, inboxVersion]);

  async function startFollowUp(mail: SentMail) {
    try {
      const invoice = await api<Invoice>("/invoices/" + mail.invoice_id);
      setComposeDraft({invoice, kind: "follow_up"});
      onNavigate("compose");
    } catch (failure) {
      setHistoryError(errorText(failure));
    }
  }

  return <div className="bmsg-workspace">
    <div className="bmsg-topbar">
      <div className="bmsg-title-group">
        <h1>Messages</h1>
        <span className="bmsg-title-sub" aria-hidden="true">
          <span className="bmsg-status-dot"/>
          <span>{organization}</span>
        </span>
      </div>
      <div className="bmsg-tabs" role="group" aria-label="Messages sections">
        <button type="button" aria-pressed={view === "inbox"} onClick={() => onNavigate("inbox")}>
          <Mail size={16}/> <span>Inbox</span>
          {(counts && (counts.unread > 0 || counts.total > 0))
            ? <span className="bmsg-tab-count">{counts.unread > 0 ? counts.unread : counts.total}</span>
            : alerts.unread.has("inbox") ? <span className="bmsg-status-dot"/> : null}
        </button>
        {editor && <button type="button" aria-pressed={view === "compose"} onClick={() => onNavigate("compose")}>
          <Send size={16}/> <span>Send message</span>
        </button>}
        <button type="button" aria-pressed={view === "companies"} onClick={() => onNavigate("companies")}>
          <Building2 size={16}/> <span>Companies</span>
          {history && history.companies.length > 0 && <span className="bmsg-tab-count">{history.companies.length}</span>}
        </button>
      </div>
    </div>

    <div hidden={view !== "inbox"}>
      <UnifiedInbox
        scope={scope}
        activityVersion={inboxVersion}
        editor={editor}
        history={history}
        historyRefreshing={historyRefreshing}
        historyError={historyError}
        initialFilter={inboxFilter}
        onUnreadChange={setCounts}
        onRefreshHistory={() => setHistoryRevision(v => v + 1)}
        onGoCompose={() => onNavigate("compose")}
        onFollowUp={startFollowUp}/>
    </div>
    {editor && view === "compose" && <WorkbenchCompose draft={composeDraft} organization={organization}
      onClearDraft={() => setComposeDraft(undefined)}
      onSent={() => setHistoryRevision(v => v + 1)}/>}
    {view === "companies" && <WorkbenchCompanies history={history} refreshing={historyRefreshing} error={historyError}
      onRefresh={() => setHistoryRevision(v => v + 1)}
      onOpenCompany={name => {setInboxFilter(prev => ({sub: "sent", query: name, seq: (prev?.seq ?? 0) + 1})); onNavigate("inbox");}}/>}
  </div>;
}
