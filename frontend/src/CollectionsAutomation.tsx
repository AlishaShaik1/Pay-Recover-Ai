import type { PortalAlerts } from "./PortalNotifications";
import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle, ArrowRight, BellOff, BellRing, CalendarCheck2, CheckCircle2, ChevronDown,
  Clock, Download, FolderKanban, MessageSquare, Paperclip, RefreshCw, Scale, ScanLine,
  ScanSearch, Search, Send, SlidersHorizontal, Users, X, XCircle,
} from "lucide-react";
import { api, download } from "./api/client";
import { displaySubject, useMessageClock, useMessageReads } from "./MessageRow";
import { StatusBadge } from "./SupplierUI";
import { collectionSections, workspaceHref, type CollectionSection } from "./workspaceNavigation";
import "./collections-assistant.css";
import "./workbench-pages.css";
import "./collections.css";

type Entry = {
  id: string; status?: string; kind?: string; subject?: string; body?: string; reason?: string;
  source?: string; sender?: string; thread_id?: string; external_id?: string; received_at?: number; reviewed_at?: number;
  context_status?: string; intents?: string[]; invoice_number?: string; invoice_reference?: string;
  document_id?: string; version?: number; promised_date?: string; amount_minor?: number;
  buyer_name?: string; buyer_message?: string; currency?: string; payment_references?: string[];
  extension?: {current_due: string | null; suggested_due: string | null; used: boolean};
  response_status?: string; promise_proposal?: {date: string | null; amount_minor: number | null};
  created_at?: number; delivered_at?: number; has_attachment?: boolean;
};

type Policy = {enabled: boolean; first_after: number; interval_days: number; contact_cap: number};
type TabKey = Exclude<CollectionSection, "requests">;

const base = "/collections";
const sourceNames: Record<string, string> = {
  portal: "Buyer portal", buyer_payment_request: "Buyer confirmed in Payment requests",
  voice: "Voice session", phone: "Buyer phone call",
};

const tabMeta: Record<TabKey, {eyebrow: string; description: string; emptyTitle: string; emptyBody: string}> = {
  queue: {
    eyebrow: "OUTGOING QUEUE",
    description: "Review draft replies, approve due-date extensions, and monitor delivered reminders.",
    emptyTitle: "No drafts or reminders here",
    emptyBody: "Scan for due reminders or wait for new buyer replies to generate drafts.",
  },
  promises: {
    eyebrow: "COMMITMENTS",
    description: "Track buyer-confirmed payment commitments and promises detected in messages.",
    emptyTitle: "No promises recorded yet",
    emptyBody: "Buyer-confirmed promises and promises found in buyer messages will appear here.",
  },
  cases: {
    eyebrow: "EXCEPTION TRACKING",
    description: "Resolve open collection follow-ups and route disputes to Dispute Centre.",
    emptyTitle: "No collection cases here",
    emptyBody: "Escalated follow-ups and payment disputes will appear in this queue.",
  },
  incoming: {
    eyebrow: "INTENT INTELLIGENCE",
    description: "Inspect analysed buyer messages, detected intents, and invoice matches.",
    emptyTitle: "No analysed messages yet",
    emptyBody: "New buyer replies from the Buyer Portal are analysed automatically.",
  },
  sandbox: {
    eyebrow: "DISPATCH ARCHIVE",
    description: "Audit delivered portal reminders, replies, and shared invoice attachments.",
    emptyTitle: "No deliveries recorded yet",
    emptyBody: "Approved reminders and buyer replies appear here once delivered.",
  },
  policy: {
    eyebrow: "AUTOMATION SCHEDULE",
    description: "Control reminder cadence and contact caps across your organisation's calendar.",
    emptyTitle: "",
    emptyBody: "",
  },
};

const relativeTime = new Intl.RelativeTimeFormat("en", {numeric: "always"});
const olderDate = new Intl.DateTimeFormat(undefined, {dateStyle: "medium"});
const DAY = 24 * 60 * 60;

function shortRelative(timestamp: number, now: number) {
  const age = Math.max(0, now - timestamp);
  if (age < 60) return "Just now";
  if (age < 3600) return relativeTime.format(-Math.floor(age / 60), "minute");
  if (age < DAY) return relativeTime.format(-Math.floor(age / 3600), "hour");
  if (age < 7 * DAY) return relativeTime.format(-Math.floor(age / DAY), "day");
  return olderDate.format(timestamp * 1000);
}

function previewText(body?: string) {
  const line = body?.replace(/^\s*(?:hello|hi)[,!]?\s*\n/i, "").replace(/\s+/g, " ").trim() || "";
  return line.length > 140 ? line.slice(0, 137).trimEnd() + "…" : line;
}

function statusBadgeTone(status?: string): "neutral" | "success" | "warning" | "danger" {
  if (!status) return "neutral";
  if (["delivered", "confirmed", "resolved", "matched"].includes(status)) return "success";
  if (["draft", "proposed", "open", "invoice_review"].includes(status)) return "warning";
  if (["discarded", "dismissed", "dispute", "failed"].includes(status)) return "danger";
  return "neutral";
}

function orbToneFor(status?: string, kind?: string): string {
  if (kind === "dispute" || ["discarded", "dismissed", "failed"].includes(status ?? "")) return " is-rose";
  if (["draft", "proposed", "open", "invoice_review"].includes(status ?? "")) return " is-amber";
  if (["matched"].includes(status ?? "")) return " is-violet";
  return "";
}

type KpiDef = {
  key: string;
  label: string;
  sub: string;
  tone: "is-highlight" | "is-violet" | "is-warn" | "is-rose";
  icon: typeof Clock;
  value: number;
};

function buildKpis(tab: Exclude<TabKey, "policy">, rows: Entry[]): KpiDef[] {
  if (tab === "queue") {
    return [
      {key: "all", label: "Total drafts", sub: "On this page", tone: "is-highlight", icon: Clock, value: rows.length},
      {key: "draft", label: "Awaiting approval", sub: "Ready for review", tone: "is-violet", icon: AlertTriangle, value: rows.filter(r => r.status === "draft").length},
      {key: "delivered", label: "Delivered", sub: "Sent to buyer portal", tone: "is-warn", icon: Send, value: rows.filter(r => r.status === "delivered").length},
      {key: "discarded", label: "Not delivered", sub: "Discarded drafts", tone: "is-rose", icon: XCircle, value: rows.filter(r => r.status === "discarded").length},
    ];
  }
  if (tab === "promises") {
    return [
      {key: "all", label: "Total promises", sub: "On this page", tone: "is-highlight", icon: CalendarCheck2, value: rows.length},
      {key: "confirmed", label: "Confirmed", sub: "Committed dates", tone: "is-violet", icon: CheckCircle2, value: rows.filter(r => r.status === "confirmed").length},
      {key: "proposed", label: "Needs review", sub: "Proposed promises", tone: "is-warn", icon: Clock, value: rows.filter(r => r.status === "proposed").length},
      {key: "dismissed", label: "Dismissed", sub: "Closed without commit", tone: "is-rose", icon: XCircle, value: rows.filter(r => r.status === "dismissed").length},
    ];
  }
  if (tab === "cases") {
    return [
      {key: "all", label: "Total cases", sub: "On this page", tone: "is-highlight", icon: FolderKanban, value: rows.length},
      {key: "open", label: "Open cases", sub: "Awaiting resolution", tone: "is-violet", icon: AlertTriangle, value: rows.filter(r => r.status === "open").length},
      {key: "resolved", label: "Resolved", sub: "Completed follow-ups", tone: "is-warn", icon: CheckCircle2, value: rows.filter(r => r.status === "resolved").length},
      {key: "dispute", label: "Disputes", sub: "In Dispute Centre", tone: "is-rose", icon: Scale, value: rows.filter(r => r.kind === "dispute").length},
    ];
  }
  if (tab === "incoming") {
    return [
      {key: "all", label: "Messages analysed", sub: "On this page", tone: "is-highlight", icon: ScanSearch, value: rows.length},
      {key: "matched", label: "Matched to invoice", sub: "Linked cleanly", tone: "is-violet", icon: CheckCircle2, value: rows.filter(r => r.context_status === "matched").length},
      {key: "pending", label: "Reply pending", sub: "Draft or review needed", tone: "is-warn", icon: Clock, value: rows.filter(r => r.response_status === "draft" || r.context_status === "invoice_review").length},
      {key: "delivered", label: "Replied", sub: "Response delivered", tone: "is-rose", icon: Send, value: rows.filter(r => r.response_status === "delivered").length},
    ];
  }
  const uniqueBuyers = new Set(rows.map(r => r.buyer_name || r.sender || r.id)).size;
  return [
    {key: "all", label: "Total delivered", sub: "On this page", tone: "is-highlight", icon: Send, value: rows.length},
    {key: "attachment", label: "With attachment", sub: "Includes invoice file", tone: "is-violet", icon: Paperclip, value: rows.filter(r => r.has_attachment).length},
    {key: "replied", label: "In reply to buyer", sub: "Linked buyer context", tone: "is-warn", icon: MessageSquare, value: rows.filter(r => !!r.buyer_message).length},
    {key: "buyers", label: "Buyers reached", sub: "Unique on page", tone: "is-rose", icon: Users, value: uniqueBuyers},
  ];
}

function matchesFilter(tab: Exclude<TabKey, "policy">, row: Entry, filterKey: string) {
  if (filterKey === "all" || filterKey === "buyers") return true;
  if (tab === "queue") return row.status === filterKey;
  if (tab === "promises") return row.status === filterKey;
  if (tab === "cases") return filterKey === "dispute" ? row.kind === "dispute" : row.status === filterKey;
  if (tab === "incoming") {
    if (filterKey === "matched") return row.context_status === "matched";
    if (filterKey === "pending") return row.response_status === "draft" || row.context_status === "invoice_review";
    if (filterKey === "delivered") return row.response_status === "delivered";
  }
  if (tab === "sandbox") {
    if (filterKey === "attachment") return !!row.has_attachment;
    if (filterKey === "replied") return !!row.buyer_message;
  }
  return true;
}

export function CollectionsAutomation({tab, active = true, approvalRevision = 0, editor, admin, alerts, scope}: {
  tab: TabKey; active?: boolean; approvalRevision?: number; editor: boolean; admin: boolean; alerts: PortalAlerts; scope: string;
}) {
  const {markSeen, sectionSoundEnabled, toggleSectionSound} = alerts;
  const [entriesByPage, setEntriesByPage] = useState<Record<string, {items: Entry[]; has_more: boolean}>>({});
  const [policy, setPolicy] = useState<Policy>();
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [revision, setRevision] = useState(0);
  const [search, setSearch] = useState("");
  const [filterKey, setFilterKey] = useState("all");
  const [caseId, setCaseId] = useState(() => {
    const anchor = window.location.hash.slice(1);
    return tab === "cases" && /^[\da-f-]{36}$/i.test(anchor) ? anchor : "";
  });
  const [expanded, setExpanded] = useState<Record<string, boolean>>(() => {
    const anchor = window.location.hash.slice(1);
    return tab === "cases" && /^[\da-f-]{36}$/i.test(anchor) ? {[anchor]: true} : {};
  });
  const [policyDraft, setPolicyDraft] = useState<Policy>();
  const [lastTab, setLastTab] = useState(tab);

  if (lastTab !== tab) {
    const anchor = window.location.hash.slice(1);
    const matchedCase = tab === "cases" && /^[\da-f-]{36}$/i.test(anchor) ? anchor : "";
    setLastTab(tab);
    setOffset(0);
    setSearch("");
    setFilterKey("all");
    setError("");
    setNotice("");
    setCaseId(matchedCase);
    setExpanded(matchedCase ? {[matchedCase]: true} : {});
  }

  const pageKey = `${tab}:${offset}` + (caseId ? `:${caseId}` : "");
  const cachedPage = entriesByPage[pageKey];
  const rows = cachedPage?.items ?? [];
  const more = cachedPage?.has_more ?? false;
  const loading = tab === "policy" ? !policy && !error : !cachedPage && !error;
  const activityVersion = offset === 0 ? alerts.version(tab) : "";
  const clock = useMessageClock();
  const reads = useMessageReads(`${scope}:collections`);

  useEffect(() => {
    if (!active) return;
    let isCurrent = true;
    setError("");
    const request = tab === "policy"
      ? api<Policy>(base + "/policy").then(result => {
        if (isCurrent) {setPolicy(result); setPolicyDraft(result);}
      })
      : api<{items: Entry[]; has_more: boolean}>(base + "/activity?mode=portal&section=" + tab + "&offset=" + offset +
          (caseId ? "&case_id=" + caseId : ""))
        .then(result => {
          if (isCurrent) setEntriesByPage(prev => ({...prev, [pageKey]: result}));
        });
    request.catch(err => {if (isCurrent) setError(String(err.message));});
    return () => {isCurrent = false;};
  }, [active, tab, offset, pageKey, revision, approvalRevision, activityVersion, caseId]);

  async function action(path: string, body?: unknown, method = "POST") {
    setBusy(true); setError(""); setNotice("");
    try {
      await api(base + path, method, body);
      setNotice("Saved.");
      setRevision(value => value + 1);
    } catch (err) {setError(err instanceof Error ? err.message : "Action failed");}
    finally {setBusy(false);}
  }

  const attachment = (path: string) => download(base + path).catch(err => setError(err.message));
  const toggleRow = (id: string, readKey: string) => {
    setExpanded(prev => {
      const next = !prev[id];
      if (next) reads.markOpened(readKey);
      return {...prev, [id]: next};
    });
  };

  const meta = tabMeta[tab];

  if (tab === "policy") {
    const activePolicy = policyDraft ?? policy;
    return <div key="policy" className="col-workspace col-tab-pane">
      <section className="wb-panel" aria-label="Reminder policy">
        <div className="wb-panel-head">
          <div>
            <span className="eyebrow">{meta.eyebrow}</span>
            <h2>{collectionSections[tab]}</h2>
            <p>{meta.description}</p>
          </div>
          <div className="actions">
            {activePolicy && <StatusBadge tone={activePolicy.enabled ? "success" : "neutral"}>
              {activePolicy.enabled ? "Reminders enabled" : "Disabled"}
            </StatusBadge>}
            <button type="button" className="secondary wb-btn-sm" onClick={() => setRevision(v => v + 1)}>
              <RefreshCw size={14}/> Refresh
            </button>
          </div>
        </div>

        <div className="wb-panel-body">
          {error && <p className="error" role="alert" style={{margin: 0}}>{error}</p>}
          {notice && <p role="status" className="ap-notice" style={{margin: 0}}>{notice}</p>}
          {loading && !activePolicy && <div className="wb-empty" role="status">Loading reminder policy…</div>}

          {activePolicy && <>
            <div className="col-policy-preview" aria-label="Schedule preview">
              <div className="col-policy-step">
                <span><SlidersHorizontal size={12} style={{verticalAlign: "middle", marginRight: ".3rem"}}/>Status</span>
                <strong>{activePolicy.enabled ? "Active on local calendar" : "Paused (no auto drafts)"}</strong>
              </div>
              <div className="col-policy-step">
                <span>First reminder</span>
                <strong>{activePolicy.first_after} {activePolicy.first_after === 1 ? "day" : "days"} overdue</strong>
              </div>
              <div className="col-policy-step">
                <span>Repeat cadence</span>
                <strong>Every {activePolicy.interval_days} {activePolicy.interval_days === 1 ? "day" : "days"}</strong>
              </div>
              <div className="col-policy-step">
                <span>7-day buyer cap</span>
                <strong>Max {activePolicy.contact_cap} {activePolicy.contact_cap === 1 ? "reminder" : "reminders"}</strong>
              </div>
            </div>

            <form key={revision} className="col-form-card" onSubmit={event => {
              event.preventDefault();
              const fields = new FormData(event.currentTarget);
              void action("/policy", {
                delivery_mode: "portal",
                enabled: fields.get("enabled") === "yes",
                first_after: Number(fields.get("first")),
                interval_days: Number(fields.get("interval")),
                contact_cap: Number(fields.get("cap")),
              }, "PUT");
            }}>
              <p style={{margin: 0, fontSize: ".85rem"}}>Each generated reminder remains a draft until approved by your team before delivery to the buyer.</p>
              <label>Scheduled reminders
                <select name="enabled" value={activePolicy.enabled ? "yes" : "no"} disabled={!admin}
                  onChange={e => setPolicyDraft(cur => cur && {...cur, enabled: e.target.value === "yes"})}>
                  <option value="no">Disabled</option>
                  <option value="yes">Enabled</option>
                </select>
              </label>
              <div className="form-grid">
                <label>Days overdue before first reminder
                  <input name="first" type="number" min={1} max={90} required value={activePolicy.first_after}
                    readOnly={!admin} onChange={e => setPolicyDraft(cur => cur && {...cur, first_after: Number(e.target.value) || 1})}/>
                </label>
                <label>Days between reminders
                  <input name="interval" type="number" min={1} max={90} required value={activePolicy.interval_days}
                    readOnly={!admin} onChange={e => setPolicyDraft(cur => cur && {...cur, interval_days: Number(e.target.value) || 1})}/>
                </label>
                <label>Maximum reminders per buyer in seven days
                  <input name="cap" type="number" min={1} max={5} required value={activePolicy.contact_cap}
                    readOnly={!admin} onChange={e => setPolicyDraft(cur => cur && {...cur, contact_cap: Number(e.target.value) || 1})}/>
                </label>
              </div>
              {admin && <div className="actions"><button disabled={busy}>Save reminder policy</button></div>}
            </form>
          </>}
        </div>
      </section>
    </div>;
  }

  const kpis = buildKpis(tab, rows);
  const query = search.trim().toLowerCase();
  const visible = rows.filter(row => {
    if (!matchesFilter(tab, row, filterKey)) return false;
    if (!query) return true;
    const haystack = [
      row.buyer_name, row.sender, row.subject, row.body, row.buyer_message,
      row.invoice_number, row.invoice_reference, row.kind, row.status, row.context_status,
    ].filter(Boolean).join(" ").toLowerCase();
    return haystack.includes(query);
  });

  const soundOn = sectionSoundEnabled?.(tab) ?? false;
  const toggleKpi = (key: string) => setFilterKey(cur => cur === key && key !== "all" ? "all" : key);

  return <div key={tab} className="col-workspace col-tab-pane">
    <div className="wb-kpis" role="group" aria-label={`${collectionSections[tab]} summary`}>
      {kpis.map(({key, label, sub, tone, icon: Icon, value}) => {
        const clickable = key !== "buyers";
        const content = <>
          <div className="wb-kpi-top">
            <span>{label}</span>
            <span className="wb-kpi-icon" aria-hidden="true"><Icon size={16}/></span>
          </div>
          <div className="wb-kpi-value">{loading && !rows.length ? "—" : value}</div>
          <div className="wb-kpi-sub"><span>{sub}</span></div>
        </>;
        return clickable ? <button key={`${tab}:${key}`} type="button" className={`wb-kpi ${tone}`}
          aria-pressed={filterKey === key} onClick={() => toggleKpi(key)}>{content}</button>
          : <div key={`${tab}:${key}`} className={`wb-kpi ${tone}`}>{content}</div>;
      })}
    </div>

    <section className="wb-panel" aria-label={collectionSections[tab]}>
      <div className="wb-panel-head">
        <div>
          <span className="eyebrow">{meta.eyebrow}</span>
          <h2>{collectionSections[tab]}</h2>
          <p>{meta.description}</p>
        </div>
        <div className="actions">
          {sectionSoundEnabled && toggleSectionSound && <button type="button" className="secondary wb-btn-sm"
            aria-pressed={soundOn} onClick={() => toggleSectionSound(tab)}>
            {soundOn ? <><BellOff size={14}/> Mute tab sound</> : <><BellRing size={14}/> Enable tab sound</>}
          </button>}
          {caseId && <button type="button" className="secondary wb-btn-sm" onClick={() => {
            window.history.replaceState(null, "", window.location.pathname + window.location.search);
            setCaseId("");
          }}>Show all cases</button>}
          <button type="button" className="secondary wb-btn-sm" onClick={() => {markSeen(tab); setRevision(v => v + 1);}}>
            <RefreshCw size={14}/> Refresh
          </button>
          {tab === "queue" && editor && <button type="button" className="wb-btn-sm" disabled={busy}
            onClick={() => void action("/schedule")}>
            <ScanLine size={14}/> Scan for due reminders
          </button>}
        </div>
      </div>

      <div className="wb-toolbar">
        <div className="wb-toolbar-left">
          <label className="wb-search" style={{margin: 0}}>
            <Search size={16} aria-hidden="true"/>
            <input aria-label={`Search ${collectionSections[tab]}`} placeholder="Search buyer, subject, or invoice…"
              value={search} onChange={e => setSearch(e.target.value)}/>
          </label>
        </div>
        <div className="wb-filter-pills" role="group" aria-label="Filter items">
          {kpis.filter(k => k.key !== "buyers").map(k => <button key={`${tab}:${k.key}`} type="button" className="wb-filter-pill"
            aria-pressed={filterKey === k.key} onClick={() => setFilterKey(k.key)}>
            {k.key === "all" ? "All" : k.label} ({k.value})
          </button>)}
        </div>
      </div>

      {error && <p className="error" role="alert" style={{margin: ".85rem 1.3rem 0"}}>{error}</p>}
      {notice && <p role="status" className="ap-notice" style={{margin: ".85rem 1.3rem 0"}}>{notice}</p>}
      {loading && <div className="wb-empty" role="status">Loading {collectionSections[tab].toLowerCase()}…</div>}

      {!loading && visible.length === 0 && <div className="wb-empty">
        <MessageSquare size={24} aria-hidden="true"/>
        <strong>{rows.length ? "No matching records" : meta.emptyTitle}</strong>
        <p>{rows.length ? "Try adjusting your search or filter pills." : meta.emptyBody}</p>
      </div>}

      {!loading && visible.length > 0 && <div className="wb-list">
        {visible.map(row => {
          const outgoing = tab === "queue" || tab === "sandbox";
          const party = (outgoing ? "To " : "From ") + (row.buyer_name || "buyer");
          const invoice = row.invoice_number ? `Invoice ${row.invoice_number}` : undefined;
          const subject = displaySubject(row.subject || (tab === "promises" ? "Payment promise" : row.kind?.replaceAll("_", " ") || "Buyer message"));
          const timestamp = row.delivered_at ?? row.created_at ?? row.received_at;
          const dateLabel = row.delivered_at ? "Delivered" : row.created_at && outgoing ? "Created" : "Received";
          const key = `${tab}:${row.id}`;
          const promisedAmount = row.amount_minor == null ? undefined
            : new Intl.NumberFormat("en-IN", {style: "currency", currency: row.currency || "INR"}).format(row.amount_minor / 100);
          const preview = row.source === "buyer_payment_request" && promisedAmount && row.promised_date
            ? `${promisedAmount} by ${row.promised_date}`
            : outgoing && row.buyer_message ? "Reply to: " + row.buyer_message : row.body ?? row.buyer_message;
          const statusLabel = row.status || row.context_status || "Delivered";
          const statusDisplay = statusLabel === "discarded" ? "Not delivered" : statusLabel.replaceAll("_", " ");
          const isNew = reads.isNew(key, timestamp);
          const isOpen = !!expanded[row.id] || caseId === row.id;
          const editableDraft = tab === "queue" && row.status === "draft" && editor;
          const orbClass = orbToneFor(statusLabel, row.kind);
          const RowIcon = tab === "promises" ? CalendarCheck2
            : tab === "cases" ? (row.kind === "dispute" ? Scale : FolderKanban)
              : tab === "incoming" ? ScanSearch
                : outgoing ? Send : MessageSquare;

          return <article className={"col-row" + (isOpen ? " is-open" : "") + (isNew ? " is-new" : "")} key={key}>
            <div className="col-row-summary" onClick={() => toggleRow(row.id, key)}>
              <span className={"col-orb" + orbClass} aria-hidden="true"><RowIcon size={17}/></span>

              <div className="col-main">
                <div className="col-title-line">
                  <button type="button" className="col-title-btn" aria-expanded={isOpen}
                    onClick={event => {event.stopPropagation(); toggleRow(row.id, key);}}>
                    {subject}
                  </button>
                  {isNew && <span className="col-new-pill">New</span>}
                </div>
                <div className="col-subline">
                  <strong>{party}</strong>
                  {invoice && <span className="col-tag">{invoice}</span>}
                  {row.source && <span>{sourceNames[row.source] ?? row.source}</span>}
                  {row.has_attachment && <span className="col-tag"><Paperclip size={11} style={{marginRight: ".2rem"}}/> Attachment</span>}
                </div>
              </div>

              <div className="col-preview-col">
                {preview && <p className="col-preview">{previewText(preview)}</p>}
                {timestamp && <time className="col-time" dateTime={new Date(timestamp * 1000).toISOString()}
                  title={new Date(timestamp * 1000).toLocaleString()}>
                  {shortRelative(timestamp, clock)}
                </time>}
              </div>

              <div className="col-actions" onClick={event => event.stopPropagation()}>
                <StatusBadge tone={statusBadgeTone(statusLabel)}>{statusDisplay}</StatusBadge>
                <button type="button" className="secondary wb-toggle-btn" aria-expanded={isOpen}
                  onClick={() => toggleRow(row.id, key)}>
                  {isOpen ? "Hide" : "Details"} <ChevronDown size={14} className="wb-chevron"/>
                </button>
              </div>
            </div>

            {isOpen && <div className="col-drawer">
              <section className="wb-ledger-card" aria-label={subject}>
                <div className="wb-ledger-head">
                  <div className="wb-ledger-title-group">
                    <h3>{party} · {subject}</h3>
                    <StatusBadge tone={statusBadgeTone(statusLabel)}>{statusDisplay}</StatusBadge>
                  </div>
                  <button type="button" className="secondary wb-btn-sm" onClick={() => toggleRow(row.id, key)}>
                    <X size={14}/> Close
                  </button>
                </div>

                <div className="wb-panel-body">
                  {row.extension?.used && tab === "incoming" && <p className="col-warning" role="status">
                    This invoice already received a due-date extension. Another short extension is unavailable.
                  </p>}

                  {row.reason && <p className="col-notice">{row.reason}</p>}

                  {row.buyer_message && (outgoing || tab === "promises" || tab === "cases") && <div>
                    <span className="col-section-label">{outgoing ? "Original buyer message" : "Buyer message"}</span>
                    <p className="col-msg-box">{row.buyer_message}</p>
                  </div>}

                  {row.body && !editableDraft && <div>
                    <span className="col-section-label">
                      {outgoing ? (row.status === "draft" ? "Draft message" : "Outgoing message") : "Buyer message"}
                    </span>
                    <p className="col-msg-box">{row.body}</p>
                  </div>}

                  {(timestamp || row.intents || row.source || tab === "promises") && <dl className="inv-calm-box">
                    {timestamp && <div><dt>{dateLabel}</dt><dd>{new Date(timestamp * 1000).toLocaleString()}</dd></div>}
                    {row.intents && <div><dt>Detected intent</dt><dd style={{textTransform: "capitalize"}}>{row.intents.join(", ").replaceAll("_", " ")}</dd></div>}
                    {row.source && <div><dt>Source</dt><dd>{sourceNames[row.source] ?? row.source}</dd></div>}
                    {tab === "promises" && <>
                      <div><dt>Promised amount</dt><dd>{promisedAmount ?? "Needs review"}</dd></div>
                      <div><dt>Promised payment date</dt><dd>{row.promised_date || "Needs review"}</dd></div>
                    </>}
                  </dl>}

                  {(row.external_id || row.thread_id) && <details className="col-ref-disclosure">
                    <summary>Message references</summary>
                    <dl className="inv-calm-box">
                      {row.external_id && <div><dt>Message ID</dt><dd>{row.external_id}</dd></div>}
                      {row.thread_id && <div><dt>Thread ID</dt><dd>{row.thread_id}</dd></div>}
                    </dl>
                  </details>}

                  {(row.document_id || row.has_attachment) && <div className="actions">
                    {row.document_id && <button type="button" className="secondary wb-btn-sm"
                      onClick={() => void attachment("/tasks/" + row.id + "/attachment")}>
                      <Download size={14}/> Review invoice attachment
                    </button>}
                    {row.has_attachment && <button type="button" className="secondary wb-btn-sm"
                      onClick={() => void attachment("/sandbox/" + row.id + "/attachment")}>
                      <Download size={14}/> Download delivered attachment
                    </button>}
                  </div>}

                  {editableDraft && <ReplyApprovalForm key={String(row.extension?.used)} row={row} busy={busy}
                    onDecision={payload => void action("/tasks/" + row.id + "/decision", payload)}/>}

                  {tab === "promises" && <>
                    {row.status === "proposed" && row.response_status === "draft" && <p style={{margin: 0, fontSize: ".85rem"}}>
                      Review this promise when you reply in{" "}
                      <a className="col-inline-link" href={workspaceHref("Collections", "queue")}>
                        Drafts &amp; reminders <ArrowRight size={13}/>
                      </a>
                    </p>}
                    {editor && row.status === "proposed" && row.response_status !== "draft" && <form className="col-form-card"
                      onSubmit={event => {
                        event.preventDefault();
                        const fields = new FormData(event.currentTarget);
                        void action("/promises/" + row.id + "/decision", {
                          decision: "confirm",
                          promised_date: row.promised_date || fields.get("date"),
                          amount_minor: row.amount_minor ?? Math.round(Number(fields.get("amount")) * 100),
                        });
                      }}>
                      <p style={{margin: 0, fontSize: ".84rem"}}>{row.promised_date && row.amount_minor != null
                        ? "Date and amount extracted from the buyer's message. Review and confirm."
                        : "Ask the buyer to clarify the missing date or amount, or enter it if you already have it."}</p>
                      <div className="form-grid">
                        {!row.promised_date && <label>Payment date<input name="date" type="date" required/></label>}
                        {row.amount_minor == null && <label>Amount in {row.currency}<input name="amount" type="number" min="0.01" step="0.01" required/></label>}
                      </div>
                      <div className="actions">
                        <button disabled={busy} className="wb-btn-sm">Confirm extracted promise</button>
                        <button type="button" className="secondary wb-btn-sm" disabled={busy}
                          onClick={() => void action("/promises/" + row.id + "/decision", {decision: "dismiss"})}>
                          Dismiss
                        </button>
                      </div>
                    </form>}
                  </>}

                  {tab === "cases" && (row.kind === "dispute"
                    ? <a className="col-inline-link" href={workspaceHref("Dispute Centre", "disputes")}>
                        Review in Dispute Centre <ArrowRight size={14}/>
                      </a>
                    : <div style={{display: "grid", gap: ".65rem"}}>
                        <p style={{margin: 0, fontSize: ".85rem"}}>
                          {row.payment_references?.length
                            ? "Matching bank references: " + row.payment_references.join(", ")
                            : "No matching bank reference recorded."}
                        </p>
                        {editor && row.status === "open" && <div>
                          <button disabled={busy} className="wb-btn-sm" onClick={() => void action("/cases/" + row.id + "/resolve")}>
                            Mark resolved after review
                          </button>
                        </div>}
                      </div>)}

                  {tab === "incoming" && row.response_status === "draft" && <p style={{margin: 0, fontSize: ".85rem"}}>
                    Reply needed.{" "}
                    <a className="col-inline-link" href={workspaceHref("Collections", "queue")}>
                      Open Drafts &amp; reminders <ArrowRight size={13}/>
                    </a>
                  </p>}

                  {tab === "incoming" && row.response_status === "delivered" && <div>
                    <StatusBadge tone="success">Reply sent</StatusBadge>
                  </div>}

                  {tab === "incoming" && editor && !row.response_status && !row.reviewed_at && row.context_status !== "dismissed"
                    && (row.context_status !== "matched" || row.intents?.includes("unknown")) && <InvoiceContextForm row={row}
                    busy={busy} onDecision={payload => void action("/communications/" + row.id + "/review", payload)}/>}
                </div>
              </section>
            </div>}
          </article>;
        })}
      </div>}

      {(offset > 0 || more) && <div className="wb-panel-footer">
        <span>Page {offset / 25 + 1}</span>
        <div className="actions">
          <button type="button" className="secondary wb-btn-sm" disabled={!offset} onClick={() => setOffset(offset - 25)}>Previous</button>
          <button type="button" className="secondary wb-btn-sm" disabled={!more} onClick={() => setOffset(offset + 25)}>Next</button>
        </div>
      </div>}
    </section>
  </div>;
}

function InvoiceContextForm({row, busy, onDecision}: {row: Entry; busy: boolean; onDecision: (payload: object) => void}) {
  return <form className="col-form-card" onSubmit={event => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    onDecision({decision: "match", invoice_reference: fields.get("invoice"), response: fields.get("response")});
  }}>
    <label>Invoice number belonging to this buyer<input name="invoice" required defaultValue={row.invoice_reference}/></label>
    {row.source === "portal" && <label>Reply<textarea name="response" required maxLength={12000} rows={4}/></label>}
    <div className="actions">
      <button disabled={busy} className="wb-btn-sm">{row.source === "portal" ? "Verify invoice & send reply" : "Review & prepare response"}</button>
      <button type="button" className="secondary wb-btn-sm" disabled={busy}
        onClick={() => onDecision({decision: "dismiss"})}>Dismiss</button>
    </div>
  </form>;
}

function ReplyApprovalForm({row, busy, onDecision}: {
  row: Entry; busy: boolean; onDecision: (payload: object) => void;
}) {
  const [dueDate, setDueDate] = useState(row.extension?.suggested_due ?? "");
  const repeat = row.extension?.used ?? false;
  const response = repeat
    ? `Invoice ${row.invoice_number} has already received an extension. Please plan to pay by ${row.extension?.current_due}.`
    : row.body;
  return <form className="col-form-card" onSubmit={event => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const record = fields.has("record-promise");
    onDecision({version: row.version, decision: "approve", subject: fields.get("subject"), body: fields.get("body"),
      new_due_date: repeat ? null : dueDate || null, promise_date: record ? fields.get("promise-date") || null : null,
      promise_amount_minor: record ? Math.round(Number(fields.get("promise-amount")) * 100) : null});
  }}>
    {repeat && <p className="col-warning" role="alert">
      This invoice already received a due-date extension. Another short extension is unavailable.
    </p>}
    <label>Subject<input name="subject" required maxLength={180} defaultValue={row.subject}/></label>
    <label>Response<textarea name="body" required maxLength={12000} rows={5} defaultValue={response}
      placeholder="Write a reply to the buyer"/></label>
    {row.extension && <fieldset>
      <legend>Invoice due date</legend>
      <p style={{margin: 0, fontSize: ".83rem"}}>Current due date: {row.extension.current_due ?? "Not set"}</p>
      {!repeat && <>
        <label>New due date (optional)<input type="date" value={dueDate}
          onChange={event => setDueDate(event.target.value)}/></label>
        <small>The due date updates in both portals when you send the approval.</small>
      </>}
    </fieldset>}
    {row.promise_proposal && <fieldset>
      <legend>Payment promise</legend>
      <label className="invoice-checkbox"><input name="record-promise" type="checkbox"/> Record this promise when sending the reply</label>
      <div className="form-grid">
        <label>Payment date<input type="date" name="promise-date" defaultValue={row.promise_proposal.date ?? ""}/></label>
        <label>Amount in {row.currency}<input type="number" name="promise-amount" min="0.01" step="0.01"
          defaultValue={row.promise_proposal.amount_minor == null ? "" : row.promise_proposal.amount_minor / 100}/></label>
      </div>
    </fieldset>}
    <div className="actions">
      <button disabled={busy}>{repeat ? "Send reply" : dueDate ? "Approve extension & send reply" : "Approve & send to buyer"}</button>
      <button type="button" className="secondary" disabled={busy} onClick={() => onDecision({
        version: row.version, decision: "discard", subject: row.subject, body: row.body,
      })}>Discard draft</button>
    </div>
  </form>;
}

export function CollectionsApprovalOverlay({version, onDecision, paused}: {
  version: string; onDecision: () => void; paused: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const deferred = useRef(new Set<string>());
  const [row, setRow] = useState<Entry>();
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const pending = (section: string) => api<{items: Entry[]}>(base + "/activity?mode=portal&pending=true&section=" + section);
    Promise.all([pending("queue"), pending("incoming")])
      .then(([drafts, incoming]) => {
        const items = [...drafts.items, ...incoming.items].sort((a, b) =>
          (b.received_at ?? b.created_at ?? 0) - (a.received_at ?? a.created_at ?? 0));
        if (active) setRow(current => {
          const stillPending = current && items.find(item => item.id === current.id);
          return stillPending || items.find(item => !deferred.current.has(item.id));
        });
      }).catch(() => { /* The next notification poll can refresh the pending draft. */ });
    return () => {active = false;};
  }, [version, revision]);
  useEffect(() => {
    const element = dialog.current;
    if (!row || !element) return;
    if (paused && element.open) element.close();
    if (!paused && !element.open) element.showModal();
  }, [row?.id, paused]);
  function later() {
    if (!row) return;
    deferred.current.add(row.id);
    setError("");
    setRow(undefined);
  }
  async function decide(payload: object) {
    if (!row) return;
    setBusy(true);
    setError("");
    try {
      const path = row.context_status === "invoice_review" ? `/communications/${row.id}/review` : `/tasks/${row.id}/decision`;
      await api(base + path, "POST", payload);
      later();
      onDecision();
      setRevision(value => value + 1);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save the decision.");
    } finally {setBusy(false);}
  }
  if (!row) return null;
  return <dialog ref={dialog} className="collections-approval-dialog card" aria-labelledby="collection-approval-title"
    onCancel={event => {event.preventDefault(); if (!busy) later();}}>
    <div className="collections-section-bar">
      <div><span className="eyebrow">Buyer reply awaiting approval</span>
        <h2 id="collection-approval-title">{row.buyer_name ?? "Buyer"}{row.invoice_number ? ` · Invoice ${row.invoice_number}` : ""}</h2>
      </div>
      <button type="button" className="secondary" disabled={busy} onClick={later}>Review later</button>
    </div>
    {(row.buyer_message || row.context_status) && <p className="request-message">{row.buyer_message ?? row.body}</p>}
    {row.document_id && <button type="button" className="secondary" onClick={() =>
      download(base + "/tasks/" + row.id + "/attachment").catch(failure => setError(failure.message))}>
      Review invoice attachment
    </button>}
    {error && <p className="error" role="alert">{error}</p>}
    {row.context_status === "invoice_review"
      ? <InvoiceContextForm key={row.id} row={row} busy={busy} onDecision={payload => void decide(payload)}/>
      : <ReplyApprovalForm key={`${row.id}:${row.extension?.used}`} row={row} busy={busy} onDecision={payload => void decide(payload)}/>}
  </dialog>;
}
