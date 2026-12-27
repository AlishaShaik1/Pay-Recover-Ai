import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, CircleCheck, Clock, FileText, Mic, MicOff, Send, Share2, ShieldCheck, Sparkles } from "lucide-react";
import { api } from "./api/client";

type Page = {items: {id: string; number: string}[]; has_more: boolean; speech_available: boolean};
type Session = {id: string; invoice_number: string; version: number; status: string; outcome: string | null; audio_consent: boolean;
  transcript: {speaker: string; text: string}[]; audio_wav?: string; speech_error?: string};

export function BuyerAttendant({buyerId}: {buyerId: string}) {
  const base = "/voice/buyer/" + buyerId;
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page>();
  const [invoice, setInvoice] = useState("");
  const [session, setSession] = useState<Session>();
  const [consent, setConsent] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const player = useRef<HTMLAudioElement | null>(null);
  const chatEnd = useRef<HTMLDivElement | null>(null);
  const mounted = useRef(false);
  const fail = (e: unknown) => setNotice(e instanceof Error ? e.message : "Request failed.");
  useEffect(() => {
    mounted.current = true;
    const saved = sessionStorage.getItem(base);
    if (saved) void api<Session>(base + "/" + saved).then(s => {
      if (mounted.current && s.status === "active") setSession(s);
    }).catch(() => {});
    return () => {
      mounted.current = false;
      player.current?.pause();
      if (recorder.current) {
        recorder.current.onstop = null;
        recorder.current.stream.getTracks().forEach(track => track.stop());
      }
    };
  }, [base]);
  useEffect(() => {
    let current = true;
    setPage(undefined); setInvoice("");
    void api<Page>(base + "/invoices?offset=" + offset).then(p => {
      if (current) {setPage(p); setInvoice(p.items[0]?.id ?? "");}
    }).catch(e => {if (current) fail(e);});
    return () => {current = false;};
  }, [base, offset]);
  useEffect(() => {
    if (session?.transcript.length) chatEnd.current?.scrollIntoView({behavior: "smooth", block: "end"});
  }, [session?.transcript.length]);
  async function submit(path: string, body: unknown, headers?: HeadersInit) {
    setBusy(true); setNotice("");
    try {
      const s = await api<Session>(path, "POST", body, headers);
      if (!mounted.current) return;
      setSession(s); setMessage("");
      if (s.status === "active") sessionStorage.setItem(base, s.id);
      else sessionStorage.removeItem(base);
      if (s.speech_error) setNotice(s.speech_error);
      player.current?.pause();
      if (s.audio_wav) {
        player.current = new Audio("data:audio/wav;base64," + s.audio_wav);
        await player.current.play().catch(() => setNotice("Your reply is available in the transcript."));
      }
    } catch (e) {if (mounted.current) fail(e);}
    finally {if (mounted.current) setBusy(false);}
  }
  const path = base + "/" + session?.id;
  async function record() {
    if (!session) return;
    setBusy(true); setNotice(""); player.current?.pause();
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio: true});
      if (!mounted.current) {stream.getTracks().forEach(t => t.stop()); return;}
      const type = ["audio/webm", "audio/mp4", "audio/ogg"].find(t => MediaRecorder.isTypeSupported(t));
      if (!type) throw new Error("Recording is unavailable in this browser. Type a message below.");
      const mic = new MediaRecorder(stream, {mimeType: type});
      const chunks: Blob[] = [];
      mic.ondataavailable = e => chunks.push(e.data);
      mic.onstop = () => {
        mic.stream.getTracks().forEach(t => t.stop());
        recorder.current = null; setRecording(false);
        void submit(path + "/audio?version=" + session.version, new Blob(chunks, {type}), {"Content-Type":type});
      };
      recorder.current = mic; mic.start(); setRecording(true);
      window.setTimeout(() => {if (mic.state === "recording") mic.stop();}, 20000);
    } catch (e) {stream?.getTracks().forEach(t => t.stop()); fail(e);}
    finally {if (mounted.current) setBusy(false);}
  }
  const active = session?.status === "active";
  return <section className="bmsg-assistant-shell" aria-label="Invoice assistant">
    <header className="bmsg-assistant-head">
      <div className="bmsg-assistant-brand">
        <span className="bmsg-assistant-orb" aria-hidden="true"><Sparkles size={20}/></span>
        <div>
          <h2>Invoice assistant</h2>
          <p>Ask about balances, due dates, or request a follow-up from your supplier.</p>
        </div>
      </div>
      <div style={{display: "flex", alignItems: "center", gap: ".5rem", flexWrap: "wrap"}}>
        {active && session && <span className="bmsg-chip is-mint"><FileText size={11}/> Invoice {session.invoice_number}</span>}
        <span className="bmsg-connection-pill" style={{display: "inline-flex"}}>
          <span className={"bmsg-status-dot " + (recording ? "is-recording" : active ? "" : "is-idle")}/>
          <span>{recording ? "Recording…" : active ? "Session active" : "Ready"}</span>
        </span>
      </div>
    </header>

    <div className="bmsg-assistant-body">
      {notice && <p className="bmsg-sent-banner" role="status" style={{background: "#fff5e5", borderColor: "#eccfa0", color: "#7f4e11"}}>{notice}</p>}

      {!active && <div className="bmsg-assistant-setup">
        <div>
          {session && <p className="bmsg-sent-banner" role="status">
            <CircleCheck size={16}/>
            <span>{session.outcome === "followup_requested" ? "Follow-up queued for your supplier." :
              session.outcome === "session_timeout" ? "Session expired." : "Session ended without a supplier follow-up."}</span>
          </p>}
          <label className="bmsg-field-label">
            <span>Choose a shared invoice</span>
            <select value={invoice} onChange={e => setInvoice(e.target.value)}>
              {page?.items.map(i => <option key={i.id} value={i.id}>Invoice {i.number}</option>)}
            </select>
          </label>
          {page && !page.items.length && <p style={{fontSize: ".86rem", color: "#557065"}}>No shared invoices on this page.</p>}
          {(offset > 0 || page?.has_more) && <div className="actions" style={{marginBottom: ".9rem"}}>
            {offset > 0 && <button type="button" className="secondary" onClick={() => setOffset(offset - 50)}>
              <ArrowLeft size={14}/> Previous invoices
            </button>}
            {page?.has_more && <button type="button" className="secondary" onClick={() => setOffset(offset + 50)}>
              More invoices <ArrowRight size={14}/>
            </button>}
          </div>}
          {page?.speech_available && typeof MediaRecorder !== "undefined" && <label className="bmsg-consent-card">
            <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)}/>
            <span>Allow Groq to transcribe my recordings and generate spoken replies.</span>
          </label>}
          <button type="button" className="bmsg-send-btn" disabled={!invoice || busy}
            onClick={() => submit(base, {invoice_id: invoice, audio_consent: consent})}>
            <Sparkles size={15}/> Start conversation
          </button>
        </div>

        <div className="bmsg-assistant-tips" role="note" aria-label="What the assistant can help with">
          <h3>Private until you choose to share</h3>
          <ul className="bmsg-tip-list">
            <li><FileText size={16}/><span>Check the latest balance and payment status for any shared invoice.</span></li>
            <li><Clock size={16}/><span>Confirm due dates before arranging a transfer or asking for extra time.</span></li>
            <li><ShieldCheck size={16}/><span>Nothing is sent to your supplier unless you tap <strong>Share with supplier and end</strong>.</span></li>
          </ul>
        </div>
      </div>}

      {active && session && <>
        <div className="bmsg-assistant-chat" aria-live="polite">
          {!session.transcript.length && <div className="bmsg-welcome" style={{padding: "1.5rem", background: "transparent"}}>
            <span className="bmsg-assistant-orb" aria-hidden="true"><Sparkles size={20}/></span>
            <h3>How can I help with Invoice {session.invoice_number}?</h3>
            <p>Ask about your balance, due date, or payment details below. Your conversation stays private unless you share it.</p>
          </div>}
          {session.transcript.map((t, i) => <article key={i}
            className={"bmsg-bubble-group" + (t.speaker === "caller" ? " is-you" : "")}>
            <span className={"bmsg-avatar is-sm " + (t.speaker === "caller" ? "is-you" : "is-supplier")} aria-hidden="true">
              {t.speaker === "caller" ? "You" : <Sparkles size={13}/>}
            </span>
            <div className="bmsg-bubble-wrap">
              <div className="bmsg-bubble-meta">
                <strong>{t.speaker === "caller" ? "You" : "Assistant"}</strong>
              </div>
              <div className="bmsg-bubble">{t.text}</div>
            </div>
          </article>)}
          <div ref={chatEnd}/>
        </div>

        <form className="bmsg-chat-form" onSubmit={e => {
          e.preventDefault();
          if (message.trim() && !busy && !recording) void submit(path + "/turn", {text: message.trim(), version: session.version});
        }}>
          <input value={message} maxLength={800} placeholder="Ask about your balance or due date…"
            aria-label="Your message" disabled={busy || recording} onChange={e => setMessage(e.target.value)}/>
          <button type="submit" className="bmsg-send-btn" disabled={busy || recording || !message.trim()}>
            <Send size={14}/> Send
          </button>
          {session.audio_consent && <button type="button"
            className={"secondary bmsg-mic-btn" + (recording ? " is-recording" : "")}
            disabled={busy} onClick={() => recording ? recorder.current?.stop() : void record()}>
            {recording ? <><MicOff size={15}/> Stop &amp; send</> : <><Mic size={15}/> Record</>}
          </button>}
        </form>

        <div className="bmsg-assistant-footer">
          <span className="bmsg-composer-hint">Choose whether to forward this conversation to your supplier when finished.</span>
          <div className="actions">
            <button type="button" className="bmsg-send-btn" disabled={busy || recording || !session.transcript.length}
              onClick={() => submit(path + "/end", {share: true})}>
              <Share2 size={14}/> Share with supplier and end
            </button>
            <button type="button" className="secondary" disabled={busy || recording}
              onClick={() => submit(path + "/end", {share: false})}>
              End privately
            </button>
          </div>
        </div>
      </>}
    </div>
  </section>;
}