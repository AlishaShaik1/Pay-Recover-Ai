import { useEffect, useState, type FormEvent } from "react";
import {
  ArrowRight, Check, CheckCircle2, ChevronDown, Clock, Copy, Download, FileCheck2, FileText,
  FlaskConical, GitBranch, RefreshCw, Search, XCircle,
} from "lucide-react";
import { api, download } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { StatusBadge } from "./SupplierUI";
import "./agent-centre.css";

const decisions = {
  pending: {label: "Awaiting review", icon: Clock, tone: "warning", cardClass: "is-violet"},
  accepted: {label: "Accepted", icon: CheckCircle2, tone: "success", cardClass: "is-warn"},
  rejected: {label: "Rejected", icon: XCircle, tone: "danger", cardClass: "is-rose"},
} as const;
type Decision = keyof typeof decisions;
type Receipt = {
  workflow_id: string; receipt_id: string; status: Decision; submitted_at: number;
  reviewed_at: number | null; number: string; currency: string; total_minor: number; buyer: string;
  dispute_id: string | null; mode: string; external_reference: string | null;
};
type Register = {counts: Partial<Record<Decision, number>>; items: Receipt[]; has_more: boolean};

const modes = {
  buyer_portal: "PayRecover Buyer Portal",
  lab_rest: "Controlled REST test",
  lab_browser: "Controlled browser test",
} as const;
type Mode = keyof typeof modes;
export const portalMode = (mode: string) => Object.hasOwn(modes, mode) ? modes[mode as Mode] : "Historical test";

const receiptPageSize = 25;
const dayFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "medium"});
const timeFormat = new Intl.DateTimeFormat(undefined, {timeStyle: "short"});
const date = (seconds: number) => dayFormat.format(seconds * 1000);
const dateTime = (seconds: number) =>
  new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"}).format(seconds * 1000);
const errorText = (error: unknown, fallback: string) => error instanceof Error ? error.message : fallback;
const isTest = (mode: string) => mode.startsWith("lab_");

export function SubmissionRegister({editor, activityVersion, openWorkflow}: {
  editor: boolean; activityVersion: string; openWorkflow: (id?: string) => void;
}) {
  const [data, setData] = useState<Register>();
  const [status, setStatus] = useState<Decision | "">("");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [reviewing, setReviewing] = useState(false);
  const [openRows, setOpenRows] = useState<Record<string, boolean>>({});
  const [copiedId, setCopiedId] = useState("");
  const refresh = () => setVersion(value => value + 1);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams({offset: String(offset), search});
    if (status) params.set("status", status);
    setLoading(true);
    setLoadError("");
    api<Register>("/ap/submissions?" + params)
      .then(result => {if (active) setData(result);})
      .catch(error => {if (active) setLoadError(errorText(error, "Could not load submissions."));})
      .finally(() => {if (active) setLoading(false);});
    return () => {active = false;};
  }, [offset, search, status, version, activityVersion]);

  function filter(next: Decision | "") {
    setStatus(current => current === next && next !== "" ? "" : next);
    setOffset(0);
  }
  function find(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSearch(searchInput.trim());
    setOffset(0);
  }
  function clearFilters() {
    setSearchInput("");
    setSearch("");
    setStatus("");
    setOffset(0);
  }
  function copyValue(key: string, value: string) {
    void navigator.clipboard?.writeText(value).then(() => {
      setCopiedId(key);
      window.setTimeout(() => setCopiedId(""), 1800);
    }).catch(() => {});
  }
  async function review(row: Receipt, decision: "accepted" | "rejected") {
    setReviewing(true);
    setActionError("");
    setNotice("");
    try {
      await api(`/ap/test-portal/${row.workflow_id}/review`, "POST", {status: decision});
      setNotice("Test decision recorded. The register will update when the worker checks the receipt.");
      refresh();
    } catch (error) {setActionError(errorText(error, "Could not record the test decision."));}
    finally {setReviewing(false);}
  }
  function downloadInvoice(row: Receipt) {
    setActionError("");
    void download(`/ap/submissions/${row.workflow_id}/file`, `Invoice ${row.number}`)
      .catch(error => setActionError(errorText(error, "Could not download the invoice.")));
  }

  const counts = data?.counts;
  const total = counts && Object.values(counts).reduce((sum, count) => sum + count, 0);
  const accepted = counts?.accepted ?? 0;
  const acceptPct = total ? Math.round((accepted / total) * 100) : 0;
  const metrics = [
    {key: "" as const, label: "All submissions", icon: FileText, cardClass: "is-highlight", value: total},
    ...Object.entries(decisions).map(([key, item]) => ({
      ...item,
      key: key as Decision,
      value: counts?.[key as Decision] ?? (counts ? 0 : undefined),
    })),
  ];

  return <>
    <div className="ac-kpis" role="group" aria-label={search ? "Submission counts for current search" : "Submission counts"}>
      {metrics.map(({key, label, icon: Icon, cardClass, value}) => <button
        type="button"
        className={"ac-kpi" + (cardClass ? " " + cardClass : "")}
        key={key}
        aria-pressed={status === key}
        onClick={() => filter(key)}
      >
        <div className="ac-kpi-top">
          <span>{label}</span>
          <span className="ac-kpi-icon" aria-hidden="true"><Icon size={16}/></span>
        </div>
        <div className="ac-kpi-value">{value ?? "—"}</div>
        {key === "" ? <>
          <div className="ac-kpi-bar" aria-hidden="true"><i style={{width: `${acceptPct}%`}}/></div>
          <div className="ac-kpi-sub"><span>{total ? `${acceptPct}% buyer accepted` : "Portal dispatch ledger"}</span></div>
        </> : <div className="ac-kpi-sub">
          <span>{key === "pending" ? "Awaiting buyer response" : key === "accepted" ? "Receipt confirmed" : "Buyer declined"}</span>
        </div>}
      </button>)}
    </div>

    <section className="ac-panel" aria-busy={loading} aria-label="Submission register">
      <div className="ac-panel-head">
        <div>
          <h2>Submission register</h2>
          <p>Review delivered invoice receipts, buyer decisions, and test portal outcomes.</p>
        </div>
        <button type="button" className="secondary ac-btn-sm" onClick={refresh} disabled={loading}>
          <RefreshCw size={14}/> Refresh
        </button>
      </div>

      <form onSubmit={find} className="ac-toolbar">
        <div className="ac-toolbar-left">
          <label className="ac-search">
            <Search size={16} aria-hidden="true"/>
            <input
              aria-label="Search submissions"
              placeholder="Search buyer, invoice, or receipt ID..."
              value={searchInput}
              maxLength={120}
              onChange={event => setSearchInput(event.target.value)}
            />
          </label>
          <select aria-label="Decision filter" className="ac-select" value={status}
            onChange={event => {setStatus(event.target.value as Decision | ""); setOffset(0);}}>
            <option value="">All decisions</option>
            {Object.entries(decisions).map(([key, {label}]) => <option value={key} key={key}>{label}</option>)}
          </select>
        </div>
        <div className="actions">
          {(search || searchInput || status) && <button type="button" className="secondary ac-btn-sm" onClick={clearFilters}>
            Clear filters
          </button>}
          <button type="submit" className="ac-btn-sm">Search</button>
        </div>
      </form>

      {loadError && <p role="alert" className="ac-banner is-error">{loadError}</p>}
      {actionError && <p role="alert" className="ac-banner is-error">{actionError}</p>}
      {notice && <p role="status" className="ac-banner is-info">{notice}</p>}

      {loading ? <p className="ac-empty" role="status">Loading submissions…</p> : !loadError && (data?.items.length ? <>
        <div className="ac-sub-head" aria-hidden="true">
          <span>Invoice & buyer</span>
          <span>Amount</span>
          <span>Submitted</span>
          <span>Decision</span>
          <span>Receipt & file</span>
        </div>
        <div className="ac-list">
          {data.items.map(row => {
            const isOpen = !!openRows[row.receipt_id];
            const orbClass = row.status === "accepted" ? "" : row.status === "rejected" ? " is-danger" : " is-warning";
            return <article key={row.receipt_id} className={"ac-row" + (isOpen ? " is-open" : "")}>
              <div className="ac-sub-summary">
                <div className="ac-identity">
                  <span className={"ac-row-orb" + orbClass} aria-hidden="true"><FileText size={17}/></span>
                  <div className="ac-id-body">
                    <div className="ac-id-title">
                      <button type="button" className="ac-invoice-btn" onClick={() => openWorkflow(row.workflow_id)}>
                        Invoice {row.number} <ArrowRight size={14}/>
                      </button>
                    </div>
                    <div className="ac-id-meta">
                      <span>{row.buyer}</span>
                      <span className={"ac-mode-tag" + (isTest(row.mode) ? " is-test" : "")}>
                        {isTest(row.mode) && <FlaskConical size={11} aria-hidden="true"/>}
                        {portalMode(row.mode)}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="ac-sub-cell">
                  <span className="ac-sub-mobile-label">Amount</span>
                  <span className="ac-sub-money">{invoiceMoney((row.total_minor / 100).toFixed(2), row.currency)}</span>
                </div>

                <div className="ac-sub-cell">
                  <span className="ac-sub-mobile-label">Submitted</span>
                  <strong>{date(row.submitted_at)}</strong>
                  <small>{timeFormat.format(row.submitted_at * 1000)}</small>
                </div>

                <div className="ac-sub-cell">
                  <span className="ac-sub-mobile-label">Decision</span>
                  <StatusBadge tone={decisions[row.status].tone}>
                    {row.status === "pending" ? (isTest(row.mode) ? "Awaiting test review" : "Awaiting buyer") : decisions[row.status].label}
                  </StatusBadge>
                  {row.reviewed_at && <small>Reviewed {date(row.reviewed_at)}</small>}
                  {row.dispute_id && <small className="ac-sub-dispute">Dispute opened</small>}
                </div>

                <div className="ac-row-actions">
                  <button type="button" className="secondary ac-btn-sm" onClick={() => downloadInvoice(row)}>
                    <Download size={14}/> Invoice
                  </button>
                  <button
                    type="button"
                    className="secondary ac-inspect-btn"
                    aria-expanded={isOpen}
                    onClick={() => setOpenRows(prev => ({...prev, [row.receipt_id]: !prev[row.receipt_id]}))}
                  >
                    Receipt <ChevronDown size={14} className="ac-chevron"/>
                  </button>
                </div>
              </div>

              {isOpen && <div className="ac-drawer">
                <div className="ac-subcard">
                  <div className="ac-subcard-head">
                    <h3>Portal receipt details</h3>
                    <button type="button" className="ac-head-link" onClick={() => openWorkflow(row.workflow_id)}>
                      Inspect full workflow <ArrowRight size={13}/>
                    </button>
                  </div>

                  <dl className="ac-meta-grid">
                    <div className="ac-meta-item">
                      <dt>Invoice amount</dt>
                      <dd>{invoiceMoney((row.total_minor / 100).toFixed(2), row.currency)}</dd>
                    </div>
                    <div className="ac-meta-item">
                      <dt>Buyer & channel</dt>
                      <dd>{row.buyer} · {portalMode(row.mode)}</dd>
                    </div>
                    <div className="ac-meta-item">
                      <dt>Submitted on</dt>
                      <dd>{dateTime(row.submitted_at)}</dd>
                    </div>
                    <div className={
                      "ac-meta-item" +
                      (row.status === "accepted" ? " is-accepted" : row.status === "rejected" ? " is-declined" : "")
                    }>
                      <dt>
                        {row.status === "accepted"
                          ? "Buyer accepted on"
                          : row.status === "rejected"
                            ? "Buyer declined on"
                            : "Buyer decision"}
                      </dt>
                      <dd>{row.reviewed_at
                        ? dateTime(row.reviewed_at)
                        : isTest(row.mode)
                          ? "Awaiting test review"
                          : "Awaiting buyer response"}</dd>
                    </div>
                  </dl>

                  <div className="ac-ref-grid">
                    <div className="ac-ref-card">
                      <div className="ac-ref-top">
                        <span className="ac-ref-label"><FileCheck2 size={12} aria-hidden="true"/> Receipt ID</span>
                        <button
                          type="button"
                          className={"ac-copy-pill" + (copiedId === row.receipt_id ? " is-copied" : "")}
                          onClick={() => copyValue(row.receipt_id, row.receipt_id)}
                        >
                          {copiedId === row.receipt_id ? <><Check size={11}/> Copied</> : <><Copy size={11}/> Copy</>}
                        </button>
                      </div>
                      <code className="ac-ref-code" title={row.receipt_id}>{row.receipt_id}</code>
                    </div>

                    <div className="ac-ref-card">
                      <div className="ac-ref-top">
                        <span className="ac-ref-label"><GitBranch size={12} aria-hidden="true"/> Workflow ID</span>
                        <button
                          type="button"
                          className={"ac-copy-pill" + (copiedId === "wf:" + row.workflow_id ? " is-copied" : "")}
                          onClick={() => copyValue("wf:" + row.workflow_id, row.workflow_id)}
                        >
                          {copiedId === "wf:" + row.workflow_id ? <><Check size={11}/> Copied</> : <><Copy size={11}/> Copy</>}
                        </button>
                      </div>
                      <code className="ac-ref-code" title={row.workflow_id}>{row.workflow_id}</code>
                    </div>

                    {row.external_reference && <div className="ac-ref-card">
                      <div className="ac-ref-top">
                        <span className="ac-ref-label"><FlaskConical size={12} aria-hidden="true"/> Test portal reference</span>
                        <button
                          type="button"
                          className={"ac-copy-pill" + (copiedId === "ext:" + row.receipt_id ? " is-copied" : "")}
                          onClick={() => copyValue("ext:" + row.receipt_id, row.external_reference ?? "")}
                        >
                          {copiedId === "ext:" + row.receipt_id ? <><Check size={11}/> Copied</> : <><Copy size={11}/> Copy</>}
                        </button>
                      </div>
                      <code className="ac-ref-code" title={row.external_reference}>{row.external_reference}</code>
                    </div>}
                  </div>

                  <div className="ac-doc-footer">
                    <div className="ac-doc-info">
                      <span className="ac-doc-icon" aria-hidden="true"><FileText size={16}/></span>
                      <div>
                        <strong>Submitted invoice document</strong>
                        <small>{row.buyer} · Invoice {row.number}</small>
                      </div>
                    </div>
                    <div className="actions">
                      {editor && isTest(row.mode) && row.status === "pending" && <>
                        <button type="button" disabled={reviewing} className="secondary ac-btn-sm"
                          onClick={() => void review(row, "accepted")}>
                          Accept test
                        </button>
                        <button type="button" disabled={reviewing} className="secondary ac-btn-sm"
                          onClick={() => void review(row, "rejected")}>
                          Reject test
                        </button>
                      </>}
                      <button type="button" className="ac-doc-btn" onClick={() => downloadInvoice(row)}>
                        <Download size={14}/> Download invoice
                      </button>
                    </div>
                  </div>
                </div>
              </div>}
            </article>;
          })}
        </div>
      </> : <div className="ac-empty">
        <FileText size={24} aria-hidden="true"/>
        <strong>{search || status ? "No matching submissions" : "No invoices submitted yet"}</strong>
        <p>{search || status
          ? "Try another search query or clear the active filters."
          : <>Approved workflows appear here once the invoice reaches the portal.{" "}
            <button type="button" className="text-button" onClick={() => openWorkflow()}>View AP workflows</button>
          </>}</p>
      </div>)}

      {!loadError && (offset > 0 || data?.has_more) && <div className="ac-pagination">
        <span>Page {offset / receiptPageSize + 1}</span>
        <button type="button" className="secondary ac-btn-sm" disabled={!offset || loading}
          onClick={() => setOffset(value => value - receiptPageSize)}>
          Previous
        </button>
        <button type="button" className="secondary ac-btn-sm" disabled={!data?.has_more || loading}
          onClick={() => setOffset(value => value + receiptPageSize)}>
          Next
        </button>
      </div>}
    </section>
  </>;
}
