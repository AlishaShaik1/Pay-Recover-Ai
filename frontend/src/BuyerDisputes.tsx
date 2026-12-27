import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle, CheckCircle2, ChevronDown, Clock, Download, FileText, MessageSquare,
  Plus, RefreshCw, Scale, Search, Send, Sparkles, Upload, X,
} from "lucide-react";
import { api, download } from "./api/client";
import "./buyer-disputes.css";

const categoryOptions = [
  {key: "amount", label: "Wrong amount / overcharge"},
  {key: "delivery", label: "Missing or damaged delivery"},
  {key: "purchase_order", label: "Purchase order mismatch"},
  {key: "quality", label: "Quality or defect issue"},
  {key: "duplicate", label: "Duplicate invoice"},
  {key: "tax", label: "Tax / GST issue"},
  {key: "other", label: "Other issue"},
] as const;

const evidenceKinds = [
  {key: "purchase_order", label: "Purchase order"},
  {key: "delivery", label: "Proof of delivery"},
  {key: "invoice", label: "Invoice copy"},
  {key: "correspondence", label: "Email / correspondence"},
  {key: "agreement", label: "Contract / written terms"},
  {key: "resolution", label: "Resolution confirmation"},
] as const;

const quickUpdates = [
  {label: "Sharing proof", text: "We have uploaded supporting documentation for your review."},
  {label: "Need balance breakdown", text: "Could you please share the revised breakdown or credit note details?"},
  {label: "Issue resolved", text: "Thank you — this issue has now been resolved from our side.", resolve: true},
];

type CategoryKey = (typeof categoryOptions)[number]["key"];
type Counts = {total: number; open: number; docs_needed: number; resolved: number};
type DisputeSummary = {
  id: string; invoice_id: string; invoice_number: string; status: string; opened_at: number; closed_at: number | null;
  due_date: string | null; currency: string; total_minor: number; paid_minor: number; balance_minor: number;
  category: string; latest_message: string; message_count: number; supplier_replies: number; open_requests: number;
};
type BuyerInvoice = {
  id: string; number: string; issue_date: string; due_date: string | null; currency: string;
  total_minor: number; paid_minor: number; balance_minor: number; dispute_id: string | null; dispute_status: string | null;
};
type ThreadMessage = {
  id: string; author: "buyer" | "supplier" | "system"; channel: string; category: string; body: string; created_at: number;
};
type DocRequest = {
  id: string; kind: string; label: string; sent_at: number; fulfilled_at: number | null;
  uploads: {id: string; filename: string; status: string; created_at: number}[];
};
type BuyerUpload = {
  id: string; kind: string; label: string; filename: string; status: string; created_at: number; request_id: string | null;
};
type DisputeDetail = {
  id: string; status: string; opened_at: number; closed_at: number | null; supplier: string; buyer: string;
  invoice: {id: string; number: string; issue_date: string; due_date: string | null; currency: string;
    total_minor: number; paid_minor: number; balance_minor: number};
  thread: ThreadMessage[]; requests: DocRequest[]; uploads: BuyerUpload[];
};

const money = (minor: number, currency: string) =>
  new Intl.NumberFormat("en-IN", {style: "currency", currency}).format(minor / 100);
const when = (ts: number) => new Date(ts * 1000).toLocaleString();
const pretty = (value: string) => {
  const found = categoryOptions.find(opt => opt.key === value);
  if (found) return found.label;
  return value.replaceAll("_", " ").replace(/^./, ch => ch.toUpperCase());
};
const statusLabel = (status: string) =>
  status === "closed_paid" ? "Closed · paid" : status === "resolved" ? "Resolved" : "Open";

export function BuyerDisputes({buyerId, supplier, activityVersion}: {
  buyerId: string; supplier: string; activityVersion: string;
}) {
  const base = `/recovery/buyer/${buyerId}`;
  const [data, setData] = useState<{items: DisputeSummary[]; has_more: boolean; counts: Counts}>();
  const [invoices, setInvoices] = useState<BuyerInvoice[]>([]);
  const [offset, setOffset] = useState(0);
  const [filter, setFilter] = useState<"all" | "open" | "docs" | "resolved">("all");
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<string>("");
  const [composing, setComposing] = useState(false);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    api<{items: DisputeSummary[]; has_more: boolean; counts: Counts}>(`${base}/disputes?offset=${offset}`)
      .then(result => {if (active) setData(result);})
      .catch(err => {if (active) setError(err instanceof Error ? err.message : "Could not load disputes.");});
    return () => {active = false;};
  }, [base, offset, revision, activityVersion]);

  useEffect(() => {
    if (!composing) return;
    let active = true;
    api<BuyerInvoice[]>(`${base}/invoices`)
      .then(result => {if (active) setInvoices(result);})
      .catch(err => {if (active) setError(err instanceof Error ? err.message : "Could not load invoices.");});
    return () => {active = false;};
  }, [base, composing]);

  const counts = data?.counts ?? {total: 0, open: 0, docs_needed: 0, resolved: 0};
  const items = data?.items ?? [];
  const q = search.trim().toLowerCase();
  const visible = items.filter(item => {
    if (filter === "open" && item.status !== "open") return false;
    if (filter === "docs" && !(item.status === "open" && item.open_requests > 0)) return false;
    if (filter === "resolved" && item.status === "open") return false;
    if (!q) return true;
    return [item.invoice_number, item.category, pretty(item.category), item.latest_message]
      .some(text => text.toLowerCase().includes(q));
  });

  const toggleKpi = (next: typeof filter) => setFilter(cur => cur === next && next !== "all" ? "all" : next);

  return <div className="bd-stack">
    <div className="bd-kpis" role="group" aria-label="Dispute summary">
      <button type="button" className="bd-kpi is-mint" aria-pressed={filter === "all"} onClick={() => toggleKpi("all")}>
        <div className="bd-kpi-top"><span>Total complaints</span><span className="bd-kpi-icon"><Scale size={15}/></span></div>
        <div className="bd-kpi-value">{data ? counts.total : "—"}</div>
        <div className="bd-kpi-sub">All invoice disputes</div>
      </button>
      <button type="button" className="bd-kpi is-violet" aria-pressed={filter === "open"} onClick={() => toggleKpi("open")}>
        <div className="bd-kpi-top"><span>Open disputes</span><span className="bd-kpi-icon"><Clock size={15}/></span></div>
        <div className="bd-kpi-value">{data ? counts.open : "—"}</div>
        <div className="bd-kpi-sub">With {supplier}</div>
      </button>
      <button type="button" className="bd-kpi is-amber" aria-pressed={filter === "docs"} onClick={() => toggleKpi("docs")}>
        <div className="bd-kpi-top"><span>Documents requested</span><span className="bd-kpi-icon"><AlertTriangle size={15}/></span></div>
        <div className="bd-kpi-value">{data ? counts.docs_needed : "—"}</div>
        <div className="bd-kpi-sub">Upload proof to speed review</div>
      </button>
      <button type="button" className="bd-kpi is-rose" aria-pressed={filter === "resolved"} onClick={() => toggleKpi("resolved")}>
        <div className="bd-kpi-top"><span>Resolved &amp; paid</span><span className="bd-kpi-icon"><CheckCircle2 size={15}/></span></div>
        <div className="bd-kpi-value">{data ? counts.resolved : "—"}</div>
        <div className="bd-kpi-sub">Closed complaints</div>
      </button>
    </div>

    {composing && <RaiseDisputeForm base={base} supplier={supplier} invoices={invoices}
      onClose={() => setComposing(false)}
      onOpenExisting={id => {setComposing(false); setExpanded(id);}}
      onCreated={id => {
        setComposing(false);
        setOffset(0);
        setExpanded(id);
        setRevision(v => v + 1);
        setNotice("Your complaint was sent to " + supplier + " for review.");
      }}
      onError={setError}/>}

    <section className="bd-panel" aria-label="Disputes and complaints">
      <div className="bd-panel-head">
        <div>
          <h2>Disputes &amp; complaints</h2>
          <p>Raise an issue on any invoice, attach proof, and track responses from {supplier}.</p>
        </div>
        <div className="actions">
          <button type="button" className="secondary" onClick={() => {setError(""); setRevision(v => v + 1);}}>
            <RefreshCw size={14}/> Refresh
          </button>
          <button type="button" aria-expanded={composing} onClick={() => {setError(""); setNotice(""); setComposing(v => !v);}}>
            {composing ? <><X size={15}/> Close form</> : <><Plus size={15}/> Raise a dispute</>}
          </button>
        </div>
      </div>

      <div className="bd-toolbar">
        <div className="bd-search">
          <Search size={15} aria-hidden="true"/>
          <input type="search" aria-label="Search disputes" placeholder="Search invoice number, category, or message…"
            value={search} onChange={e => setSearch(e.target.value)}/>
        </div>
        <div className="bd-pills" role="group" aria-label="Filter disputes">
          {([
            ["all", `All (${counts.total})`],
            ["open", `Open (${counts.open})`],
            ["docs", `Docs needed (${counts.docs_needed})`],
            ["resolved", `Resolved (${counts.resolved})`],
          ] as const).map(([key, text]) => <button key={key} type="button" className="bd-pill"
            aria-pressed={filter === key} onClick={() => setFilter(key)}>{text}</button>)}
        </div>
      </div>

      {error && <p className="error" role="alert" style={{margin: ".85rem 1.3rem 0"}}>{error}</p>}
      {notice && <p className="bd-notice" role="status" style={{margin: ".85rem 1.3rem 0"}}>{notice}</p>}
      {!data && !error && <div className="bd-empty" role="status">Loading your disputes…</div>}

      {data && visible.length === 0 && <div className="bd-empty">
        <Scale size={26} aria-hidden="true"/>
        <strong>{items.length ? "No matching disputes" : "No disputes raised yet"}</strong>
        <p>{items.length
          ? "Try clearing your search or choosing another status filter."
          : `If an invoice has a billing error, delivery issue, or PO mismatch, click “Raise a dispute” to notify ${supplier}.`}</p>
        {!items.length && !composing && <button type="button" onClick={() => setComposing(true)}>
          <Plus size={15}/> Raise your first dispute
        </button>}
      </div>}

      {visible.map(item => {
        const isOpen = expanded === item.id;
        const orbTone = item.status === "open" ? (item.open_requests > 0 ? " is-amber" : " is-rose") : "";
        return <article className={"bd-row" + (isOpen ? " is-open" : "")} key={item.id}>
          <div className="bd-row-summary" onClick={() => setExpanded(cur => cur === item.id ? "" : item.id)}>
            <span className={"bd-orb" + orbTone} aria-hidden="true"><Scale size={17}/></span>
            <div>
              <div className="bd-title-line">
                <button type="button" className="bd-title-btn" aria-expanded={isOpen}
                  onClick={e => {e.stopPropagation(); setExpanded(cur => cur === item.id ? "" : item.id);}}>
                  Invoice {item.invoice_number}
                </button>
                <span className="bd-tag">{pretty(item.category)}</span>
              </div>
              <div className="bd-subline">
                <span>Opened {new Date(item.opened_at * 1000).toLocaleDateString()}</span>
                {item.open_requests > 0 && item.status === "open" &&
                  <span className="bd-tag is-amber">{item.open_requests} doc{item.open_requests === 1 ? "" : "s"} requested</span>}
                {item.supplier_replies > 0 &&
                  <span className="bd-tag is-mint"><MessageSquare size={11}/> {item.supplier_replies} repl{item.supplier_replies === 1 ? "y" : "ies"}</span>}
              </div>
            </div>

            <p className="bd-snippet">{item.latest_message || "No complaint statement recorded yet."}</p>

            <div className="bd-amount">
              <small>{item.balance_minor > 0 ? "Balance" : "Settled"}</small>
              <strong>{money(item.balance_minor, item.currency)}</strong>
            </div>

            <div className="actions" style={{flexWrap: "nowrap"}} onClick={e => e.stopPropagation()}>
              <span className={"bd-tag " + (item.status === "open" ? "is-amber" : "is-mint")}>{statusLabel(item.status)}</span>
              <button type="button" className="secondary" style={{minHeight: "2.1rem", padding: ".32rem .68rem", fontSize: ".8rem"}}
                aria-expanded={isOpen} onClick={() => setExpanded(cur => cur === item.id ? "" : item.id)}>
                {isOpen ? "Hide" : "Open"} <ChevronDown size={14} className="bd-chevron"/>
              </button>
            </div>
          </div>

          {isOpen && <div className="bd-drawer">
            <BuyerDisputeDrawer base={base} caseId={item.id} supplier={supplier}
              activityVersion={activityVersion} onClose={() => setExpanded("")}
              onChanged={() => setRevision(v => v + 1)} onNotice={setNotice} onError={setError}/>
          </div>}
        </article>;
      })}

      {(offset > 0 || data?.has_more) && <div className="actions" style={{padding: ".85rem 1.3rem", borderTop: "1px solid #e6eee8"}}>
        <button type="button" className="secondary" disabled={!offset} onClick={() => setOffset(v => v - 25)}>Previous</button>
        <button type="button" className="secondary" disabled={!data?.has_more} onClick={() => setOffset(v => v + 25)}>Next</button>
      </div>}
    </section>
  </div>;
}

function buyerComplaintDraft(category: CategoryKey, invoiceNumber?: string): string {
  const inv = invoiceNumber ? `invoice ${invoiceNumber}` : "this invoice";
  switch (category) {
    case "amount":
      return `Hi, the amount billed on ${inv} does not match our agreed total. Expected amount: [enter amount]. Could you please review and `;
    case "delivery":
      return `Hi, there is a delivery issue with ${inv}. Missing or undelivered items: [describe items]. Expected date: [date]. Please check and `;
    case "purchase_order":
      return `Hi, ${inv} does not match our purchase order [PO number]. The difference is in [rate / quantity / item]. Please review and `;
    case "quality":
      return `Hi, goods delivered under ${inv} have a quality or damage issue: [describe defect]. Affected quantity: [qty]. Please advise on `;
    case "duplicate":
      return `Hi, ${inv} appears to duplicate an earlier invoice [previous invoice number]. Could you please check and confirm `;
    case "tax":
      return `Hi, the tax / GST calculation on ${inv} appears incorrect ([rate / HSN / GSTIN]). Expected tax: [enter details]. Please review and `;
    default:
      return `Hi, we are raising an issue regarding ${inv}: [describe issue]. Could you please review and `;
  }
}

function RaiseDisputeForm({base, supplier, invoices, onClose, onOpenExisting, onCreated, onError}: {
  base: string; supplier: string; invoices: BuyerInvoice[]; onClose: () => void;
  onOpenExisting: (id: string) => void; onCreated: (id: string) => void; onError: (msg: string) => void;
}) {
  const [invoiceId, setInvoiceId] = useState("");
  const [category, setCategory] = useState<CategoryKey>("amount");
  const [statement, setStatement] = useState(() => buyerComplaintDraft("amount"));
  const lastDraftRef = useRef(statement);
  const [attachment, setAttachment] = useState<File | null>(null);
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);

  const selectedInvoice = invoices.find(inv => inv.id === invoiceId);
  const alreadyOpen = selectedInvoice?.dispute_id && selectedInvoice.dispute_status === "open";
  const isCustomText = statement.trim().length > 0 && statement !== lastDraftRef.current;

  function applyDraft(nextCategory: CategoryKey, nextInv?: BuyerInvoice, force = false) {
    if (!force && statement.trim() !== "" && statement !== lastDraftRef.current) return;
    const draft = buyerComplaintDraft(nextCategory, nextInv?.number);
    lastDraftRef.current = draft;
    setStatement(draft);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!invoiceId || busy || statement.trim().length < 3) return;
    setBusy(true); onError("");
    try {
      const created = await api<{id: string}>(`${base}/disputes`, "POST", {
        invoice_id: invoiceId,
        request_id: requestId,
        category,
        statement: statement.trim(),
      });
      if (attachment && attachment.size > 0) {
        const proofKind = category === "delivery" ? "delivery" : category === "purchase_order" ? "purchase_order" : "correspondence";
        await api(`${base}/disputes/${created.id}/evidence?kind=${proofKind}&filename=${encodeURIComponent(attachment.name)}`, "POST", attachment);
      }
      setRequestId(crypto.randomUUID());
      onCreated(created.id);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Could not submit your dispute.");
    } finally {
      setBusy(false);
    }
  }

  return <section className="bd-panel" aria-label="Raise a new dispute">
    <div className="bd-panel-head">
      <div>
        <h2>Raise a dispute or complaint</h2>
        <p>Select the invoice and explain the issue clearly so {supplier} can review and respond quickly.</p>
      </div>
      <button type="button" className="text-button" aria-label="Close form" onClick={onClose}><X size={18}/></button>
    </div>
    <form className="bd-panel-body bd-form" onSubmit={submit}>
      <label>Invoice
        <select value={invoiceId} required disabled={busy} onChange={e => {
          const id = e.target.value;
          setInvoiceId(id);
          applyDraft(category, invoices.find(inv => inv.id === id), false);
        }} style={{marginTop: ".35rem"}}>
          <option value="">Select an invoice…</option>
          {invoices.map(inv => <option key={inv.id} value={inv.id}>
            Invoice {inv.number} · {money(inv.balance_minor, inv.currency)} balance
            {inv.dispute_status === "open" ? " (open dispute)" : inv.dispute_status ? ` (${statusLabel(inv.dispute_status)})` : ""}
          </option>)}
        </select>
      </label>

      {alreadyOpen && <div className="bd-notice" style={{display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: ".5rem"}}>
        <span>This invoice already has an open dispute. Add a follow-up message or upload proof directly on that case.</span>
        <button type="button" className="secondary" onClick={() => onOpenExisting(selectedInvoice!.dispute_id!)}>Open existing dispute</button>
      </div>}

      <div>
        <p className="bd-section-label">Complaint category</p>
        <div className="bd-category-grid" role="group" aria-label="Complaint category">
          {categoryOptions.map(opt => <button key={opt.key} type="button" className="bd-cat-chip"
            aria-pressed={category === opt.key} onClick={() => {
              setCategory(opt.key);
              applyDraft(opt.key, selectedInvoice, true);
            }}>{opt.label}</button>)}
        </div>
      </div>

      <div>
        <div style={{display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: ".45rem", marginBottom: ".35rem"}}>
          <label htmlFor="bd-statement" style={{margin: 0, fontSize: ".84rem"}}>Describe the issue</label>
          <div className="actions" style={{gap: ".45rem"}}>
            <small style={{color: "#4f6c5f", fontSize: ".74rem"}}>
              {isCustomText ? "Edited" : "Sample draft — edit the bracketed details"}
            </small>
            <button type="button" className="bd-quick-chip" onClick={() => applyDraft(category, selectedInvoice, true)}>
              <Sparkles size={11}/> Reset draft
            </button>
          </div>
        </div>
        <textarea id="bd-statement" rows={4} minLength={3} maxLength={4000} required value={statement} disabled={busy}
          placeholder="Describe what went wrong…"
          onChange={e => setStatement(e.target.value)}/>
      </div>

      <label>Attach supporting proof (optional · PDF, PNG, JPEG or WebP, up to 5 MB)
        <input type="file" accept="application/pdf,image/png,image/jpeg,image/webp" disabled={busy}
          onChange={e => setAttachment(e.target.files?.[0] ?? null)} style={{marginTop: ".35rem"}}/>
      </label>

      <div className="actions">
        <button disabled={busy || !invoiceId}>{busy ? "Submitting…" : <><Send size={14}/> Submit dispute</>}</button>
        <button type="button" className="secondary" disabled={busy} onClick={onClose}>Cancel</button>
      </div>
    </form>
  </section>;
}

function BuyerDisputeDrawer({base, caseId, supplier, activityVersion, onClose, onChanged, onNotice, onError}: {
  base: string; caseId: string; supplier: string; activityVersion: string;
  onClose: () => void; onChanged: () => void; onNotice: (msg: string) => void; onError: (msg: string) => void;
}) {
  const [detail, setDetail] = useState<DisputeDetail>();
  const [body, setBody] = useState("");
  const [markResolved, setMarkResolved] = useState(false);
  const [uploadKind, setUploadKind] = useState<string>("correspondence");
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const path = `${base}/disputes/${caseId}`;

  const load = () => api<DisputeDetail>(path).then(setDetail);
  useEffect(() => {
    let active = true;
    api<DisputeDetail>(path).then(result => {if (active) setDetail(result);})
      .catch(err => {if (active) onError(err instanceof Error ? err.message : "Could not load complaint.");});
    return () => {active = false;};
  }, [path, activityVersion, onError]);

  async function sendFollowup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!body.trim() || busy) return;
    setBusy(true); onError(""); onNotice("");
    try {
      await api(`${path}/messages`, "POST", {request_id: requestId, body: body.trim(), mark_resolved: markResolved});
      setBody("");
      setMarkResolved(false);
      setRequestId(crypto.randomUUID());
      await load();
      onChanged();
      onNotice(markResolved ? "Resolution note sent to " + supplier + "." : "Follow-up message sent.");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Could not send message.");
    } finally {
      setBusy(false);
    }
  }

  async function uploadProof(file: File, kind: string, docRequestId?: string) {
    setBusy(true); onError(""); onNotice("");
    try {
      const params = new URLSearchParams({kind, filename: file.name});
      if (docRequestId) params.set("request_id", docRequestId);
      await api(`${path}/evidence?${params}`, "POST", file);
      await load();
      onChanged();
      onNotice("Proof uploaded for supplier review.");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Could not upload file.");
    } finally {
      setBusy(false);
    }
  }

  if (!detail) return <div className="bd-drawer-card"><div className="bd-empty" role="status">Loading dispute details…</div></div>;
  const isOpen = detail.status === "open";

  return <section className="bd-drawer-card" aria-label={`Invoice ${detail.invoice.number} dispute details`}>
    <div className="bd-drawer-head">
      <div className="actions">
        <h3>Invoice {detail.invoice.number} · {supplier}</h3>
        <span className={"bd-tag " + (isOpen ? "is-amber" : "is-mint")}>{statusLabel(detail.status)}</span>
      </div>
      <button type="button" className="secondary" style={{minHeight: "2rem", padding: ".28rem .65rem", fontSize: ".8rem"}}
        onClick={onClose}><X size={14}/> Close</button>
    </div>

    <dl className="bd-stats">
      <div className="bd-stat"><dt>Invoice total</dt><dd>{money(detail.invoice.total_minor, detail.invoice.currency)}</dd></div>
      <div className="bd-stat"><dt>Paid so far</dt><dd>{money(detail.invoice.paid_minor, detail.invoice.currency)}</dd></div>
      <div className="bd-stat"><dt>Balance due</dt><dd>{money(detail.invoice.balance_minor, detail.invoice.currency)}</dd></div>
      <div className="bd-stat"><dt>Due date</dt><dd>{detail.invoice.due_date ?? "Not set"}</dd></div>
    </dl>

    <div className="bd-two-col">
      <div style={{display: "grid", gap: ".9rem"}}>
        <p className="bd-section-label" style={{margin: 0}}>Complaint conversation</p>
        <div className="bd-thread">
          {detail.thread.length === 0 && <p style={{margin: 0, fontSize: ".84rem", color: "#546f63"}}>No conversation messages yet.</p>}
          {detail.thread.map(msg => <article key={msg.id} className={"bd-bubble is-" + msg.author}>
            {msg.author !== "system" && <span className="bd-bubble-meta">
              {msg.author === "buyer" ? "You" : supplier} · {when(msg.created_at)}
            </span>}
            <span>{msg.body}</span>
          </article>)}
        </div>

        {isOpen ? <form className="bd-followup" onSubmit={sendFollowup}>
          <div className="bd-quick-chips">
            {quickUpdates.map(chip => <button key={chip.label} type="button" className="bd-quick-chip"
              onClick={() => {setBody(chip.text); setMarkResolved(Boolean(chip.resolve));}}>
              {chip.label}
            </button>)}
          </div>
          <textarea rows={2} maxLength={4000} required value={body} disabled={busy}
            placeholder="Add a follow-up update or reply to your supplier…" onChange={e => setBody(e.target.value)}/>
          <label className="bd-check">
            <input type="checkbox" checked={markResolved} onChange={e => setMarkResolved(e.target.checked)}/>
            I confirm this issue is resolved (supplier will finalize closure)
          </label>
          <div><button disabled={busy || !body.trim()}><Send size={14}/> {busy ? "Sending…" : "Send update"}</button></div>
        </form> : <p className="bd-notice" style={{margin: 0}}>
          This complaint is closed. If a payment reversal or new issue occurs, contact {supplier} via Messages.
        </p>}
      </div>

      <div style={{display: "grid", gap: ".85rem"}}>
        <div>
          <p className="bd-section-label">Requested documents ({detail.requests.length})</p>
          {detail.requests.length === 0 ? <p style={{margin: 0, fontSize: ".83rem", color: "#546f63"}}>
            No specific documents have been requested by {supplier} yet.
          </p> : <div style={{display: "grid", gap: ".55rem"}}>
            {detail.requests.map(req => <div key={req.id} className={"bd-doc-card" + (req.fulfilled_at ? " is-done" : "")}>
              <div style={{display: "flex", justifyContent: "space-between", alignItems: "center", gap: ".4rem"}}>
                <strong>{req.label}</strong>
                <span className={"bd-tag " + (req.fulfilled_at ? "is-mint" : "is-amber")}>
                  {req.fulfilled_at ? "Verified" : req.uploads.some(u => u.status === "pending") ? "In review" : "Needed"}
                </span>
              </div>
              {req.uploads.map(file => <small key={file.id}>
                {file.filename} · {file.status === "pending" ? "Awaiting review" : file.status}
              </small>)}
              {isOpen && !req.fulfilled_at && <label style={{margin: 0, fontSize: ".77rem"}}>
                Upload {req.label.toLowerCase()} (PDF/image, max 5 MB)
                <input type="file" accept="application/pdf,image/png,image/jpeg,image/webp" disabled={busy}
                  style={{marginTop: ".3rem"}} onChange={e => {
                    const file = e.target.files?.[0];
                    if (file) {void uploadProof(file, req.kind, req.id); e.target.value = "";}
                  }}/>
              </label>}
            </div>)}
          </div>}
        </div>

        <div>
          <p className="bd-section-label">Your uploaded files ({detail.uploads.length})</p>
          {detail.uploads.map(file => <div key={file.id} className="bd-doc-card" style={{marginBottom: ".45rem"}}>
            <div style={{display: "flex", alignItems: "center", justifyContent: "space-between", gap: ".45rem"}}>
              <div style={{minWidth: 0}}>
                <strong style={{display: "block", overflowWrap: "anywhere"}}>{file.filename}</strong>
                <small>{file.label} · {file.status === "pending" ? "Awaiting review" : file.status}</small>
              </div>
              <button type="button" className="secondary" style={{minHeight: "2rem", padding: ".28rem .5rem"}}
                aria-label={`Download ${file.filename}`}
                onClick={() => download(`${path}/evidence/${file.id}`, file.filename).catch(err => onError(err instanceof Error ? err.message : "Download failed."))}>
                <Download size={14}/>
              </button>
            </div>
          </div>)}

          {isOpen && <form className="bd-doc-card bd-form" onSubmit={e => {
            e.preventDefault();
            const form = e.currentTarget;
            const file = new FormData(form).get("file");
            if (file instanceof File && file.size > 0) {
              void uploadProof(file, uploadKind).then(() => form.reset());
            }
          }}>
            <strong><Upload size={13} style={{verticalAlign: "middle", marginRight: ".3rem"}}/> Attach extra supporting proof</strong>
            <select value={uploadKind} disabled={busy} onChange={e => setUploadKind(e.target.value)}>
              {evidenceKinds.map(opt => <option key={opt.key} value={opt.key}>{opt.label}</option>)}
            </select>
            <input name="file" type="file" required accept="application/pdf,image/png,image/jpeg,image/webp" disabled={busy}/>
            <div><button type="submit" className="secondary" disabled={busy}><FileText size={14}/> Upload proof</button></div>
          </form>}
        </div>
      </div>
    </div>
  </section>;
}
