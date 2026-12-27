import { useCallback, useEffect, useRef, useState } from "react";
import { Volume2, VolumeX } from "lucide-react";
import { api } from "./api/client";

type Cursor = {at: number; count: number};
type Cursors = Record<string, Cursor>;
export type InvoiceApprovalNotice = {workflow_id: string; version: number; number: string; buyer_name: string};
export type BuyerNotice = {id: string; section: "payments" | "messages" | "documents"; title: string};
type Feed = {scope: string; sections: Cursors; collection_sounds?: Cursors; invoice_approvals?: InvoiceApprovalNotice[];
  buyer_notices?: BuyerNotice[]};
const noInvoiceApprovals: InvoiceApprovalNotice[] = [];
const noBuyerNotices: BuyerNotice[] = [];
export type PortalAlerts = {
  sectionSoundEnabled?: (section: string) => boolean; toggleSectionSound?: (section: string) => void;
  unread: Set<string>; markSeen: (...sections: string[]) => void; version: (section: string) => string;
};

function newer(value: Cursor, previous?: Cursor) {
  if (!previous) return value.at > 0;
  return value.at > previous.at || (value.at === previous.at && value.count > previous.count);
}

const preference = "payrecover:notification-sound";
const silentCollectionTabs = new Set(["queue", "promises", "cases", "incoming", "sandbox"]);
const tabPreference = "payrecover:collection-tab-sounds";
const readTabSounds = () => new Set((localStorage.getItem(tabPreference) ?? "").split(",").filter(Boolean));
const readKey = (scope: string) => "payrecover:seen:" + scope;

function readCursors(scope: string): Cursors {
  try { return JSON.parse(localStorage.getItem(readKey(scope)) || "{}"); }
  catch { return {}; }
}

export function usePortalNotifications(path?: string) {
  const [feed, setFeed] = useState<(Feed & {path: string})>();
  const [seen, setSeen] = useState<Cursors>({});
  const [sound, setSound] = useState(() => localStorage.getItem(preference) !== "off");
  const [tabSounds, setTabSounds] = useState(readTabSounds);
  const [soundReady, setSoundReady] = useState(false);
  const soundOn = useRef(sound);
  const context = useRef<AudioContext | undefined>(undefined);
  const pendingChime = useRef(false);
  const current = useRef<(Feed & {path: string}) | undefined>(undefined);
  const seenRef = useRef<Cursors>({});
  const pendingSeen = useRef(new Set<string>());

  const chime = useCallback(() => {
    const audio = context.current;
    if (!soundOn.current || !audio || audio.state !== "running") return false;
    for (const [frequency, delay] of [[660, 0], [880, .12]]) {
      const start = audio.currentTime + delay;
      const oscillator = audio.createOscillator();
      const volume = audio.createGain();
      oscillator.frequency.value = frequency;
      volume.gain.setValueAtTime(.001, start);
      volume.gain.exponentialRampToValueAtTime(.12, start + .025);
      volume.gain.exponentialRampToValueAtTime(.001, start + .18);
      oscillator.connect(volume).connect(audio.destination);
      oscillator.start(start);
      oscillator.stop(start + .19);
    }
    return true;
  }, []);

  const unlockSound = useCallback(() => {
    if (!soundOn.current) return;
    try {
      const audio = context.current ?? (context.current = new AudioContext());
      void audio.resume().then(() => {
        setSoundReady(true);
        if (pendingChime.current && chime()) pendingChime.current = false;
      }).catch(() => undefined);
    } catch { /* Dots remain available if audio is unavailable. */ }
  }, [chime]);

  useEffect(() => {
    window.addEventListener("click", unlockSound);
    window.addEventListener("keydown", unlockSound);
    return () => {
      window.removeEventListener("click", unlockSound);
      window.removeEventListener("keydown", unlockSound);
      void context.current?.close().catch(() => undefined);
      context.current = undefined;
    };
  }, [unlockSound]);

  const markSeen = useCallback((...sections: string[]) => {
    const snapshot = current.current;
    if (!path || snapshot?.path !== path) {
      sections.forEach(section => pendingSeen.current.add(section));
      return;
    }
    const next = {...seenRef.current, ...readCursors(snapshot.scope)};
    sections.forEach(section => {if (snapshot.sections[section]) next[section] = snapshot.sections[section];});
    seenRef.current = next;
    localStorage.setItem(readKey(snapshot.scope), JSON.stringify(next));
    setSeen(next);
  }, [path]);

  useEffect(() => {
    if (!path) return;
    let active = true;
    let fetching = false;
    let timer: number | undefined;
    async function poll() {
      if (!active || fetching) return;
      fetching = true;
      window.clearTimeout(timer);
      try {
        const result = await api<Feed>(path!);
        if (!active || !result.sections) return;
        const previous = current.current;
        const sameScope = previous?.scope === result.scope;
        const saved = readCursors(result.scope);
        const nextSeen = {...saved};
        for (const [section, cursor] of Object.entries(result.sections)) {
          if (!nextSeen[section] || pendingSeen.current.has(section)) nextSeen[section] = cursor;
        }
        pendingSeen.current.clear();
        const enabledTabs = readTabSounds();
        const regularSound = Object.entries(result.sections).some(([section, cursor]) =>
          !(result.collection_sounds && silentCollectionTabs.has(section)) &&
          newer(cursor, nextSeen[section]) && newer(cursor, sameScope ? previous.sections[section] : saved[section]));
        const collectionSound = sameScope && Object.entries(result.collection_sounds ?? {}).some(([section, cursor]) =>
          enabledTabs.has(section) && newer(cursor, previous.collection_sounds?.[section]));
        if ((regularSound || collectionSound) && soundOn.current) {
          pendingChime.current = !chime();
        }
        localStorage.setItem(readKey(result.scope), JSON.stringify(nextSeen));
        seenRef.current = nextSeen;
        current.current = {...result, path: path!};
        setSeen(nextSeen);
        setFeed(current.current);
      } catch { /* Retry on the next poll. */ }
      finally {
        fetching = false;
        if (active) timer = window.setTimeout(poll, 5000);
      }
    }
    void poll();
    window.addEventListener("focus", poll);
    return () => {
      active = false;
      window.clearTimeout(timer);
      window.removeEventListener("focus", poll);
    };
  }, [path, chime]);

  const unread = new Set<string>();
  if (feed?.path === path && feed) {
    for (const [section, cursor] of Object.entries(feed.sections)) {
      if (newer(cursor, seen[section])) unread.add(section);
    }
  }
  function toggleSound() {
    // A click on the sound control can also unlock a browser awaiting interaction.
    const enabled = !soundOn.current || !soundReady;
    soundOn.current = enabled;
    setSound(enabled);
    localStorage.setItem(preference, enabled ? "on" : "off");
    if (enabled) unlockSound();
    else pendingChime.current = false;
  }
  function version(section: string) {
    const cursor = feed?.path === path ? feed?.sections[section] : undefined;
    return cursor?.at ? `${cursor.at}:${cursor.count}` : "";
  }
  function toggleSectionSound(section: string) {
    const next = readTabSounds();
    if (next.has(section)) next.delete(section);
    else next.add(section);
    localStorage.setItem(tabPreference, [...next].join(","));
    setTabSounds(next);
    unlockSound();
  }
  const invoiceApprovals = (feed?.path === path ? feed?.invoice_approvals : undefined) ?? noInvoiceApprovals;
  const buyerNotices = (feed?.path === path ? feed?.buyer_notices : undefined) ?? noBuyerNotices;
  return {unread, markSeen, version, sound, soundReady, toggleSound, invoiceApprovals, buyerNotices,
    toggleSectionSound, sectionSoundEnabled: (section: string) => tabSounds.has(section)};

}

export function UnreadDot({show}: {show: boolean}) {
  return show ? <span className="portal-unread-dot" role="img" aria-label="Unread activity"/> : null;
}

export function NotificationSound({sound, soundReady, toggleSound}: Pick<ReturnType<typeof usePortalNotifications>, "sound" | "soundReady" | "toggleSound">) {
  const enabled = sound && soundReady;
  const label = enabled ? "Mute notification sound" : "Enable notification sound";
  return <button type="button" className="secondary portal-sound" aria-label={label} title={label} onClick={toggleSound}>
    {enabled ? <Volume2 size={17}/> : <VolumeX size={17}/>}
  </button>;
}
