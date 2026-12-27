import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ArrowRight, BellRing, CreditCard, FileText, Mail, X } from "lucide-react";
import { api } from "./api/client";
import { invoiceMoney } from "./Receivables";
import type { BuyerNotice } from "./PortalNotifications";
import "./buyer-invoice-alert.css";

export type PendingBuyerInvoice = {
  id: string;
  number: string;
  total_minor: number;
  currency: string;
  paid_minor: number;
  balance_minor: number;
  due_date: string | null;
  status: string;
  submitted_at: number;
};

type SubmissionResponse = {items: PendingBuyerInvoice[]; has_more: boolean};

const storageKey = (accountId: string) => `payrecover:buyer-seen-pending-invoices:${accountId}`;

function readSeenIds(accountId: string): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(storageKey(accountId)) ?? "[]");
    return Array.isArray(saved) ? saved.filter(value => typeof value === "string") : [];
  } catch {
    return [];
  }
}

export function useNewBuyerInvoices(accountId: string | undefined, version: string) {
  const [pending, setPending] = useState<PendingBuyerInvoice[]>([]);
  const [seen, setSeen] = useState<Set<string>>(() => new Set(accountId ? readSeenIds(accountId) : []));
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    setPending([]);
    setSeen(new Set(accountId ? readSeenIds(accountId) : []));
  }, [accountId]);

  useEffect(() => {
    if (!accountId) return;
    let active = true;
    api<SubmissionResponse>(`/buyer-portal/inboxes/${accountId}/submissions?offset=0`)
      .then(result => {
        if (!active) return;
        setPending(result.items.filter(item => item.status === "pending"));
      })
      .catch(() => { /* Retry on next notification poll. */ });
    return () => {active = false;};
  }, [accountId, version, revision]);

  const unseen = pending.filter(item => !seen.has(item.id));

  function dismiss() {
    if (!accountId || !unseen.length) return;
    const next = new Set([...seen, ...readSeenIds(accountId), ...unseen.map(item => item.id)]);
    try {
      localStorage.setItem(storageKey(accountId), JSON.stringify([...next]));
    } catch { /* Storage may be unavailable. */ }
    setSeen(next);
  }

  return {pending, unseen, dismiss, refresh: () => setRevision(v => v + 1)};
}

function BuyerAlertModal({kicker, count, title, description, icon, onDismiss, dismissLabel = "Review later", footerHint, action, children}: {
  kicker: string; count?: number; title: string; description: string; icon: ReactNode;
  onDismiss: () => void; dismissLabel?: string; footerHint?: string; action?: ReactNode; children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const descriptionId = useId();

  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) {
      element.showModal();
      element.focus();
    }
    return () => {if (element?.open) element.close();};
  }, []);

  return <dialog ref={dialog} tabIndex={-1} className="bia-modal"
    aria-labelledby={titleId} aria-describedby={descriptionId}
    onCancel={event => {event.preventDefault(); onDismiss();}}
    onClick={event => {if (event.target === event.currentTarget) onDismiss();}}>
    <div className="bia-modal-panel">
      <div className="bia-modal-accent" aria-hidden="true"/>
      <header className="bia-modal-head">
        <span className="bia-modal-icon" aria-hidden="true">{icon}</span>
        <div className="bia-modal-title">
          <div className="bia-modal-eyebrow">
            <span>{kicker}</span>
            {typeof count === "number" && count > 0 && (
              <span className="bia-count-chip">{count} new</span>
            )}
          </div>
          <h2 id={titleId}>{title}</h2>
          <p id={descriptionId}>{description}</p>
        </div>
        <button type="button" className="bia-modal-close" aria-label="Close" onClick={onDismiss}>
          <X size={17} aria-hidden="true"/>
        </button>
      </header>
      <div className="bia-modal-body">{children}</div>
      <footer className="bia-modal-foot">
        {footerHint && <span className="bia-modal-hint">{footerHint}</span>}
        <div className="bia-modal-actions">
          <button type="button" className="bia-btn-quiet" onClick={onDismiss}>{dismissLabel}</button>
          {action}
        </div>
      </footer>
    </div>
  </dialog>;
}

export function NewInvoiceAlertDialog({supplier, invoices, onDismiss, onReview}: {
  supplier: string; invoices: PendingBuyerInvoice[]; onDismiss: () => void; onReview: () => void;
}) {
  const count = invoices.length;
  return <BuyerAlertModal
    kicker="Supplier invoice"
    count={count}
    title={count === 1 ? "New invoice received" : `${count} new invoices received`}
    description={`${supplier} sent ${count === 1 ? "an invoice" : `${count} invoices`} for your approval. Review ${count === 1 ? "it" : "them"} in Invoices.`}
    icon={<FileText size={21}/>}
    onDismiss={onDismiss}
    action={<button type="button" className="bia-btn-primary" onClick={onReview}>
      Go to Invoices <ArrowRight size={15} aria-hidden="true"/>
    </button>}
  >
    <ul className="bia-card-list" aria-label="Newly received invoices">
      {invoices.map(inv => <li key={inv.id} className="bia-item-row">
        <span className="bia-item-orb" data-kind="invoices" aria-hidden="true"><FileText size={17}/></span>
        <div className="bia-item-copy">
          <div className="bia-item-top">
            <strong>Invoice {inv.number}</strong>
            <span className="bia-inv-badge">Needs review</span>
          </div>
          <span className="bia-item-sub">
            {inv.due_date ? `Due ${inv.due_date}` : `Received ${new Date(inv.submitted_at * 1000).toLocaleDateString()}`}
          </span>
        </div>
        <div className="bia-amount">
          <strong>{invoiceMoney((inv.balance_minor / 100).toFixed(2), inv.currency)}</strong>
          <span>Amount due</span>
        </div>
      </li>)}
    </ul>
  </BuyerAlertModal>;
}

const noticeDestinations = {
  payments: "Payment requests", messages: "Messages", documents: "Documents",
} as const;

const noticeMeta = {
  payments: {icon: CreditCard, fallbackSub: "Ready to review in Payment requests."},
  messages: {icon: Mail, fallbackSub: "New message waiting in your inbox."},
  documents: {icon: FileText, fallbackSub: "Supplier requested a supporting document."},
} as const;

function formatNotice(item: BuyerNotice): {headline: string; badge?: string; sub: string} {
  if (item.section === "payments") {
    const match = item.title.match(/^Payment request for invoice\s+(.+)$/i);
    if (match) return {
      headline: "Payment request",
      badge: `Invoice ${match[1]}`,
      sub: "Review the requested amount and confirm payment.",
    };
  }
  if (item.section === "documents") {
    const match = item.title.match(/^Document requested for invoice\s+(.+)$/i);
    if (match) return {
      headline: "Document requested",
      badge: `Invoice ${match[1]}`,
      sub: "Upload the requested file in Documents.",
    };
  }
  return {headline: item.title, sub: noticeMeta[item.section].fallbackSub};
}

export function BuyerActivityAlert({accountId, supplier, notices, paused, onOpen}: {
  accountId: string; supplier: string; notices: BuyerNotice[]; paused: boolean;
  onOpen: (section: BuyerNotice["section"]) => void;
}) {
  const scope = "activity:" + accountId;
  const [seen, setSeen] = useState(() => new Set(readSeenIds(scope)));
  const key = (item: BuyerNotice) => item.section + ":" + item.id;
  const unseen = notices.filter(item => !seen.has(key(item)));
  if (paused || !unseen.length) return null;

  function dismiss() {
    const next = new Set([...seen, ...readSeenIds(scope), ...unseen.map(key)]);
    try {localStorage.setItem(storageKey(scope), JSON.stringify([...next]));} catch { /* Storage may be unavailable. */ }
    setSeen(next);
  }

  const sections = [...new Set(unseen.map(item => item.section))];
  const singleSection = sections.length === 1 ? sections[0] : undefined;

  return <BuyerAlertModal
    kicker="Supplier update"
    count={unseen.length}
    title="New activity from your supplier"
    description={`${supplier} sent ${unseen.length === 1 ? "an update" : `${unseen.length} updates`} for your review.`}
    icon={<BellRing size={21}/>}
    onDismiss={dismiss}
    footerHint={!singleSection ? "Select a section above to open it." : undefined}
    action={singleSection && (
      <button type="button" className="bia-btn-primary" onClick={() => {dismiss(); onOpen(singleSection);}}>
        Go to {noticeDestinations[singleSection]} <ArrowRight size={15} aria-hidden="true"/>
      </button>
    )}
  >
    {singleSection ? (
      <ul className="bia-card-list" aria-label="Supplier updates">
        {unseen.map(item => {
          const formatted = formatNotice(item);
          const Icon = noticeMeta[item.section].icon;
          return <li key={key(item)} className="bia-item-row">
            <span className="bia-item-orb" data-kind={item.section} aria-hidden="true"><Icon size={17}/></span>
            <div className="bia-item-copy">
              <div className="bia-item-top">
                <strong>{formatted.headline}</strong>
                {formatted.badge && <span className="bia-ref-chip">{formatted.badge}</span>}
              </div>
              <span className="bia-item-sub">{formatted.sub}</span>
            </div>
          </li>;
        })}
      </ul>
    ) : (
      <div className="bia-section-stack" aria-label="Supplier updates">
        {sections.map(section => {
          const items = unseen.filter(item => item.section === section);
          const Icon = noticeMeta[section].icon;
          return <section key={section} className="bia-section-card">
            <div className="bia-section-head">
              <span className="bia-item-orb" data-kind={section} aria-hidden="true"><Icon size={16}/></span>
              <div className="bia-section-meta">
                <strong>{noticeDestinations[section]}</strong>
                <span>{items.length} {items.length === 1 ? "update" : "updates"}</span>
              </div>
              <button type="button" className="bia-btn-soft" onClick={() => {dismiss(); onOpen(section);}}>
                Open <ArrowRight size={14} aria-hidden="true"/>
              </button>
            </div>
            <ul className="bia-section-items">
              {items.map(item => {
                const formatted = formatNotice(item);
                return <li key={key(item)}>
                  <span>{formatted.headline}</span>
                  {formatted.badge && <span className="bia-ref-chip">{formatted.badge}</span>}
                </li>;
              })}
            </ul>
          </section>;
        })}
      </div>
    )}
  </BuyerAlertModal>;
}

export function NewInvoiceBanner({supplier, count, onInvoicesPage, onOpen}: {
  supplier: string; count: number; onInvoicesPage: boolean; onOpen: () => void;
}) {
  if (!count) return null;
  return <section className="bia-banner" role="status" aria-live="polite" aria-label="New invoice awaiting review">
    <span className="bia-banner-icon" aria-hidden="true"><FileText size={20}/></span>
    <div className="bia-banner-copy">
      <strong>
        <span className="bia-new-pill">New</span>
        {count === 1 ? "Invoice received from " + supplier : `${count} invoices received from ${supplier}`}
      </strong>
      <p>{onInvoicesPage
        ? "Review and accept or reject your pending invoice(s) in Submitted invoices below."
        : "An invoice is waiting for your review. Open the Invoices page to accept or reject it."}</p>
    </div>
    {!onInvoicesPage && <button type="button" className="bia-cta" onClick={onOpen}>
      Review in Invoices <ArrowRight size={16} aria-hidden="true"/>
    </button>}
  </section>;
}
