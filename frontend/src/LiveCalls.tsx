import { useEffect, useRef, useState, type FormEvent } from "react";
import { MessageSquare, PhoneCall, RefreshCw } from "lucide-react";
import { api } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { PageHero, StatusBadge } from "./SupplierUI";
import "./voice.css";

type CallState = {id: string; status: string; outcome: string | null; provider_execution_id?: string | null};
type Preview = {buyer: string; phone: string | null; reason: string | null; active: CallState | null};
type LiveCall = CallState & {
  scenario?: string | null; invoice_number: string; buyer: string; dialed_phone: string; created_at: number;
  finished_at?: number; job_status?: string; case_id?: string; phone?: string; callback_done_at?: number;
  summary?: {intents: string[]; amount_minor: number | null; promised_date: string | null; currency: string};
  transcript: {speaker: "caller" | "assistant" | "transcript"; text: string}[];
};
const actions = "/voice/live";
const activeStates = ["submitting", "queued", "ringing", "connected", "finalizing", "uncertain"];
const readable = (value: string) => value.replaceAll("_", " ");
const callOutcomeMessages: Record<string, string> = {
  busy: "The carrier reported a busy signal.",
  no_answer: "The recipient did not answer.",
  failed: "The provider could not connect this call. Check the attempt in Sarvam Monitor.",
  "Sarvam HTTP 401": "Sarvam rejected the workspace API key.",
  "Sarvam HTTP 403": "The key does not have access to this Sarvam workspace or agent.",
  "Sarvam HTTP 402": "Sarvam credits are unavailable. Check Billing in Sarvam.",
  "Sarvam HTTP 422": "Sarvam rejected the call setup. Check the agent version, connection ID and outbound phone number.",
  "Sarvam HTTP 429": "Sarvam’s rate or concurrency limit was reached.",
  provider_acceptance_unverified: "Call acceptance could not be verified. Check the provider before trying again.",
  provider_result_pending: "The provider result is still unavailable.",
  bolna_carrier_busy: "The carrier reported a busy signal. The call did not connect.",
  bolna_recipient_rejected: "Bolna reported that the recipient’s line rejected the call before it connected.",
  bolna_caller_rejected: "Bolna rejected the caller number. Use Bolna’s default caller or a number linked for outbound calls.",
  bolna_recipient_unverified: "Bolna requires this recipient to verify their number before a trial call.",
  "Bolna HTTP 400": "Bolna rejected the request before dialing (HTTP 400). Check the caller number and recipient verification in Bolna.",
};
const callOutcomeText = (outcome: string) => callOutcomeMessages[outcome] ?? readable(outcome);
const errorText = (error: unknown) => error instanceof Error ? error.message : "Could not complete the call request.";

export function CallBuyerPanel({invoice, onClose, onHistory}: {
  invoice: {id: string; number: string}; onClose: () => void; onHistory: () => void;
}) {
  const [key] = useState(() => crypto.randomUUID());
  const [preview, setPreview] = useState<Preview>();
  const [result, setResult] = useState<CallState>();
  const [authorized, setAuthorized] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const panel = useRef<HTMLElement>(null);
  const path = `${actions}/invoices/${invoice.id}`;
  useEffect(() => {
    let mounted = true;
    panel.current?.focus();
    api<Preview>(path).then(data => {if (mounted) setPreview(data);})
      .catch(reason => {if (mounted) setError(errorText(reason));});
    return () => {mounted = false;};
  }, [path]);
  async function dial(event: FormEvent) {
    event.preventDefault();
    if (!preview?.phone || !authorized || busy) return;
    setBusy(true); setError("");
    try {
      setResult(await api<CallState>(path, "POST", {phone: preview.phone, authorized, request_id: key}));
    } catch (reason) {setError(errorText(reason));}
    finally {setBusy(false);}
  }
  const shownCall = result ?? preview?.active;
  return <section className="card" ref={panel} tabIndex={-1} aria-labelledby="call-buyer-heading">
    <div className="section-heading"><div><h2 id="call-buyer-heading">Call buyer for invoice {invoice.number}</h2>
      {preview && <p>{preview.buyer}{preview.phone && " · " + preview.phone}</p>}</div>
      <button type="button" className="secondary" onClick={onClose} disabled={busy}>Close</button>
    </div>
    {error && <p role="alert" className="error">{error}</p>}
    {!preview && !error && <p>Checking call eligibility…</p>}
    {preview?.reason && <p>{preview.reason}</p>}
    {shownCall && <div className="actions">
      <p role="status" className="voice-call-status">Call {readable(shownCall.status)}
        {shownCall.outcome && " · " + callOutcomeText(shownCall.outcome)}</p>
      <button type="button" className="secondary" onClick={onHistory}>Open call history</button>
    </div>}
    {preview && !preview.reason && !shownCall && <form onSubmit={dial}>
      <p>PayRecover will place a live call and save its transcript for admin review.</p>
      <label className="voice-consent"><input type="checkbox" checked={authorized}
        onChange={event => setAuthorized(event.target.checked)}/> I’m authorized to call this number and save a transcript.</label>
      <button disabled={busy || !authorized}><PhoneCall size={16}/> {busy ? "Requesting call…" : "Call buyer now"}</button>
    </form>}
  </section>;
}

export function VoiceCentre({admin, openCases, openInvoices, openPromises}: {
  admin: boolean; openCases: (id: string) => void; openInvoices: () => void; openPromises: () => void;
}) {
  const [section, setSection] = useState<"buyer" | "live">("buyer");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<{items: LiveCall[]; has_more: boolean}>();
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [recovering, setRecovering] = useState("");
  useEffect(() => {
    if (!admin) return;
    let mounted = true;
    let timer: number;
    async function poll() {
      try {
        const result = await api<NonNullable<typeof page>>("/voice/sessions?filter=" + section + "&offset=" + offset);
        if (!mounted) return;
        setPage(result); setError("");
        if (result.items.some(call => activeStates.includes(call.status) || call.job_status === "queued")) {
          timer = window.setTimeout(poll, 5000);
        }
      } catch (reason) {if (mounted) setError(errorText(reason));}
    }
    void poll();
    return () => {mounted = false; window.clearTimeout(timer);};
  }, [admin, offset, refresh, section]);
  async function recover(event: FormEvent<HTMLFormElement>, call: LiveCall) {
    event.preventDefault();
    setRecovering(call.id); setError("");
    try {
      await api(`${actions}/calls/${call.id}/recover`, "POST", {
        execution_id: new FormData(event.currentTarget).get("execution"),
      });
      setRefresh(value => value + 1);
    } catch (reason) {setError(errorText(reason));}
    finally {setRecovering("");}
  }
  return <>
    <PageHero eyebrow="COLLECTIONS" title="Voice Centre" description="Review buyer follow-ups, callback requests and call history.">
      {admin && <button className="secondary" onClick={openInvoices}>Open invoices</button>}
    </PageHero>
    {!admin ? <p>Live call history is available to workspace owners and administrators.</p> : <>
      <div className="ws-command-bar" style={{marginBottom: "1rem"}}>
        <div className="ws-mode-switch" role="group" aria-label="Voice Centre sections">
          {(["buyer", "live"] as const).map(tab => <button key={tab} type="button" aria-pressed={section === tab}
            onClick={() => {
              if (section !== tab) {setPage(undefined); setError(""); setOffset(0); setSection(tab);}
            }}>
            {tab === "buyer" ? <MessageSquare size={15} aria-hidden="true"/> : <PhoneCall size={15} aria-hidden="true"/>}
            <span>{tab === "buyer" ? "Buyer follow-ups" : "Live calls"}</span>
          </button>)}
        </div>
        <div className="ws-command-right">
          <button type="button" className="secondary ws-btn-sm" onClick={() => setRefresh(value => value + 1)}>
            <RefreshCw size={14}/> Refresh
          </button>
        </div>
      </div>
      <section className="card"><div className="section-heading">
        <h2>{section === "buyer" ? "Shared buyer conversations" : "Live call history"}</h2>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      {!page && !error && <p>Loading calls…</p>}
      {page?.items.length === 0 && <p>{section === "buyer" ? "No buyer follow-ups have been shared." : "No live calls recorded."}</p>}
      {page?.items.map(call => <details key={call.id} className="voice-call">
        <summary><strong>{call.buyer} · {call.invoice_number}</strong>
          <span>{new Date(call.created_at * 1000).toLocaleString()}</span>
          <StatusBadge tone={call.status === "failed" ? "danger" : call.status === "completed" ? "success" : "neutral"}>
            {readable(call.status)}
          </StatusBadge></summary>
        <div className="voice-call-body">
          {section === "live" && <p>{call.dialed_phone}{call.outcome && " · " + callOutcomeText(call.outcome)}</p>}
          {section === "buyer" && call.summary?.intents.includes("callback") &&
            <div><p>{call.phone ?? "No callback number saved."}</p>{call.callback_done_at ? <strong>Callback completed</strong> :
              <button disabled={!!recovering} onClick={async () => {
                setRecovering(call.id);
                try {await api("/voice/sessions/" + call.id + "/callback-done", "POST"); setRefresh(v => v + 1);}
                catch (e) {setError(errorText(e));} finally {setRecovering("");}
              }}>Mark callback completed</button>}</div>}
          {call.provider_execution_id && <p>Provider reference <code>{call.provider_execution_id}</code></p>}
          {call.scenario === "sarvam" && call.status === "uncertain" && !call.provider_execution_id &&
            <form onSubmit={event => void recover(event, call)}>
              <label>Sarvam attempt ID<input name="execution" required placeholder="Attempt ID from Sarvam Monitor"/></label>
              <button type="submit" disabled={!!recovering}>Verify attempt</button>
            </form>}
          {call.job_status && <p>Collections follow-up · {readable(call.job_status)}</p>}
          {call.summary?.intents.length ? <div className="voice-summary">
            <h3>Detected follow-up</h3><p>{call.summary.intents.map(readable).join(" · ")}</p>
            {call.summary.intents.includes("promise") && <>
              <p>{call.summary.amount_minor == null ? "Amount needs review" :
                invoiceMoney(String(call.summary.amount_minor / 100), call.summary.currency)}
                {" · "}{call.summary.promised_date ?? "Date needs review"}</p>
              {call.job_status === "succeeded" &&
                <button type="button" className="secondary" onClick={openPromises}>Open promises to pay</button>}
            </>}
            {call.case_id && <button type="button" className="secondary" onClick={() => openCases(call.case_id!)}>Open collection case</button>}
          </div> : null}
          {call.transcript.length > 0 ? <ol className="voice-transcript" aria-label="Call transcript">
            {call.transcript.map((turn, index) => <li key={index} className={turn.speaker}>
              <strong>{{assistant: "AI assistant", caller: "Buyer", transcript: "Transcript"}[turn.speaker]}</strong>
              <p>{turn.text}</p>
            </li>)}
          </ol> : <p>{activeStates.includes(call.status) ? "The transcript appears after the provider publishes the call result." : "No transcript was returned."}</p>}
        </div>
      </details>)}
      {(offset > 0 || page?.has_more) && <div className="actions">
        <button type="button" className="secondary" disabled={!offset} onClick={() => setOffset(offset - 25)}>Previous</button>
        <button type="button" className="secondary" disabled={!page?.has_more} onClick={() => setOffset(offset + 25)}>Next</button>
      </div>}
      </section>
    </>}
  </>;
}
