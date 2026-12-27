import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ArrowLeft, ArrowRight, Calendar, CircleCheck, Clock, CreditCard, Mail, MessageSquare, RefreshCw, Send } from "lucide-react";
import { api } from "./api/client";
import { displaySubject, MessageRow, useMessageClock, useMessageReads } from "./MessageRow";

const kinds = {payment_update: "Payment update", extension_request: "Request more time", general: "General message"};
const kindMeta: Record<Kind, {label: string; hint: string; icon: typeof CreditCard; chipClass: string}> = {
  payment_update: {label: "Payment update", hint: "Confirm or schedule a payment", icon: CreditCard, chipClass: "is-mint"},
  extension_request: {label: "Request more time", hint: "Ask for a new due date", icon: Clock, chipClass: "is-amber"},
  general: {label: "General message", hint: "Questions or billing details", icon: MessageSquare, chipClass: ""},
};
type Kind = keyof typeof kinds;
type Update = {id: string; kind: Kind | "reply"; body: string; requested_date: string | null; created_at: number;
  buyer?: string; invoice_number?: string | null; subject?: string | null};
type Updates = {items: Update[]; has_more: boolean};
const fail = (error: unknown) => error instanceof Error ? error.message : "Could not load messages.";
const sentDateLabel = (stamp: number) =>
  new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"}).format(stamp * 1000);

export function BuyerUpdates({path, supplier, scope = path, activityVersion = "", onSent}: {
  path: string; supplier?: string; scope?: string; activityVersion?: string; onSent?: () => void;
}) {
  const [history, setHistory] = useState<Updates>();
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [kind, setKind] = useState<Kind>("payment_update");
  const [body, setBody] = useState("");
  const [requestedDate, setRequestedDate] = useState("");
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const clock = useMessageClock();
  const reads = useMessageReads(`${scope}:inbox`);
  const recentActivity = offset === 0 ? activityVersion : "";
  useEffect(() => {
    let active = true;
    setRefreshing(true);
    api<Updates>(path + "?offset=" + offset).then(result => {if (active) setHistory(result);})
      .catch(error => {if (active) setError(fail(error));})
      .finally(() => {if (active) setRefreshing(false);});
    return () => {active = false;};
  }, [path, offset, refresh, recentActivity]);
  async function submitMessage() {
    if (!body.trim() || busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api(path, "POST", {request_id: requestId, kind, body, requested_date: requestedDate || null});
      setBody(""); setRequestedDate(""); setRequestId(crypto.randomUUID());
      setOffset(0); setRefresh(value => value + 1);
      setNotice("Message sent to " + supplier + ".");
      onSent?.();
    } catch (error) {setError(fail(error));}
    finally {setBusy(false);}
  }
  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitMessage();
  }

  /* Redesigned 2-column compose + sent timeline view for the Buyer Portal */
  if (supplier) {
    return <div className="bmsg-compose-grid">
      <section className="bmsg-surface-card" aria-label={`Message ${supplier}`}>
        <div className="bmsg-card-head">
          <div>
            <h2>Message {supplier}</h2>
            <p>Send a payment update, request extra time, or ask a billing question.</p>
          </div>
        </div>
        {error && <p role="alert" className="error">{error}</p>}
        {notice && <p role="status" className="bmsg-sent-banner"><CircleCheck size={16}/> {notice}</p>}
        <form onSubmit={send}>
          <div className="bmsg-kind-grid" role="group" aria-label="Message type">
            {(Object.keys(kindMeta) as Kind[]).map(key => {
              const meta = kindMeta[key];
              const Icon = meta.icon;
              return <button key={key} type="button" className="bmsg-kind-card" disabled={busy}
                aria-pressed={kind === key} onClick={() => {setKind(key); setRequestedDate("");}}>
                <span className="bmsg-kind-icon"><Icon size={16}/></span>
                <strong>{meta.label}</strong>
                <small>{meta.hint}</small>
              </button>;
            })}
          </div>
          {kind !== "general" && <label className="bmsg-field-label">
            <span>{kind === "extension_request" ? "Requested new due date" : "Expected payment date"}</span>
            <input type="date" value={requestedDate} disabled={busy} onChange={event => setRequestedDate(event.target.value)}/>
          </label>}
          <div className="bmsg-field-label">
            <label htmlFor="buyer-update-message" style={{margin: 0}}>Message</label>
            <div className="bmsg-composer-box">
              <textarea id="buyer-update-message" rows={5} maxLength={6000} required value={body} disabled={busy}
                placeholder={kind === "extension_request"
                  ? "Include the invoice number and explain why you need more time…"
                  : "Include the invoice number or payment details if available…"}
                onChange={event => setBody(event.target.value)}
                onKeyDown={event => {
                  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
                    event.preventDefault();
                    void submitMessage();
                  }
                }}/>
              <div className="bmsg-composer-footer">
                <span className="bmsg-composer-hint">
                  <span><kbd>Ctrl</kbd> + <kbd>Enter</kbd> to send</span>
                  {body.length > 0 && <span>{body.length.toLocaleString()} / 6,000</span>}
                </span>
                <button type="submit" className="bmsg-send-btn" disabled={busy || !body.trim()}>
                  <Send size={14}/> {busy ? "Sending…" : "Send message"}
                </button>
              </div>
            </div>
          </div>
        </form>
      </section>

      <section className="bmsg-surface-card" aria-label="Sent updates">
        <div className="bmsg-card-head">
          <div>
            <div className="bmsg-list-title">
              <h2>Sent updates</h2>
              {history && <span className="bmsg-count-badge">{history.items.length}</span>}
            </div>
            <p>Your previous updates sent to {supplier}.</p>
          </div>
          <button type="button" className="bmsg-icon-btn" title="Refresh sent updates" aria-label="Refresh sent updates"
            disabled={refreshing} onClick={() => {setError(""); setRefresh(value => value + 1);}}>
            <RefreshCw size={15} className={refreshing ? "bmsg-spin" : undefined}/>
          </button>
        </div>
        {!history && !error && <div className="bmsg-skeleton-list" style={{padding: 0}}>
          <div className="bmsg-skeleton"/><div className="bmsg-skeleton"/>
        </div>}
        {history && !history.items.length && <div className="bmsg-list-empty">
          <span className="bmsg-welcome-icon" style={{width: "3.2rem", height: "3.2rem"}}><Mail size={22}/></span>
          <p>No messages sent yet. Use the form on the left to reach {supplier}.</p>
        </div>}
        {!!history?.items.length && <div className="bmsg-timeline">
          {history.items.map(item => {
            const label = item.subject ? displaySubject(item.subject) : item.kind === "reply" ? "Invoice reply" : kinds[item.kind];
            const chipClass = item.kind === "payment_update" ? "is-mint" : item.kind === "extension_request" ? "is-amber" : "";
            return <details className="bmsg-update-card" key={item.id}>
              <summary>
                <div className="bmsg-update-top">
                  <span className={"bmsg-chip " + chipClass}>
                    {item.kind === "reply" ? "Invoice reply" : kinds[item.kind]}
                  </span>
                  <span className="bmsg-row-time">{sentDateLabel(item.created_at)}</span>
                </div>
                <span className="bmsg-update-title">{label}</span>
                {item.requested_date && <span className="bmsg-chip" style={{width: "fit-content"}}>
                  <Calendar size={11}/> {item.kind === "extension_request" ? "Due" : "Pay"} · {item.requested_date}
                </span>}
                <span className="bmsg-update-preview">{item.body}</span>
              </summary>
              <div className="bmsg-update-body">{item.body}</div>
            </details>;
          })}
        </div>}
        {(offset > 0 || history?.has_more) && <div className="bmsg-pagination" style={{marginTop: ".85rem", borderRadius: ".75rem", border: "1px solid #dfeae3"}}>
          <button type="button" className="secondary" disabled={!offset || busy} onClick={() => setOffset(value => value - 25)}>
            <ArrowLeft size={14}/> Previous
          </button>
          <button type="button" className="secondary" disabled={!history?.has_more || busy} onClick={() => setOffset(value => value + 25)}>
            Next <ArrowRight size={14}/>
          </button>
        </div>}
      </section>
    </div>;
  }

  /* Supplier-side view preserved intact */
  return <section className="card">
    <div className="toolbar">
      <h2>Incoming buyer messages</h2>
      <button type="button" className="secondary" onClick={() => {setError(""); setRefresh(value => value + 1);}}>Refresh</button>
    </div>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {history?.items.length ? history.items.map(item => <details className="message-record" key={item.id} onToggle={event => {
      if (event.currentTarget.open) reads.markOpened(item.id);
    }}>
      <summary><MessageRow party={`From ${item.buyer || "buyer"}`}
        subject={item.subject || (item.kind === "reply" ? "Invoice reply" : kinds[item.kind])}
        context={item.invoice_number && !item.subject?.toLowerCase().includes(`invoice ${item.invoice_number}`.toLowerCase())
          ? `Invoice ${item.invoice_number}` : undefined}
        body={item.body} timestamp={item.created_at} now={clock} isNew={reads.isNew(item.id, item.created_at)} disclosure/></summary>
      <div className="message-record-body">
      {item.subject && <p><strong>{displaySubject(item.subject)}</strong></p>}
      {item.requested_date && <p>{item.kind === "extension_request" ? "Requested due date" : "Expected payment date"} · {item.requested_date}</p>}
      <pre>{item.body}</pre>
      </div>
    </details>) : <p>{history ? "No messages yet." : error ? "Messages unavailable." : "Loading messages…"}</p>}
    {(offset > 0 || history?.has_more) && <div className="actions">
      <button type="button" className="secondary" disabled={!offset || busy} onClick={() => setOffset(value => value - 25)}>Previous</button>
      <button type="button" className="secondary" disabled={!history?.has_more || busy} onClick={() => setOffset(value => value + 25)}>Next</button>
    </div>}
  </section>;
}