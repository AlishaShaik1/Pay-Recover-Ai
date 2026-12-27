import { useEffect, useState } from "react";
import { ChevronDown } from "lucide-react";
import "./message-rows.css";

const relativeTime = new Intl.RelativeTimeFormat("en", {numeric: "always"});
const olderDate = new Intl.DateTimeFormat(undefined, {dateStyle: "medium"});
const DAY = 24 * 60 * 60;

const currentSecond = () => Math.floor(Date.now() / 1000);

export function useMessageClock() {
  const [now, setNow] = useState(currentSecond);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(currentSecond()), 10000);
    const sync = () => setNow(currentSecond());
    window.addEventListener("focus", sync);
    return () => {window.clearInterval(timer); window.removeEventListener("focus", sync);};
  }, []);
  return now;
}

type ReadState = {since: number; opened: Record<string, true>};

function loadReadState(key: string): ReadState {
  try {
    const stored = localStorage.getItem(key);
    if (stored) return JSON.parse(stored);
  } catch { /* Continue with in-memory state. */ }
  return {since: currentSecond() - DAY, opened: {}};
}

export function useMessageReads(scope: string) {
  const key = "payrecover:opened-messages:" + scope;
  const [state, setState] = useState(() => loadReadState(key));
  useEffect(() => {
    const initial = loadReadState(key);
    setState(initial);
    try {if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(initial));} catch { /* Optional persistence. */ }
    const sync = (event: StorageEvent) => {if (event.key === key) setState(loadReadState(key));};
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [key]);
  function markOpened(id: string) {
    if (state.opened[id]) return;
    const existing = loadReadState(key);
    const next = {since: state.since, opened: {...existing.opened, ...state.opened, [id]: true as const}};
    setState(next);
    try {localStorage.setItem(key, JSON.stringify(next));} catch { /* Keep the in-memory state. */ }
  }
  return {isNew: (id: string, timestamp?: number) => !!timestamp && timestamp >= state.since && !state.opened[id], markOpened};
}

export function displaySubject(subject: string) {
  return subject.replace(/^(?:\s*re\s*:\s*){2,}/i, "Re: ").trim();
}

function previewText(body?: string) {
  const line = body?.replace(/^\s*(?:hello|hi)[,!]?\s*\n/i, "").replace(/\s+/g, " ").trim() || "";
  return line.length > 160 ? line.slice(0, 157).trimEnd() + "…" : line;
}

function timeText(timestamp: number, now: number) {
  const age = Math.max(0, now - timestamp);
  if (age < 60) return "Just now";
  if (age < 3600) return relativeTime.format(-Math.floor(age / 60), "minute");
  if (age < DAY) return relativeTime.format(-Math.floor(age / 3600), "hour");
  if (age < 7 * DAY) return relativeTime.format(-Math.floor(age / DAY), "day");
  return olderDate.format(timestamp * 1000);
}

export function MessageRow({party, subject, body, timestamp, now, isNew = false, context, status, disclosure = false}: {
  party: string; subject: string; body?: string; timestamp?: number; now: number;
  isNew?: boolean; context?: string; status?: string; disclosure?: boolean;
}) {
  const preview = previewText(body);
  const date = timestamp ? new Date(timestamp * 1000) : undefined;
  return <span className={"message-row" + (isNew ? " message-row-new" : "")}>
    <span className="message-party" title={party}>{party}</span>
    <span className="message-summary">
      <span className="message-subject" title={displaySubject(subject)}>{displaySubject(subject)}</span>
      {preview && <span className="message-preview">{preview}</span>}
      {context && <span className="message-context">{context}</span>}
    </span>
    <span className="message-row-meta">
      <span className="message-open-label">Open</span>
      {isNew && <span className="message-new-badge">New</span>}
      {date && <time dateTime={date.toISOString()} title={date.toLocaleString()}>{timeText(timestamp!, now)}</time>}
      {status && <span className="message-row-status">{status.replaceAll("_", " ")}</span>}
      {disclosure && <ChevronDown className="message-disclosure" size={16} aria-hidden="true"/>}
    </span>
  </span>;
}
