import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle, Archive, ArrowRight, Bot, Check, CheckCircle2, ChevronDown, ClipboardCheck,
  Clock, Download, ExternalLink, FileCheck2, FileSearch, FolderOpen, Mail, MessageSquare,
  Plus, RefreshCw, Scale, Search, Send, ShieldCheck, Sparkles, Upload, X, XCircle,
} from "lucide-react";
import { api, download } from "./api/client";
import { PageHero, StatusBadge } from "./SupplierUI";
import { recoverySections, SectionNav, type RecoverySection } from "./workspaceNavigation";
import "./workbench-pages.css";
import "./recovery.css";

const kinds = {
  invoice: "Invoice document", purchase_order: "Purchase order", delivery: "Proof of delivery",
  registration: "Supplier registration", agreement: "Contract or written terms",
  correspondence: "Buyer correspondence", resolution: "Resolution confirmation",
};
const complaintCategories = [
  {key: "amount", label: "Wrong amount / overcharge"},
  {key: "delivery", label: "Delivery issue"},
  {key: "purchase_order", label: "PO mismatch"},
  {key: "quality", label: "Quality / defect"},
  {key: "duplicate", label: "Duplicate invoice"},
  {key: "tax", label: "Tax / GST issue"},
  {key: "other", label: "Other issue"},
] as const;

function complaintDraft(category: string, invoiceNum?: string, buyerName?: string): string {
  const inv = invoiceNum ? `invoice ${invoiceNum}` : "this invoice";
  const party = buyerName ? `${buyerName} reported` : "Buyer reported";
  switch (category) {
    case "amount":
      return `${party} a billing amount discrepancy on ${inv}. Expected amount: [enter amount]. Please review the pricing breakdown and `;
    case "delivery":
      return `${party} a delivery issue for ${inv}. Missing or undelivered items: [describe items]. Expected delivery date: [date]. Please verify `;
    case "purchase_order":
      return `${party} that ${inv} does not match purchase order [PO number]. Discrepancy is in [rate / quantity / item]. Please check `;
    case "quality":
      return `${party} a quality or damage issue with goods on ${inv}: [describe defect]. Affected quantity: [qty]. Please advise `;
    case "duplicate":
      return `${party} that ${inv} appears to duplicate an earlier invoice [previous invoice number]. Please confirm and cancel `;
    case "tax":
      return `${party} a tax / GST discrepancy on ${inv} ([rate / HSN / GSTIN]). Expected tax amount: [enter details]. Please review `;
    default:
      return `${party} an issue regarding ${inv}: [describe issue]. Please review this objection and `;
  }
}

type Kind = keyof typeof kinds;
type Facts = {page?: number; reference?: string; date?: string; note?: string; classification?: string; delivery_outcome?: string; currency?: string; total_minor?: number};
type Extraction = {fields?: Record<string, string>; citations?: Record<string, {page: number; quote: string}>; pages?: string[]; issues?: string[]};
type Evidence = {reviewed_at?: number; id: string; kind: Kind | "ledger" | "recorded_po"; label: string; sha256?: string; pages?: number; review_state: string; facts: Facts; extraction?: Extraction};
type LegalSource = {id: string; title: string; url: string; version: string; summary: string; effective_from: string | null; retrieved_at: string; sha256: string};
type CaseCounts = {total: number; open: number; needs_action: number; resolved: number; closed_paid: number};
type CaseSummary = {
  id: string; status: string; invoice_number: string; buyer: string; opened_at: number; closed_at?: number | null;
  total_minor?: number; paid_minor?: number; balance_minor: number; currency: string; due_date?: string | null;
  category?: string; latest_statement?: string; source_count?: number; verified_required?: number;
  required_total?: number; pending_evidence?: number; pending_approvals?: number; open_requests?: number;
};
type PageRows<T> = {items: T[]; has_more: boolean};
type Invoice = {id: string; number: string; issue_date: string; due_date: string | null; currency: string; total_minor: number; paid_minor: number; balance_minor: number};
type Snapshot = {
  case_id: string; status: string; buyer: string; supplier: string; invoice: Invoice;
  evidence: Evidence[]; sources: {id: string; channel: string; category: string; assertion: string; reference: string; received_at: number}[];
  findings: {code: string; message: string; citations: string[]; difference_minor: number | null}[];
  allocations: {id: string; reference: string; date: string; amount_minor: number; reversed: boolean}[];
  compliance: {flags: {status: string; message: string; citations: string[]}[]; interest_reason: string; sources: LegalSource[]};
  missing: Kind[]; compliance_missing: Kind[]; recommendation: string; proposal_note?: string; buyer_message?: string;
};
type CaseDetail = Snapshot & {
  requests: {id: string; kind: Kind; made_at: number; fulfilled_at: number | null; sent_at: number | null}[];
  replies?: {id: string; subject: string; body: string; sent_at: number | null}[];
  approvals?: {id: string; kind: string; state: string; requested_at: number; decided_at: number | null}[];
  runs: {id: string; state: string; stale: boolean; evidence_id: string | null; created_at: number;
    result: {error?: string; trace?: {agent: string; status: string; recommendation?: string}[];
      ai?: {observations: {message: string; citations: string[]}[]; proposed_reply: string; model: string}}}[];
  timeline: {action: string; note: string; time: number; actor: string | null}[];
};
type ApprovalCounts = {total: number; pending: number; approved: number; rejected: number; stale: number};
type Proposal = {id: string; case_id: string; buyer: string; invoice_number: string; kind: string; state: string; requested_at: number; decided_at: number | null; decision_note: string | null; sent_at?: number | null};
type Review = Proposal & {stale: boolean; sent_at: number | null; snapshot: Snapshot};

const root = "/recovery";
const label = (value: string) => value.replaceAll("_", " ").replace(/^./, first => first.toUpperCase());
const time = (value: number) => new Date(value * 1000).toLocaleString();
const shortDate = (value: number) => new Date(value * 1000).toLocaleDateString();
const money = (value: number, currency: string) =>
  new Intl.NumberFormat("en-IN", {style: "currency", currency}).format(value / 100);
const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Request failed.";
const categoryText = (key?: string) => {
  if (!key) return "General";
  const match = complaintCategories.find(c => c.key === key);
  return match ? match.label : label(key);
};
const channelText = (channel: string) => ({
  buyer_portal: "Buyer complaint portal",
  portal: "Buyer portal message",
  ap_portal: "AP portal rejection",
  email: "Imported email (.eml)",
  staff: "Recorded by team",
}[channel] ?? label(channel));

function statusTone(status: string): "neutral" | "success" | "warning" | "danger" {
  if (["resolved", "closed_paid", "approved", "verified", "completed", "supported"].includes(status)) return "success";
  if (["open", "pending", "waiting_evidence", "requires_review", "review", "proposed"].includes(status)) return "warning";
  if (["rejected", "stale", "failed", "ineligible"].includes(status)) return "danger";
  return "neutral";
}

export function RecoveryCentre({section, onNavigate, editor, admin}: {
  section: RecoverySection; onNavigate: (section: RecoverySection) => void; editor: boolean; admin: boolean;
}) {
  const [caseId, setCaseId] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  function change(next: RecoverySection) {
    setError("");
    setNotice("");
    onNavigate(next);
  }

  return <div className="recovery-centre dc-workspace">
    <PageHero
      eyebrow="COMPLAINT & RECOVERY WORKSPACE"
      title={section === "disputes" ? "Dispute Centre" : recoverySections[section]}
      description="Manage buyer complaints, verify evidence, run guided checks, and approve recovery actions."
    />
    <SectionNav page="Dispute Centre" label="Recovery sections" sections={recoverySections} active={section} onNavigate={change}/>
    {error && <p className="error" role="alert" style={{margin: 0}}>{error}</p>}
    {notice && <p className="dc-notice" role="status">{notice}</p>}
    <div key={section} className="dc-pane">
      {section === "disputes" && <DisputeQueue caseId={caseId} selectCase={setCaseId} editor={editor}
        review={() => change("approvals")} onError={setError} onNotice={setNotice}/>}
      {section === "compliance" && <ComplianceCentre onError={setError}/>}
      {(section === "approvals" || section === "reports") && <ApprovalQueue reports={section === "reports"}
        admin={admin} editor={editor} onError={setError} onNotice={setNotice}
        openCase={id => {setCaseId(id); change("disputes");}}/>}
    </div>
  </div>;
}

function DisputeQueue({caseId, selectCase, editor, review, onError, onNotice}: {
  caseId: string; selectCase: (id: string) => void; editor: boolean; review: () => void;
  onError: (value: string) => void; onNotice: (value: string) => void;
}) {
  const [filter, setFilter] = useState<{q: string; status: string; offset: number}>({q: "", status: "all", offset: 0});
  const [searchInput, setSearchInput] = useState("");
  const [rows, setRows] = useState<PageRows<CaseSummary> & {counts?: CaseCounts}>();
  const [revision, refresh] = useState(0);
  const [composing, setComposing] = useState(false);

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === filter.q) return;
    const timer = window.setTimeout(() => setFilter(cur => ({...cur, q: trimmed, offset: 0})), 200);
    return () => window.clearTimeout(timer);
  }, [searchInput, filter.q]);

  useEffect(() => {
    let cancelled = false;
    const query = new URLSearchParams({q: filter.q, status: filter.status, offset: String(filter.offset)});
    api<PageRows<CaseSummary> & {counts?: CaseCounts}>(root + "/disputes?" + query)
      .then(data => {if (!cancelled) setRows(data);})
      .catch(err => {if (!cancelled) onError(errorMessage(err));});
    return () => {cancelled = true;};
  }, [filter, revision, onError]);

  const counts = rows?.counts ?? {
    total: rows?.items.length ?? 0,
    open: rows?.items.filter(r => r.status === "open").length ?? 0,
    needs_action: rows?.items.filter(r => r.status === "open").length ?? 0,
    resolved: rows?.items.filter(r => r.status === "resolved").length ?? 0,
    closed_paid: rows?.items.filter(r => r.status === "closed_paid").length ?? 0,
  };
  const settledTotal = counts.resolved + counts.closed_paid;
  const setStatus = (next: string) => setFilter(cur => ({...cur, status: cur.status === next && next !== "all" ? "all" : next, offset: 0}));

  return <div className="dc-workspace">
    <div className="wb-kpis" role="group" aria-label="Dispute summary">
      <button type="button" className="wb-kpi is-highlight" aria-pressed={filter.status === "all"} onClick={() => setStatus("all")}>
        <div className="wb-kpi-top"><span>Total complaints</span><span className="wb-kpi-icon"><Scale size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? counts.total : "—"}</div>
        <div className="wb-kpi-sub"><span>All buyer &amp; invoice disputes</span></div>
      </button>
      <button type="button" className="wb-kpi is-violet" aria-pressed={filter.status === "open"} onClick={() => setStatus("open")}>
        <div className="wb-kpi-top"><span>Open cases</span><span className="wb-kpi-icon"><Clock size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? counts.open : "—"}</div>
        <div className="wb-kpi-sub"><span>Active investigation queue</span></div>
      </button>
      <button type="button" className="wb-kpi is-warn" aria-pressed={filter.status === "needs_action"} onClick={() => setStatus("needs_action")}>
        <div className="wb-kpi-top"><span>Needs evidence / review</span><span className="wb-kpi-icon"><AlertTriangle size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? counts.needs_action : "—"}</div>
        <div className="wb-kpi-sub"><span>Missing docs or pending review</span></div>
      </button>
      <button type="button" className="wb-kpi is-rose" aria-pressed={filter.status === "resolved"} onClick={() => setStatus("resolved")}>
        <div className="wb-kpi-top"><span>Resolved &amp; paid</span><span className="wb-kpi-icon"><CheckCircle2 size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? settledTotal : "—"}</div>
        <div className="wb-kpi-sub"><span>{counts.resolved} resolved · {counts.closed_paid} paid</span></div>
      </button>
    </div>

    {editor && composing && <NewDisputePanel onClose={() => setComposing(false)} onError={onError}
      onOpenExisting={id => {setComposing(false); selectCase(id);}}
      done={id => {setComposing(false); selectCase(id); refresh(v => v + 1); onNotice("Dispute complaint saved.");}}/>}

    <section className="wb-panel" aria-label="Dispute queue">
      <div className="wb-panel-head">
        <div>
          <span className="eyebrow">COMPLAINT QUEUE</span>
          <h2>Buyer disputes &amp; objections</h2>
          <p>Click any row to inspect the conversation thread, verify proof, run checks, or send approved replies.</p>
        </div>
        <div className="actions">
          <button type="button" className="secondary wb-btn-sm" onClick={() => refresh(v => v + 1)}>
            <RefreshCw size={14}/> Refresh
          </button>
          {editor && <button type="button" className="wb-btn-sm" aria-expanded={composing} onClick={() => setComposing(v => !v)}>
            {composing ? <><X size={14}/> Close form</> : <><Plus size={14}/> New dispute</>}
          </button>}
        </div>
      </div>

      <div className="wb-toolbar">
        <div className="dc-search">
          <Search size={15} aria-hidden="true"/>
          <input type="search" aria-label="Search invoice number or buyer" value={searchInput}
            placeholder="Search invoice number or buyer…" maxLength={120}
            onChange={e => setSearchInput(e.target.value)}/>
        </div>
        <div className="wb-filter-pills" role="group" aria-label="Status filter">
          {([
            ["all", `All (${counts.total})`],
            ["open", `Open (${counts.open})`],
            ["needs_action", `Needs review (${counts.needs_action})`],
            ["resolved", `Resolved (${counts.resolved})`],
            ["closed_paid", `Paid (${counts.closed_paid})`],
          ] as const).map(([key, text]) => <button key={key} type="button" className="wb-filter-pill"
            aria-pressed={filter.status === key} onClick={() => setFilter(cur => ({...cur, status: key, offset: 0}))}>{text}</button>)}
        </div>
      </div>

      {!rows && <div className="wb-empty" role="status">Loading disputes…</div>}

      {rows && rows.items.length === 0 && <div className="wb-empty">
        <Scale size={24} aria-hidden="true"/>
        <strong>{counts.total ? "No matching disputes" : "No disputes recorded yet"}</strong>
        <p>{counts.total
          ? "Try a different search or filter pill."
          : "Buyer complaints filed in the Buyer Portal, rejected AP submissions, and recorded objections appear here."}</p>
        {!counts.total && editor && !composing && <button type="button" onClick={() => setComposing(true)}>
          <Plus size={15}/> Record your first dispute
        </button>}
      </div>}

      {rows && rows.items.length > 0 && <div className="wb-list">
        {rows.items.map(row => {
          const isOpen = caseId === row.id;
          const verified = row.verified_required ?? 0;
          const totalReq = row.required_total ?? 3;
          const pct = Math.round((verified / totalReq) * 100);
          const orbTone = row.status !== "open" ? ""
            : (row.pending_evidence || 0) > 0 || (row.pending_approvals || 0) > 0 ? " is-rose"
              : verified < totalReq ? " is-amber" : " is-violet";

          return <article className={"dc-row" + (isOpen ? " is-open" : "")} key={row.id}>
            <div className="dc-row-summary" onClick={() => selectCase(isOpen ? "" : row.id)}>
              <span className={"dc-orb" + orbTone} aria-hidden="true"><Scale size={17}/></span>

              <div className="dc-main">
                <div className="dc-title-line">
                  <button type="button" className="dc-title-btn" aria-expanded={isOpen}
                    onClick={e => {e.stopPropagation(); selectCase(isOpen ? "" : row.id);}}>
                    Invoice {row.invoice_number}
                  </button>
                  <span className="dc-tag">{categoryText(row.category)}</span>
                </div>
                <div className="dc-subline">
                  <strong>{row.buyer}</strong>
                  <span>Opened {shortDate(row.opened_at)}</span>
                  {(row.source_count || 0) > 1 && <span className="dc-tag"><MessageSquare size={11}/> {row.source_count}</span>}
                </div>
              </div>

              <div className="dc-mid">
                {row.latest_statement && <p className="dc-snippet">{row.latest_statement}</p>}
                <div className="dc-meter-row">
                  <span className="dc-meter" aria-hidden="true"><i style={{width: `${pct}%`}}/></span>
                  <span>{verified}/{totalReq} required docs</span>
                  {(row.pending_evidence || 0) > 0 && <span className="dc-tag is-amber">{row.pending_evidence} upload{row.pending_evidence === 1 ? "" : "s"} to verify</span>}
                  {(row.pending_approvals || 0) > 0 && <span className="dc-tag is-violet">{row.pending_approvals} approval{row.pending_approvals === 1 ? "" : "s"}</span>}
                  {(row.open_requests || 0) > 0 && row.status === "open" && <span className="dc-tag">Waiting on buyer</span>}
                </div>
              </div>

              <div className="dc-amount">
                <small>{row.balance_minor > 0 ? "Outstanding" : "Cleared"}</small>
                <strong>{money(row.balance_minor, row.currency)}</strong>
              </div>

              <div className="dc-actions" onClick={e => e.stopPropagation()}>
                <StatusBadge tone={statusTone(row.status)}>{label(row.status)}</StatusBadge>
                <button type="button" className="secondary wb-toggle-btn" aria-expanded={isOpen}
                  onClick={() => selectCase(isOpen ? "" : row.id)}>
                  {isOpen ? "Hide" : "Details"} <ChevronDown size={14} className="wb-chevron"/>
                </button>
              </div>
            </div>

            {isOpen && <div className="dc-drawer">
              <CaseWorkspace key={row.id} id={row.id} editor={editor} onError={onError} onNotice={onNotice}
                review={review} onClose={() => selectCase("")} onMutated={() => refresh(v => v + 1)}/>
            </div>}
          </article>;
        })}
      </div>}

      {(filter.offset > 0 || rows?.has_more) && <div className="wb-panel-footer">
        <span>Page {filter.offset / 50 + 1}</span>
        <div className="actions">
          <button type="button" className="secondary wb-btn-sm" disabled={!filter.offset}
            onClick={() => setFilter(cur => ({...cur, offset: Math.max(0, cur.offset - 50)}))}>Previous</button>
          <button type="button" className="secondary wb-btn-sm" disabled={!rows?.has_more}
            onClick={() => setFilter(cur => ({...cur, offset: cur.offset + 50}))}>Next</button>
        </div>
      </div>}
    </section>
  </div>;
}

type InvoiceOption = {
  id: string; number: string; buyer: string; balance_minor?: number;
  currency?: string; due_date?: string | null; dispute_id?: string | null; dispute_status?: string | null;
};

function NewDisputePanel({done, onClose, onOpenExisting, onError}: {
  done: (id: string) => void; onClose: () => void; onOpenExisting: (id: string) => void; onError: (value: string) => void;
}) {
  const [options, setOptions] = useState<InvoiceOption[]>();
  const [buyerFilter, setBuyerFilter] = useState("");
  const [searchText, setSearchText] = useState("");
  const [invoiceId, setInvoiceId] = useState("");
  const [statement, setStatement] = useState(() => complaintDraft("amount"));
  const lastDraftRef = useRef(statement);
  const [busy, setBusy] = useState(false);
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [emailImport, setEmailImport] = useState(false);
  const [category, setCategory] = useState<string>("amount");

  useEffect(() => {
    let active = true;
    api<InvoiceOption[]>(root + "/invoice-options")
      .then(result => {if (active) setOptions(result);})
      .catch(err => {if (active) onError(errorMessage(err));});
    return () => {active = false;};
  }, [onError]);

  const buyers = Array.from(new Set((options ?? []).map(item => item.buyer))).sort((a, b) => a.localeCompare(b));
  const needle = searchText.trim().toLowerCase();
  const filteredOptions = (options ?? []).filter(item => {
    if (buyerFilter && item.buyer !== buyerFilter) return false;
    if (!needle) return true;
    return item.buyer.toLowerCase().includes(needle) || item.number.toLowerCase().includes(needle);
  });
  const selectedInvoice = (options ?? []).find(item => item.id === invoiceId);
  const alreadyOpen = !!(selectedInvoice?.dispute_id && selectedInvoice.dispute_status === "open");
  const isCustomText = statement.trim().length > 0 && statement !== lastDraftRef.current;

  function applyDraft(nextCategory: string, nextInvoice?: InvoiceOption, force = false) {
    if (!force && statement.trim() !== "" && statement !== lastDraftRef.current) return;
    const draft = complaintDraft(nextCategory, nextInvoice?.number, nextInvoice?.buyer);
    lastDraftRef.current = draft;
    setStatement(draft);
  }

  function pickCategory(nextCategory: string) {
    setCategory(nextCategory);
    applyDraft(nextCategory, selectedInvoice, true);
  }

  function pickInvoice(row: InvoiceOption) {
    setInvoiceId(row.id);
    applyDraft(category, row, false);
  }

  async function run(action: () => Promise<void>) {
    setBusy(true); onError("");
    try {await action();} catch (err) {onError(errorMessage(err));} finally {setBusy(false);}
  }

  return <section className="wb-panel" aria-label="Record dispute or import email">
    <div className="wb-panel-head">
      <div>
        <span className="eyebrow">NEW COMPLAINT</span>
        <h2>Record a buyer objection or import email</h2>
        <p>Log an offline complaint or import an original .eml message tied to any saved invoice.</p>
      </div>
      <button type="button" className="text-button" aria-label="Close new dispute form" onClick={onClose}><X size={18}/></button>
    </div>
    <form className="wb-panel-body" onSubmit={event => {
      event.preventDefault();
      if (!invoiceId) return;
      const form = event.currentTarget;
      const data = new FormData(form);
      void run(async () => {
        const response = emailImport
          ? await api<{id: string}>(root + "/invoices/" + invoiceId + "/import-email?confirmed_context=true", "POST", data.get("email") as File)
          : await api<{id: string}>(root + "/disputes", "POST", {
            invoice_id: invoiceId, statement: statement.trim(),
            request_id: requestId, category,
          });
        form.reset();
        const resetDraft = complaintDraft("amount");
        lastDraftRef.current = resetDraft;
        setStatement(resetDraft);
        setInvoiceId("");
        setRequestId(crypto.randomUUID());
        done(response.id);
      });
    }}>
      <div className="dc-composer-tabs" role="group" aria-label="Complaint source">
        <button type="button" aria-pressed={!emailImport} onClick={() => setEmailImport(false)}>
          Record objection
        </button>
        <button type="button" aria-pressed={emailImport} onClick={() => setEmailImport(true)}>
          <Mail size={13}/> Import email (.eml)
        </button>
      </div>

      <section className="dc-picker-card" aria-label="Select buyer and invoice">
        <div className="dc-picker-head">
          <div className="dc-picker-title">
            <span className="dc-section-label" style={{margin: 0}}>Select buyer &amp; invoice</span>
            <span className="count-pill">{options ? `${filteredOptions.length} of ${options.length}` : "Loading…"}</span>
          </div>
          <div className="dc-search" style={{maxWidth: "21rem"}}>
            <Search size={15} aria-hidden="true"/>
            <input type="search" value={searchText} disabled={!options || busy}
              aria-label="Search buyers or invoices"
              placeholder="Search buyer or invoice…"
              onChange={e => setSearchText(e.target.value)}/>
          </div>
        </div>

        {buyers.length > 1 && <div className="dc-picker-buyers" role="group" aria-label="Filter by buyer">
          <button type="button" className={"dc-topic-chip" + (!buyerFilter ? " is-active" : "")}
            onClick={() => setBuyerFilter("")}>All buyers ({buyers.length})</button>
          {buyers.map(name => <button key={name} type="button"
            className={"dc-topic-chip" + (buyerFilter === name ? " is-active" : "")}
            onClick={() => setBuyerFilter(cur => cur === name ? "" : name)}>{name}</button>)}
        </div>}

        <div className="dc-picker-list" role="group" aria-label="Saved invoices">
          {!options && <div className="wb-empty" style={{padding: "1.25rem"}} role="status">Loading buyers &amp; invoices…</div>}
          {options && filteredOptions.length === 0 && <div className="wb-empty" style={{padding: "1.25rem"}}>
            <strong>No matching invoices</strong>
            <p>Try a different buyer name or invoice number.</p>
          </div>}
          {filteredOptions.map(row => {
            const selected = invoiceId === row.id;
            return <button key={row.id} type="button" className="dc-picker-item"
              aria-pressed={selected} onClick={() => pickInvoice(row)}>
              <span className="dc-picker-radio" aria-hidden="true">{selected && <Check size={11}/>}</span>
              <span className="dc-picker-meta">
                <strong>
                  <span>Invoice {row.number}</span>
                  <span className="dc-tag">{row.buyer}</span>
                </strong>
                <small>{row.due_date ? `Due ${row.due_date}` : "No due date"}</small>
              </span>
              {row.dispute_status && (
                <StatusBadge tone={row.dispute_status === "open" ? "warning" : "success"}>
                  {row.dispute_status === "open" ? "Open dispute" : label(row.dispute_status)}
                </StatusBadge>
              )}
              {row.balance_minor !== undefined && <span className="dc-picker-bal">
                <strong>{money(row.balance_minor, row.currency || "INR")}</strong>
                <small>{row.balance_minor > 0 ? "Balance" : "Settled"}</small>
              </span>}
            </button>;
          })}
        </div>
      </section>

      {alreadyOpen && <div className="dc-notice" style={{display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: ".5rem"}}>
        <span>This invoice already has an open dispute. Open it to review the thread or add a note.</span>
        <button type="button" className="secondary wb-btn-sm" onClick={() => onOpenExisting(selectedInvoice!.dispute_id!)}>
          Open existing dispute
        </button>
      </div>}

      {!emailImport && <div>
        <span className="dc-section-label">Complaint category</span>
        <div className="dc-topic-chips" role="group" aria-label="Complaint category">
          {complaintCategories.map(opt => <button key={opt.key} type="button"
            className={"dc-topic-chip" + (category === opt.key ? " is-active" : "")}
            aria-pressed={category === opt.key} onClick={() => pickCategory(opt.key)}>{opt.label}</button>)}
        </div>
      </div>}

      {emailImport ? <div className="dc-form-box">
        <label>Original email (.eml, up to 5 MB)
          <input type="file" name="email" accept=".eml,message/rfc822" required/>
        </label>
        <label className="dc-checkbox-row">
          <input type="checkbox" required/>
          I verified this buyer&apos;s sender identity and the invoice context. Email headers alone do not prove identity.
        </label>
      </div> : <div>
        <div className="dc-draft-head">
          <label htmlFor="dc-statement" style={{margin: 0, fontSize: ".83rem"}}>What did the buyer dispute?</label>
          <div className="actions" style={{gap: ".45rem"}}>
            <span className="dc-draft-hint">
              {isCustomText ? "Edited" : "Sample draft — edit the bracketed details"}
            </span>
            <button type="button" className="dc-draft-btn"
              onClick={() => applyDraft(category, selectedInvoice, true)}>
              <Sparkles size={12}/> Reset draft
            </button>
          </div>
        </div>
        <textarea id="dc-statement" name="statement" required minLength={3} maxLength={4000} rows={3} value={statement}
          onChange={e => setStatement(e.target.value)}
          placeholder="Describe the buyer's complaint…"
          style={{width: "100%", padding: ".65rem .75rem", border: "1px solid #cbdad2", borderRadius: ".6rem", font: "inherit", fontSize: ".88rem", resize: "vertical"}}/>
      </div>}

      <div className="actions">
        <button disabled={busy || !invoiceId}>{busy ? "Saving…" : "Save dispute"}</button>
        <button type="button" className="secondary" disabled={busy} onClick={onClose}>Cancel</button>
      </div>
    </form>
  </section>;
}

type InnerTab = "overview" | "evidence" | "investigation" | "actions";

function CaseWorkspace({id, editor, onError, onNotice, review, onClose, onMutated}: {
  id: string; editor: boolean; onError: (value: string) => void; onNotice: (value: string) => void;
  review: () => void; onClose: () => void; onMutated: () => void;
}) {
  const [data, setData] = useState<CaseDetail>();
  const [innerTab, setInnerTab] = useState<InnerTab>("overview");
  const [busy, setBusy] = useState(false);
  const [proposalId, setProposalId] = useState(() => crypto.randomUUID());
  const [proposalKind, setProposalKind] = useState("corrective_action");
  const [proposalMsg, setProposalMsg] = useState("");
  const [consent, setConsent] = useState(false);
  const base = root + "/disputes/" + id;

  useEffect(() => {
    let active = true;
    api<CaseDetail>(base).then(value => {if (active) setData(value);})
      .catch(err => {if (active) onError(errorMessage(err));});
    return () => {active = false;};
  }, [base, onError]);

  async function act(action: () => Promise<unknown>, success: string) {
    setBusy(true); onError(""); onNotice("");
    try {
      await action();
      setData(await api<CaseDetail>(base));
      onMutated();
      onNotice(success);
    } catch (err) {
      onError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <div className="wb-ledger-card"><div className="wb-empty" role="status">Loading case details…</div></div>;

  const edit = editor && data.status === "open";
  const hasResolution = data.evidence.some(row => row.kind === "resolution" && row.review_state === "verified");
  const uploadedFiles = data.evidence.filter(row => row.pages || row.id.startsWith("document:"));
  const pendingUploads = uploadedFiles.filter(row => row.review_state === "pending").length;
  const threadItems = [
    ...data.sources.map(src => ({
      id: "s:" + src.id,
      tone: "is-buyer" as const,
      title: channelText(src.channel),
      tag: categoryText(src.category),
      body: src.assertion,
      at: src.received_at,
    })),
    ...(data.replies ?? []).map(rep => ({
      id: "r:" + rep.id,
      tone: "is-supplier" as const,
      title: "Sent to Buyer Portal",
      tag: "Approved reply",
      body: rep.body,
      at: rep.sent_at ?? 0,
    })),
  ].sort((a, b) => a.at - b.at);

  return <section className="wb-ledger-card" aria-label={`Invoice ${data.invoice.number} workspace`}>
    <div className="wb-ledger-head">
      <div className="wb-ledger-title-group">
        <h3>Invoice {data.invoice.number} · {data.buyer}</h3>
        <StatusBadge tone={statusTone(data.status)}>{label(data.status)}</StatusBadge>
      </div>
      <div className="actions">
        <button type="button" className="secondary wb-btn-sm" onClick={review}>
          <ClipboardCheck size={14}/> Approvals{(data.approvals?.filter(a => a.state === "pending").length ?? 0) > 0 && ` (${data.approvals!.filter(a => a.state === "pending").length})`}
        </button>
        <button type="button" className="secondary wb-btn-sm" onClick={onClose}><X size={14}/> Close</button>
      </div>
    </div>

    <dl className="wb-ledger-stats">
      <div className="wb-ledger-stat"><dt>Invoice total</dt><dd>{money(data.invoice.total_minor, data.invoice.currency)}</dd></div>
      <div className="wb-ledger-stat"><dt>Paid on ledger</dt><dd>{money(data.invoice.paid_minor, data.invoice.currency)}</dd></div>
      <div className="wb-ledger-stat is-due"><dt>Outstanding principal</dt><dd>{money(data.invoice.balance_minor, data.invoice.currency)}</dd></div>
      <div className="wb-ledger-stat"><dt>Invoice due date</dt><dd>{data.invoice.due_date || "Not specified"}</dd></div>
    </dl>

    <div className="dc-inner-tabs" role="group" aria-label="Case sections">
      <button type="button" aria-pressed={innerTab === "overview"} onClick={() => setInnerTab("overview")}>
        <MessageSquare size={14}/> Overview &amp; thread <span className="dc-tab-badge">{threadItems.length}</span>
      </button>
      <button type="button" aria-pressed={innerTab === "evidence"} onClick={() => setInnerTab("evidence")}>
        <FolderOpen size={14}/> Evidence &amp; requests <span className="dc-tab-badge">{pendingUploads || uploadedFiles.length}</span>
      </button>
      <button type="button" aria-pressed={innerTab === "investigation"} onClick={() => setInnerTab("investigation")}>
        <Bot size={14}/> Investigation <span className="dc-tab-badge">{data.runs.length}</span>
      </button>
      <button type="button" aria-pressed={innerTab === "actions"} onClick={() => setInnerTab("actions")}>
        <ClipboardCheck size={14}/> Actions &amp; timeline
      </button>
    </div>

    <div className="wb-panel-body dc-pane" key={innerTab}>
      {innerTab === "overview" && <div className="dc-two-col">
        <div style={{display: "grid", gap: ".75rem"}}>
          <p className="dc-section-label">Complaint conversation ({threadItems.length})</p>
          {threadItems.length === 0 ? <p style={{margin: 0, fontSize: ".85rem"}}>No complaint statements recorded yet.</p>
            : <div className="dc-thread">
              {threadItems.map(item => <article key={item.id} className={`dc-msg ${item.tone}`}>
                <div className="dc-msg-head">
                  <div className="actions" style={{gap: ".4rem"}}>
                    <strong>{item.title}</strong>
                    <span className="dc-tag">{item.tag}</span>
                  </div>
                  <time>{item.at ? time(item.at) : "Sent"}</time>
                </div>
                <p className="dc-msg-body">{item.body}</p>
              </article>)}
            </div>}
          {edit && <div>
            <button type="button" className="secondary wb-btn-sm" onClick={() => setInnerTab("actions")}>
              <Send size={13}/> Prepare approved buyer reply
            </button>
          </div>}
        </div>

        <SnapshotFacts data={data}/>
      </div>}

      {innerTab === "evidence" && <div style={{display: "grid", gap: "1rem"}}>
        <div>
          <p className="dc-section-label">Evidence checklist</p>
          <div className="dc-checklist">
            {data.requests.map(row => <div key={row.kind} className={"dc-check-item" + (row.fulfilled_at ? " is-verified" : "")}>
              <div className="dc-check-top">
                <strong>{kinds[row.kind]}</strong>
                <StatusBadge tone={row.fulfilled_at ? "success" : row.sent_at ? "warning" : "neutral"}>
                  {row.fulfilled_at ? "Verified" : row.sent_at ? "Requested" : "Needed"}
                </StatusBadge>
              </div>
              {edit && !row.fulfilled_at && !row.sent_at && <div>
                <button type="button" className="secondary wb-btn-sm" disabled={busy}
                  onClick={() => void act(() => api(base + "/requests/" + row.id + "/send", "POST"),
                    "Document request delivered to the Buyer Portal.")}>
                  <Send size={13}/> Request from buyer
                </button>
              </div>}
            </div>)}
          </div>
        </div>

        {edit && <div className="dc-two-col">
          <form className="dc-form-box" onSubmit={event => {
            event.preventDefault();
            const form = event.currentTarget;
            const values = new FormData(form);
            const file = values.get("file");
            if (file instanceof File && file.size > 0) {
              const query = new URLSearchParams({kind: String(values.get("kind")), filename: file.name});
              void act(async () => {await api(base + "/evidence?" + query, "POST", file); form.reset();},
                "Evidence uploaded for review.");
            }
          }}>
            <span className="dc-section-label" style={{margin: 0}}><Upload size={13}/> Upload evidence</span>
            <label>Document type
              <select name="kind">{Object.entries(kinds).map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select>
            </label>
            <label>File (PDF, PNG, JPEG or WebP · max 5 MB)
              <input name="file" required type="file" accept="application/pdf,image/png,image/jpeg,image/webp"/>
            </label>
            <div><button disabled={busy} className="wb-btn-sm"><Upload size={13}/> Upload evidence</button></div>
          </form>

          <form className="dc-form-box" onSubmit={event => {
            event.preventDefault();
            const kind = new FormData(event.currentTarget).get("kind");
            void act(() => api(base + "/requests", "POST", {kind}), "Evidence request added to checklist.");
          }}>
            <span className="dc-section-label" style={{margin: 0}}><Plus size={13}/> Request another document</span>
            <label>Document type
              <select name="kind">{Object.entries(kinds).map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select>
            </label>
            <div><button className="secondary wb-btn-sm" disabled={busy}>Add to checklist</button></div>
          </form>
        </div>}

        <div style={{display: "grid", gap: ".7rem"}}>
          <p className="dc-section-label" style={{margin: 0}}>Uploaded &amp; linked files ({uploadedFiles.length})</p>
          {uploadedFiles.length === 0 && <p style={{margin: 0, fontSize: ".85rem"}}>No files attached to this dispute yet.</p>}
          {uploadedFiles.map(row => <article key={row.id} className="dc-ev-card">
            <div className="dc-ev-head">
              <div>
                <strong>{row.label}</strong>
                <small>{kinds[row.kind as Kind] ?? label(row.kind)}{row.facts.page ? ` · Page ${row.facts.page}` : ""}</small>
              </div>
              <div className="actions">
                <StatusBadge tone={statusTone(row.review_state)}>{label(row.review_state)}</StatusBadge>
                {edit && row.pages && !row.label.endsWith(".eml") && <button type="button" className="secondary wb-btn-sm" disabled={busy}
                  onClick={() => void act(() => api(base + "/analyze", "POST", {
                    request_id: crypto.randomUUID(), evidence_id: row.id, provider_consent: consent,
                  }), "Document extraction queued. Check Investigation tab after worker runs.")}>
                  <Sparkles size={13}/> Extract fields
                </button>}
                <button type="button" className="secondary wb-btn-sm" onClick={() => {
                  const original = row.id.startsWith("document:");
                  void download(base + "/evidence/" + (original ? row.id.slice(9) + "?original=true" : row.id), row.label)
                    .catch(err => onError(errorMessage(err)));
                }}><Download size={13}/> Download</button>
              </div>
            </div>
            {row.facts.note && <p style={{margin: 0, fontSize: ".84rem"}}>{row.facts.note}</p>}
            {row.extraction?.issues?.map((issue, i) => <p key={i} className="dc-callout is-warn">{issue}</p>)}
            {row.extraction?.citations && <details className="dc-disclosure"><summary>Extracted suggestions and source quotes</summary>
              <div style={{display: "grid", gap: ".4rem", paddingTop: ".5rem"}}>
                {Object.entries(row.extraction.citations).map(([field, cite]) => <div key={field} className="dc-finding-item">
                  <strong>{label(field)}: {row.extraction?.fields?.[field]}</strong>
                  <small>Page {cite.page}: “{cite.quote}”</small>
                </div>)}
              </div>
            </details>}
            {row.extraction?.pages && <details className="dc-disclosure"><summary>Extracted page text</summary>
              {row.extraction.pages.map((text, idx) => <div key={idx} style={{paddingTop: ".45rem"}}>
                <strong style={{fontSize: ".8rem"}}>Page {idx + 1}</strong>
                <pre style={{margin: ".25rem 0 0", fontSize: ".8rem", whiteSpace: "pre-wrap"}}>{text}</pre>
              </div>)}
            </details>}
            {edit && row.pages && <EvidenceReviewForm key={row.reviewed_at || row.review_state} row={row} busy={busy}
              save={body => void act(() => api(base + "/evidence/" + row.id + "/review", "POST", body), "Evidence review saved.")}/>}
          </article>)}
        </div>
      </div>}

      {innerTab === "investigation" && <div style={{display: "grid", gap: ".95rem"}}>
        <div className="dc-form-box">
          <div className="dc-ev-head">
            <div>
              <strong style={{fontSize: ".9rem", color: "#13392b"}}>A10 · A11 · A12 investigation runs</strong>
              <small>Runs deterministic evidence checks, statutory compliance flags, and optional Groq draft suggestions.</small>
            </div>
            <button type="button" className="secondary wb-btn-sm" disabled={busy}
              onClick={() => void act(async () => {}, "Investigation status refreshed.")}>
              <RefreshCw size={13}/> Refresh status
            </button>
          </div>
          {edit && <>
            <label className="dc-checkbox-row">
              <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)}/>
              Allow Groq to analyse this case and extracted text to suggest findings and draft buyer replies for review.
            </label>
            <div><button disabled={busy} className="wb-btn-sm" onClick={() => void act(() => api(base + "/analyze", "POST", {
              request_id: crypto.randomUUID(), provider_consent: consent,
            }), "Investigation queued. Keep the local worker running, then refresh status.")}>
              <Bot size={14}/> Run investigation
            </button></div>
          </>}
        </div>

        {data.runs.length === 0 ? <p style={{margin: 0, fontSize: ".85rem"}}>No investigation runs recorded yet.</p>
          : data.runs.map(run => <article className="dc-run-card" key={run.id}>
            <div className="dc-run-head">
              <div className="actions" style={{gap: ".45rem"}}>
                <strong>{run.evidence_id ? "Document extraction" : "A10 · A11 · A12 investigation"}</strong>
                <StatusBadge tone={statusTone(run.state)}>{label(run.state)}</StatusBadge>
                {run.stale && <span className="dc-tag is-amber">Case changed</span>}
              </div>
              <small style={{color: "#547063", fontSize: ".75rem"}}>{time(run.created_at)}</small>
            </div>
            {run.result.error && <p className="dc-callout is-danger">{run.result.error}</p>}
            {run.result.trace && <div className="dc-trace-rail">
              {run.result.trace.map(step => <span key={step.agent} className="dc-trace-chip">
                {step.agent} · {label(step.status)}
              </span>)}
            </div>}
            {run.result.ai && <div className="dc-ai-box">
              <strong><Sparkles size={13} style={{verticalAlign: "middle", marginRight: ".3rem"}}/>AI suggestions · {run.result.ai.model} (requires review)</strong>
              {run.result.ai.observations.map((obs, idx) => <div key={idx} className="dc-finding-item">
                <strong>{obs.message}</strong>
                <small>Citations: {obs.citations.join(", ")}</small>
              </div>)}
              {run.result.ai.proposed_reply && <>
                <label style={{margin: 0, fontSize: ".8rem"}}>Suggested buyer reply
                  <textarea readOnly rows={3} value={run.result.ai.proposed_reply}
                    style={{width: "100%", marginTop: ".3rem", padding: ".55rem .7rem", borderRadius: ".55rem", border: "1px solid #d5cef0", background: "#fff"}}/>
                </label>
                {edit && <div><button type="button" className="secondary wb-btn-sm" onClick={() => {
                  setProposalKind("corrective_action");
                  setProposalMsg(run.result.ai!.proposed_reply);
                  setInnerTab("actions");
                }}>Use reply in proposal <ArrowRight size={13}/></button></div>}
              </>}
            </div>}
          </article>)}
      </div>}

      {innerTab === "actions" && <div className="dc-two-col">
        <div style={{display: "grid", gap: ".85rem"}}>
          <p className="dc-section-label" style={{margin: 0}}>Recovery action</p>
          <p className="dc-callout">{data.recommendation}</p>
          {edit ? <form className="dc-form-box" onSubmit={event => {
            event.preventDefault();
            const form = event.currentTarget;
            const body = new FormData(form);
            void act(async () => {
              await api(base + "/proposals", "POST", {
                request_id: proposalId,
                kind: proposalKind,
                explanation: body.get("explanation"),
                buyer_message: proposalKind === "corrective_action" ? proposalMsg : undefined,
              });
              form.reset();
              setProposalMsg("");
              setProposalId(crypto.randomUUID());
            }, "Proposal sent for workspace approval.");
          }}>
            <label>Action type
              <select name="kind" value={proposalKind} onChange={e => setProposalKind(e.target.value)}>
                <option value="corrective_action">Propose corrective reply to buyer</option>
                <option value="escalation">Prepare ODR recovery report</option>
                {hasResolution && <option value="close">Close after verified resolution</option>}
              </select>
            </label>
            <label>Internal note for reviewer
              <textarea name="explanation" minLength={3} maxLength={500} required placeholder="Explain why this action is recommended…"/>
            </label>
            {proposalKind === "corrective_action" && <label>Exact message to send to the buyer
              <textarea name="buyer_message" minLength={3} maxLength={1200} required value={proposalMsg}
                onChange={e => setProposalMsg(e.target.value)} placeholder="Write the buyer-facing reply…"/>
            </label>}
            <div className="actions">
              <button disabled={busy} className="wb-btn-sm"><ClipboardCheck size={14}/> Request approval</button>
              <button type="button" className="secondary wb-btn-sm" onClick={review}>Open approvals</button>
            </div>
          </form> : !editor && <p style={{margin: 0, fontSize: ".85rem"}}>Only editors can submit recovery proposals.</p>}
          {!hasResolution && edit && <p style={{margin: 0, fontSize: ".81rem", color: "#546f63"}}>
            Upload and verify a resolution confirmation document in Evidence to request formal closure. A cleared ledger balance closes the dispute automatically.
          </p>}
        </div>

        <div style={{display: "grid", gap: ".75rem"}}>
          <p className="dc-section-label" style={{margin: 0}}>Audit timeline ({data.timeline.length})</p>
          <ol className="dc-timeline">
            {data.timeline.map((ev, idx) => <li key={`${ev.time}-${idx}`}>
              <strong>{label(ev.action)}</strong>
              <small>{time(ev.time)}</small>
              <p>{ev.note}</p>
            </li>)}
          </ol>
        </div>
      </div>}
    </div>
  </section>;
}

function EvidenceReviewForm({row, busy, save}: {row: Evidence; busy: boolean; save: (body: Record<string, unknown>) => void}) {
  const [decision, setDecision] = useState("verified");
  const [useSuggestions, setUseSuggestions] = useState(false);
  const suggestions = row.extraction?.fields || {};
  const facts = useSuggestions ? {...row.facts, ...suggestions,
    date: suggestions.document_date || row.facts.date,
    page: row.extraction?.citations?.reference?.page || row.extraction?.citations?.total?.page || 1,
    total_minor: suggestions.total && Number.isFinite(Number(suggestions.total)) ? Math.round(Number(suggestions.total) * 100) : row.facts.total_minor,
  } : row.facts;

  return <details className="dc-disclosure">
    <summary>Review &amp; verify document</summary>
    <div className="dc-form-box" style={{marginTop: ".55rem"}}>
      {Object.keys(suggestions).length > 0 && <label className="dc-checkbox-row">
        <input type="checkbox" checked={useSuggestions} onChange={e => setUseSuggestions(e.target.checked)}/>
        Fill fields from extracted suggestions (check each value against its source page before verifying).
      </label>}
      <form key={String(useSuggestions)} style={{display: "grid", gap: ".7rem"}} onSubmit={event => {
        event.preventDefault();
        const raw = Object.fromEntries(new FormData(event.currentTarget));
        save({...raw, ...(raw.page ? {page: Number(raw.page)} : {})});
      }}>
        <div className="form-grid">
          <label>Decision
            <select name="decision" value={decision} onChange={e => setDecision(e.target.value)}>
              <option value="verified">Verify</option>
              <option value="rejected">Reject</option>
            </select>
          </label>
          {decision === "verified" && <label>Cited page
            <input name="page" type="number" min={1} max={row.pages} defaultValue={facts.page || 1} required/>
          </label>}
        </div>
        {decision === "verified" && <>
          {["purchase_order", "registration", "agreement", "delivery"].includes(row.kind) &&
            <label>{row.kind === "delivery" ? "Invoice number shown on delivery record" : "Document reference"}
              <input name="reference" defaultValue={facts.reference} required maxLength={120}/>
            </label>}
          {row.kind === "purchase_order" && <div className="form-grid">
            <label>PO total<input name="total" type="number" min="0.01" step="0.01" required defaultValue={facts.total_minor === undefined ? "" : facts.total_minor / 100}/></label>
            <label>Currency<input name="currency" maxLength={3} pattern="[A-Z]{3}" defaultValue={facts.currency || "INR"} required/></label>
          </div>}
          {["registration", "delivery", "agreement"].includes(row.kind) &&
            <label>{row.kind === "delivery" ? "Date on delivery or acceptance record" : row.kind === "registration" ? "Registration date" : "Contract date"}
              <input name="document_date" type="date" defaultValue={facts.date} required/>
            </label>}
          {row.kind === "delivery" && <label>Recorded acceptance
            <select name="delivery_outcome" defaultValue={facts.delivery_outcome || "unknown"}>
              <option value="unknown">Unclear</option><option value="accepted">Accepted</option>
              <option value="partial">Partial</option><option value="objected">Objected</option>
            </select>
          </label>}
          {row.kind === "registration" && <label>Documented classification
            <select name="classification" defaultValue={facts.classification || ""} required>
              <option value="">Select classification</option><option value="micro">Micro</option>
              <option value="small">Small</option><option value="medium">Medium</option><option value="unregistered">Unregistered</option>
            </select>
          </label>}
        </>}
        <label>Review note
          <textarea name="explanation" defaultValue={row.facts.note} minLength={3} maxLength={500} required/>
        </label>
        <div><button disabled={busy} className="wb-btn-sm">Save review</button></div>
      </form>
    </div>
  </details>;
}

function SnapshotFacts({data}: {data: Snapshot}) {
  const evidence = Object.fromEntries(data.evidence.map(row => [row.id, row]));
  const legal = Object.fromEntries(data.compliance.sources.map(row => [row.id, row]));
  const cite = (ids: string[]) => ids.map(id => id in evidence
    ? evidence[id].label + (evidence[id].facts.page ? ` · p. ${evidence[id].facts.page}` : "")
    : legal[id]?.version || id).join(" / ");

  return <div style={{display: "grid", gap: ".9rem"}}>
    <div>
      <p className="dc-section-label">Evidence findings ({data.findings.length})</p>
      {data.findings.length ? <ul className="dc-finding-list">
        {data.findings.map((row, idx) => <li key={`${row.code}-${idx}`} className="dc-finding-item">
          <strong>{row.message}</strong>
          <small>{cite(row.citations)}</small>
        </li>)}
      </ul> : <p className="dc-callout">No document comparison findings yet. Verify the PO and delivery proof in Evidence &amp; requests.</p>}
      <p style={{margin: ".5rem 0 0", fontSize: ".8rem", color: "#4c6a5d"}}>
        <strong>Missing for investigation:</strong> {data.missing.map(k => kinds[k]).join(", ") || "None"}
      </p>
    </div>

    <div>
      <p className="dc-section-label">Compliance &amp; interest check</p>
      <ul className="dc-finding-list">
        {data.compliance.flags.map((flag, idx) => <li key={idx} className="dc-finding-item">
          <div className="actions" style={{gap: ".4rem"}}>
            <StatusBadge tone={statusTone(flag.status)}>{label(flag.status)}</StatusBadge>
            <strong style={{flex: 1}}>{flag.message}</strong>
          </div>
          <small>{cite(flag.citations)}</small>
        </li>)}
      </ul>
      <p style={{margin: ".5rem 0 0", fontSize: ".8rem", color: "#4c6a5d"}}>
        <strong>Missing for compliance:</strong> {data.compliance_missing.map(k => kinds[k]).join(", ") || "None"}
      </p>
      <p style={{margin: ".35rem 0 0", fontSize: ".79rem", color: "#5c7569"}}>{data.compliance.interest_reason}</p>
    </div>
  </div>;
}

const complianceTopics = [
  "delayed payment", "RBI bank rate", "Udyam registration",
  "classification", "registration timing", "ODR",
];

function ComplianceCentre({onError}: {onError: (value: string) => void}) {
  const [catalog, setCatalog] = useState<LegalSource[]>([]);
  const [items, setItems] = useState<LegalSource[]>();
  const [indexMode, setIndexMode] = useState("local");
  const [query, setQuery] = useState("");
  const [originals, setOriginals] = useState(false);
  const [busy, setBusy] = useState(false);
  const [archive, setArchive] = useState<{id: string; url: string; status: string; sha256?: string; retrieved_at: string}[]>([]);

  useEffect(() => {
    api<{items: LegalSource[]}>(root + "/legal/sources").then(res => setCatalog(res.items)).catch(() => {});
    api<typeof archive>(root + "/legal/archive").then(setArchive).catch(err => onError(errorMessage(err)));
  }, [onError]);

  async function runSearch(term: string, searchOriginals = originals) {
    const clean = term.trim();
    if (clean.length < 2) {setItems(undefined); return;}
    setBusy(true); onError("");
    try {
      const res = await api<{items: LegalSource[]; index: string}>(
        root + "/legal?q=" + encodeURIComponent(clean) + "&originals=" + String(searchOriginals),
      );
      setItems(res.items);
      setIndexMode(res.index);
    } catch (err) {
      onError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const displayed = items ?? catalog;
  const archivedCount = archive.filter(row => row.status === "archived").length;

  return <div className="dc-workspace">
    <div className="wb-kpis" role="group" aria-label="Compliance summary">
      <div className="wb-kpi is-highlight">
        <div className="wb-kpi-top"><span>Reviewed sources</span><span className="wb-kpi-icon"><ShieldCheck size={16}/></span></div>
        <div className="wb-kpi-value">{catalog.length || "—"}</div>
        <div className="wb-kpi-sub"><span>MSMED, Udyam, RBI &amp; ODR</span></div>
      </div>
      <div className="wb-kpi is-violet">
        <div className="wb-kpi-top"><span>Archived originals</span><span className="wb-kpi-icon"><Archive size={16}/></span></div>
        <div className="wb-kpi-value">{archive.length ? archivedCount : "—"}</div>
        <div className="wb-kpi-sub"><span>SHA-256 verified snapshots</span></div>
      </div>
      <div className="wb-kpi is-warn">
        <div className="wb-kpi-top"><span>Interest calculation</span><span className="wb-kpi-icon"><AlertTriangle size={16}/></span></div>
        <div className="wb-kpi-value">Manual</div>
        <div className="wb-kpi-sub"><span>Requires qualified review</span></div>
      </div>
      <div className="wb-kpi is-rose">
        <div className="wb-kpi-top"><span>Search index</span><span className="wb-kpi-icon"><FileSearch size={16}/></span></div>
        <div className="wb-kpi-value" style={{textTransform: "capitalize"}}>{indexMode}</div>
        <div className="wb-kpi-sub"><span>Reviewed passages only</span></div>
      </div>
    </div>

    <section className="wb-panel" aria-label="Official guidance library">
      <div className="wb-panel-head">
        <div>
          <span className="eyebrow">STATUTORY REFERENCE</span>
          <h2>Official guidance library</h2>
          <p>Browse curated MSMED Act, Udyam, RBI, and ODR passages or search archived primary source PDFs.</p>
        </div>
        {items && <button type="button" className="secondary wb-btn-sm" onClick={() => {setQuery(""); setItems(undefined);}}>
          Show all reviewed ({catalog.length})
        </button>}
      </div>

      <form className="wb-toolbar" onSubmit={e => {e.preventDefault(); void runSearch(query, originals);}}>
        <div className="wb-toolbar-left">
          <label className="wb-search" style={{margin: 0}}>
            <Search size={16} aria-hidden="true"/>
            <input value={query} minLength={2} maxLength={200} placeholder="Search e.g. delayed payment bank rate…"
              onChange={e => setQuery(e.target.value)}/>
          </label>
          <select value={String(originals)} aria-label="Guidance library source" style={{width: "auto", minWidth: "12.5rem"}}
            onChange={e => {const next = e.target.value === "true"; setOriginals(next); if (query.trim().length >= 2) void runSearch(query, next);}}>
            <option value="false">Reviewed guidance</option>
            <option value="true">Archived official source text</option>
          </select>
          <button type="submit" className="wb-btn-sm" disabled={busy}><FileSearch size={14}/> Search</button>
        </div>
        <div className="dc-topic-chips">
          {complianceTopics.map(topic => <button key={topic} type="button" className="dc-topic-chip"
            onClick={() => {setQuery(topic); void runSearch(topic, originals);}}>{topic}</button>)}
        </div>
      </form>

      <div className="wb-panel-body">
        {displayed.length === 0 ? <div className="wb-empty">
          <FileSearch size={24}/>
          <strong>No passages matched</strong>
          <p>Try another keyword or reset to view all curated guidance sources.</p>
        </div> : <div className="dc-legal-grid">
          {displayed.map(row => <article key={row.id} className="dc-legal-card">
            <div className="dc-legal-meta">
              <span className="dc-tag is-mint">{row.version}</span>
              {row.effective_from && <span>Effective {row.effective_from}</span>}
            </div>
            <h3>{row.title}</h3>
            <p>{row.summary}</p>
            <details className="dc-disclosure">
              <summary>Integrity hash &amp; retrieval date</summary>
              <small style={{display: "block", marginTop: ".35rem", color: "#547063"}}>Accessed {row.retrieved_at.slice(0, 10)}</small>
              <code className="dc-hash" style={{display: "inline-block", marginTop: ".25rem"}}>{row.sha256}</code>
            </details>
            <div className="dc-legal-foot">
              <a className="dc-legal-link" href={row.url} target="_blank" rel="noreferrer">
                Open official source <ExternalLink size={13}/>
              </a>
            </div>
          </article>)}
        </div>}
      </div>
    </section>

    <section className="wb-panel" aria-label="Original source archive">
      <div className="wb-panel-head">
        <div>
          <span className="eyebrow">PRESERVED SNAPSHOTS</span>
          <h2>Original source archive ({archivedCount} archived)</h2>
          <p>Preserved source bytes and retrieval timestamps. Check later amendments before relying on any passage.</p>
        </div>
      </div>
      <div className="wb-panel-body">
        <div className="dc-legal-grid">
          {archive.map(row => <article className="dc-legal-card" key={row.id}>
            <div className="dc-ev-head">
              <StatusBadge tone={row.status === "archived" ? "success" : "warning"}>
                {row.status === "archived" ? "Archived" : "External only"}
              </StatusBadge>
              <small style={{color: "#547063"}}>{row.retrieved_at.slice(0, 10)}</small>
            </div>
            {row.sha256 && <code className="dc-hash">{row.sha256}</code>}
            <div className="dc-legal-foot">
              <a className="dc-legal-link" href={row.url} target="_blank" rel="noreferrer">Official source <ExternalLink size={13}/></a>
              {row.status === "archived" && <button type="button" className="secondary wb-btn-sm"
                onClick={() => void download(root + "/legal/archive/" + row.id, "official-source.pdf").catch(err => onError(errorMessage(err)))}>
                <Download size={13}/> Download
              </button>}
            </div>
          </article>)}
        </div>
      </div>
    </section>
  </div>;
}

function ApprovalQueue({reports, admin, editor, onError, onNotice, openCase}: {
  reports: boolean; admin: boolean; editor: boolean; onError: (value: string) => void;
  onNotice: (value: string) => void; openCase: (id: string) => void;
}) {
  const [rows, setRows] = useState<PageRows<Proposal> & {counts?: ApprovalCounts}>();
  const [selected, setSelected] = useState("");
  const [active, setActive] = useState<Review>();
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [revision, refresh] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let mounted = true;
    api<PageRows<Proposal> & {counts?: ApprovalCounts}>(root + "/approvals?offset=" + offset + (reports ? "&reports=true" : ""))
      .then(data => {if (mounted) setRows(data);})
      .catch(err => {if (mounted) onError(errorMessage(err));});
    return () => {mounted = false;};
  }, [reports, offset, revision, onError]);

  useEffect(() => {
    let mounted = true;
    setActive(undefined);
    if (selected) {
      api<Review>(root + "/approvals/" + selected)
        .then(data => {if (mounted) setActive(data);})
        .catch(err => {if (mounted) onError(errorMessage(err));});
    }
    return () => {mounted = false;};
  }, [selected, revision, onError]);

  async function decide(event: FormEvent<HTMLFormElement>, id: string) {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(event.currentTarget));
    setBusy(true); onError("");
    try {
      await api(root + "/approvals/" + id + "/decision", "POST", body);
      onNotice("Approval decision saved.");
    } catch (err) {
      onError(errorMessage(err));
    } finally {
      setBusy(false);
      refresh(v => v + 1);
    }
  }

  async function exportIndex(id: string) {
    try {
      const data = await api(root + "/approvals/" + id + "/report?format=index");
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
      const link = document.createElement("a");
      link.href = url; link.download = "evidence-index.json"; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      onError(errorMessage(err));
    }
  }

  async function sendCorrection(id: string) {
    setBusy(true); onError("");
    try {
      await api(root + "/approvals/" + id + "/send", "POST");
      onNotice("Approved message delivered to the Buyer Portal.");
    } catch (err) {
      onError(errorMessage(err));
    } finally {
      setBusy(false);
      refresh(v => v + 1);
    }
  }

  const counts = rows?.counts ?? {total: 0, pending: 0, approved: 0, rejected: 0, stale: 0};
  const q = search.trim().toLowerCase();
  const visible = (rows?.items ?? []).filter(row => {
    if (filter === "attention" && !["rejected", "stale"].includes(row.state)) return false;
    if (filter !== "all" && filter !== "attention" && row.state !== filter) return false;
    if (!q) return true;
    return [row.invoice_number, row.buyer, row.kind, row.state].some(v => v.toLowerCase().includes(q));
  });
  const setStatus = (next: string) => setFilter(cur => cur === next && next !== "all" ? "all" : next);

  return <div className="dc-workspace">
    <div className="wb-kpis" role="group" aria-label={reports ? "Report summary" : "Approval summary"}>
      <button type="button" className="wb-kpi is-highlight" aria-pressed={filter === "all"} onClick={() => setStatus("all")}>
        <div className="wb-kpi-top"><span>{reports ? "Total reports" : "Total proposals"}</span><span className="wb-kpi-icon"><FileCheck2 size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? counts.total : "—"}</div>
        <div className="wb-kpi-sub"><span>{reports ? "ODR escalation bundles" : "Submitted for review"}</span></div>
      </button>
      <button type="button" className="wb-kpi is-violet" aria-pressed={filter === "pending"} onClick={() => setStatus("pending")}>
        <div className="wb-kpi-top"><span>{reports ? "Awaiting approval" : "Pending decision"}</span><span className="wb-kpi-icon"><Clock size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? counts.pending : "—"}</div>
        <div className="wb-kpi-sub"><span>Owner / admin action</span></div>
      </button>
      <button type="button" className="wb-kpi is-warn" aria-pressed={filter === "approved"} onClick={() => setStatus("approved")}>
        <div className="wb-kpi-top"><span>{reports ? "Ready to export" : "Approved"}</span><span className="wb-kpi-icon"><CheckCircle2 size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? counts.approved : "—"}</div>
        <div className="wb-kpi-sub"><span>{reports ? "PDF, index & ZIP ready" : "Cleared for dispatch"}</span></div>
      </button>
      <button type="button" className="wb-kpi is-rose" aria-pressed={filter === "attention"} onClick={() => setStatus("attention")}>
        <div className="wb-kpi-top"><span>{reports ? "Out of date / rejected" : "Rejected / stale"}</span><span className="wb-kpi-icon"><XCircle size={16}/></span></div>
        <div className="wb-kpi-value">{rows ? counts.rejected + counts.stale : "—"}</div>
        <div className="wb-kpi-sub"><span>{counts.rejected} rejected · {counts.stale} stale</span></div>
      </button>
    </div>

    <section className="wb-panel" aria-label={reports ? "ODR recovery reports" : "Recovery proposals"}>
      <div className="wb-panel-head">
        <div>
          <span className="eyebrow">{reports ? "ESCALATION PACKAGES" : "GOVERNANCE QUEUE"}</span>
          <h2>{reports ? "ODR recovery reports" : "Recovery proposals & approvals"}</h2>
          <p>{reports
            ? "Click any report to download the PDF, evidence index JSON, or complete evidence ZIP package."
            : "Review case snapshots, approve or reject proposals, and send approved replies to buyers."}</p>
        </div>
        <button type="button" className="secondary wb-btn-sm" onClick={() => refresh(v => v + 1)}>
          <RefreshCw size={14}/> Refresh
        </button>
      </div>

      <div className="wb-toolbar">
        <div className="wb-toolbar-left">
          <label className="wb-search" style={{margin: 0}}>
            <Search size={16}/>
            <input value={search} placeholder="Search invoice, buyer, or action…" onChange={e => setSearch(e.target.value)}/>
          </label>
        </div>
        <div className="wb-filter-pills" role="group" aria-label="Filter proposals">
          {([
            ["all", `All (${counts.total})`],
            ["pending", `Pending (${counts.pending})`],
            ["approved", `Approved (${counts.approved})`],
            ["attention", `Rejected / stale (${counts.rejected + counts.stale})`],
          ] as const).map(([key, text]) => <button key={key} type="button" className="wb-filter-pill"
            aria-pressed={filter === key} onClick={() => setFilter(key)}>{text}</button>)}
        </div>
      </div>

      {!rows && <div className="wb-empty" role="status">Loading proposals…</div>}
      {rows && visible.length === 0 && <div className="wb-empty">
        <ClipboardCheck size={24}/>
        <strong>{counts.total ? "No matching records" : reports ? "No recovery reports yet" : "No proposals in queue"}</strong>
        <p>{counts.total
          ? "Try adjusting your search or filter pills."
          : "Prepare a corrective reply, closure request, or ODR recovery report from any open dispute."}</p>
      </div>}

      {rows && visible.length > 0 && <div className="wb-list">
        {visible.map(row => {
          const isOpen = selected === row.id;
          const orbTone = row.state === "pending" ? " is-violet" : ["rejected", "stale"].includes(row.state) ? " is-rose" : "";
          return <article className={"dc-row" + (isOpen ? " is-open" : "")} key={row.id}>
            <div className="dc-row-summary" onClick={() => setSelected(cur => cur === row.id ? "" : row.id)}>
              <span className={"dc-orb" + orbTone} aria-hidden="true">
                {reports ? <FileCheck2 size={17}/> : <ClipboardCheck size={17}/>}
              </span>
              <div className="dc-main">
                <div className="dc-title-line">
                  <button type="button" className="dc-title-btn" aria-expanded={isOpen}
                    onClick={e => {e.stopPropagation(); setSelected(cur => cur === row.id ? "" : row.id);}}>
                    Invoice {row.invoice_number} · {row.buyer}
                  </button>
                  <span className="dc-tag">{label(row.kind)}</span>
                </div>
                <div className="dc-subline">
                  <span>Requested {time(row.requested_at)}</span>
                  {row.sent_at && <span className="dc-tag is-mint">Sent to buyer</span>}
                </div>
              </div>
              <div className="dc-mid">
                <p className="dc-snippet">{row.decision_note || (row.state === "pending" ? "Awaiting workspace owner/admin review" : "Approved snapshot ready")}</p>
              </div>
              <div className="dc-amount">
                <small>Status</small>
                <StatusBadge tone={statusTone(row.state)}>{label(row.state)}</StatusBadge>
              </div>
              <div className="dc-actions" onClick={e => e.stopPropagation()}>
                <button type="button" className="secondary wb-toggle-btn" aria-expanded={isOpen}
                  onClick={() => setSelected(cur => cur === row.id ? "" : row.id)}>
                  {isOpen ? "Hide" : "Review"} <ChevronDown size={14} className="wb-chevron"/>
                </button>
              </div>
            </div>

            {isOpen && <div className="dc-drawer">
              {!active ? <div className="wb-ledger-card"><div className="wb-empty" role="status">Loading proposal snapshot…</div></div>
                : <section className="wb-ledger-card" aria-label={`${label(active.kind)} review`}>
                  <div className="wb-ledger-head">
                    <div className="wb-ledger-title-group">
                      <h3>{label(active.kind)} · Invoice {active.invoice_number}</h3>
                      <StatusBadge tone={statusTone(active.stale ? "stale" : active.state)}>
                        {active.stale ? "Stale" : label(active.state)}
                      </StatusBadge>
                    </div>
                    <div className="actions">
                      <button type="button" className="secondary wb-btn-sm" onClick={() => openCase(active.case_id)}>
                        Open dispute <ArrowRight size={13}/>
                      </button>
                      <button type="button" className="secondary wb-btn-sm" onClick={() => setSelected("")}><X size={14}/> Close</button>
                    </div>
                  </div>

                  <dl className="wb-ledger-stats">
                    <div className="wb-ledger-stat"><dt>Invoice total</dt><dd>{money(active.snapshot.invoice.total_minor, active.snapshot.invoice.currency)}</dd></div>
                    <div className="wb-ledger-stat"><dt>Paid on ledger</dt><dd>{money(active.snapshot.invoice.paid_minor, active.snapshot.invoice.currency)}</dd></div>
                    <div className="wb-ledger-stat is-due"><dt>Balance</dt><dd>{money(active.snapshot.invoice.balance_minor, active.snapshot.invoice.currency)}</dd></div>
                    <div className="wb-ledger-stat"><dt>Requested</dt><dd>{shortDate(active.requested_at)}</dd></div>
                  </dl>

                  <div className="wb-panel-body">
                    {active.stale && <p className="dc-callout is-danger">Case facts changed after this snapshot. Open the dispute to prepare a new proposal.</p>}
                    <div className="dc-msg">
                      <span className="dc-section-label" style={{margin: 0}}>Requested action</span>
                      <p className="dc-msg-body">{active.snapshot.proposal_note}</p>
                    </div>
                    {active.snapshot.buyer_message && <div className="dc-msg is-supplier">
                      <span className="dc-section-label" style={{margin: 0}}>Message to buyer</span>
                      <p className="dc-msg-body">{active.snapshot.buyer_message}</p>
                    </div>}
                    {active.decision_note && <p className="dc-callout"><strong>Decision note:</strong> {active.decision_note}</p>}
                    {active.sent_at && <p className="dc-notice">Delivered to Buyer Portal on {time(active.sent_at)}.</p>}

                    {editor && active.kind === "corrective_action" && active.state === "approved" && !active.stale && !active.sent_at &&
                      <div><button disabled={busy} onClick={() => void sendCorrection(active.id)}>
                        <Send size={14}/> Send approved message to buyer
                      </button></div>}

                    {!reports && active.state === "pending" && !active.stale && admin && <form className="dc-form-box" onSubmit={e => void decide(e, active.id)}>
                      <span className="dc-section-label" style={{margin: 0}}>Owner / admin decision</span>
                      <label>Decision
                        <select name="decision"><option value="approved">Approve</option><option value="rejected">Reject</option></select>
                      </label>
                      <label>Decision note
                        <textarea name="explanation" required minLength={3} maxLength={500} placeholder="Record the reason for approval or rejection…"/>
                      </label>
                      <div><button disabled={busy}>Save decision</button></div>
                    </form>}

                    {active.kind === "escalation" && active.state === "approved" && !active.stale && <div className="dc-export-grid">
                      <div className="dc-export-card">
                        <strong>Recovery report (PDF)</strong>
                        <small>Printable report with findings, balances, citations, and legal sources.</small>
                        <button type="button" className="wb-btn-sm" onClick={() => void download(root + "/approvals/" + active.id + "/report", `ODR-recovery-${active.invoice_number}.pdf`).catch(err => onError(errorMessage(err)))}>
                          <Download size={14}/> Download PDF
                        </button>
                      </div>
                      <div className="dc-export-card">
                        <strong>Evidence index (JSON)</strong>
                        <small>Structured list of verified records, SHA-256 hashes, and cited pages.</small>
                        <button type="button" className="secondary wb-btn-sm" onClick={() => void exportIndex(active.id)}>
                          <Download size={14}/> Export JSON index
                        </button>
                      </div>
                      <div className="dc-export-card">
                        <strong>Complete package (ZIP)</strong>
                        <small>Includes the PDF report, snapshot JSON, and all attached evidence files.</small>
                        <button type="button" className="secondary wb-btn-sm" onClick={() => void download(root + "/approvals/" + active.id + "/report?format=package", `recovery-package-${active.invoice_number}.zip`).catch(err => onError(errorMessage(err)))}>
                          <Download size={14}/> Download ZIP
                        </button>
                      </div>
                    </div>}

                    <SnapshotFacts data={active.snapshot}/>

                    <details className="dc-disclosure"><summary>Evidence index ({active.snapshot.evidence.length} records)</summary>
                      <ul className="dc-finding-list" style={{marginTop: ".5rem"}}>
                        {active.snapshot.evidence.map(file => <li key={file.id} className="dc-finding-item">
                          <strong>{file.label}</strong>
                          <small>{label(file.review_state)}{file.facts.page ? ` · Page ${file.facts.page}` : ""}</small>
                        </li>)}
                      </ul>
                    </details>
                  </div>
                </section>}
            </div>}
          </article>;
        })}
      </div>}

      {(offset > 0 || rows?.has_more) && <div className="wb-panel-footer">
        <span>Page {offset / 50 + 1}</span>
        <div className="actions">
          <button type="button" className="secondary wb-btn-sm" disabled={!offset} onClick={() => setOffset(v => Math.max(0, v - 50))}>Previous</button>
          <button type="button" className="secondary wb-btn-sm" disabled={!rows?.has_more} onClick={() => setOffset(v => v + 50)}>Next</button>
        </div>
      </div>}
    </section>
  </div>;
}
