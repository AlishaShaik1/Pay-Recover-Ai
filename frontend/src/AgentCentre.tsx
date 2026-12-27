import { useEffect, useState } from "react";
import type { MouseEvent } from "react";
import type { PortalAlerts } from "./PortalNotifications";
import { UnreadDot } from "./PortalNotifications";
import {
  Activity, AlertTriangle, ArrowLeft, Bot, Check, CheckCircle2, ChevronDown, Clock,
  Copy, Download, FileCheck2, FileText, FlaskConical, GitBranch, Layers, Loader2,
  RefreshCw, Search, Send, ShieldAlert, XCircle,
} from "lucide-react";
import { PageHero, StatusBadge } from "./SupplierUI";
import { api, download } from "./api/client";
import { invoiceMoney } from "./Receivables";
import { portalMode, SubmissionRegister } from "./SubmissionRegister";
import { workflowLabel, workflowPending } from "./invoiceWorkflow";
import { agentSections, workspaceHref, type AgentSection } from "./workspaceNavigation";
import "./agent-centre.css";

type Run = {
  id: string; number: string; status: string; mode: string; version: number; updated_at: number; portal_error?: string;
  approval: {
    decision: string | null; expires_at: number;
    proposal: {number: string; total_minor: number; currency: string; document_id: string | null};
  } | null;
  receipt: {id: string; status: string; submitted_at: number; reviewed_at?: number | null; external_reference?: string} | null;
  dispute: {id: string; reason: string} | null;
  trace: {id: string; agent: string; outcome: string}[];
};

type WorkflowFilter = "all" | "attention" | "submitted" | "accepted";

const agentRoles: Record<string, string> = {
  A01: "Approval gate",
  A02: "Document verifier",
  A03: "Portal dispatch",
  A04: "Outcome monitor",
  A05: "Ledger status check",
  A09: "Allocation auditor",
};

const label = (value: string) => value.replaceAll("_", " ");

const shortTime = (seconds: number) =>
  new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"}).format(seconds * 1000);

function outcomeCategory(outcome: string): "good" | "warn" | "bad" | "neutral" {
  if (["accepted", "approved", "document_verified", "allocation_checked", "submitted"].includes(outcome)) {
    return "good";
  }
  if (["awaiting_approval", "proposed", "review_needed", "needs_verification", "submitting", "needs_correction"].includes(outcome)) {
    return "warn";
  }
  if (["failed", "rejected", "approval_rejected", "approval_invalid", "document_missing"].includes(outcome)) {
    return "bad";
  }
  return "neutral";
}

export function AgentCentre({editor, view, onNavigate, alerts, workflowId, openWorkflow, approvalVersion}: {
  editor: boolean; view: AgentSection; onNavigate: (view: AgentSection) => void; alerts: PortalAlerts;
  workflowId?: string; openWorkflow: (id?: string) => void; approvalVersion: string;
}) {
  const [runs, setRuns] = useState<Run[]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<WorkflowFilter>("all");
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const [copiedKey, setCopiedKey] = useState("");

  const workflowPath = "/ap/workflows" + (workflowId ? "?workflow_id=" + encodeURIComponent(workflowId) : "");
  const load = () => api<Run[]>(workflowPath).then(result => {setRuns(result); setError("");});
  const fail = (failure: unknown) => setError(failure instanceof Error ? failure.message : "Could not load workflow.");

  useEffect(() => {
    if (view !== "workflows" || busy) return;
    let current = true;
    let timer: number;
    async function refresh() {
      try {
        const result = await api<Run[]>(workflowPath);
        if (!current) return;
        setRuns(result);
        setError("");
        if (result.some(run => workflowPending(run.status))) timer = window.setTimeout(refresh, 4000);
      } catch (err) {if (current) fail(err);}
    }
    void refresh();
    return () => {current = false; window.clearTimeout(timer);};
  }, [view, workflowPath, busy, approvalVersion]);

  async function act(run: Run, action: string, body?: unknown) {
    setBusy(true);
    setError("");
    try {
      await api("/ap/workflows/" + run.id + "/" + action, "POST", body);
      await load();
    } catch (failure) {fail(failure);}
    finally {setBusy(false);}
  }

  function copyId(key: string, value: string) {
    void navigator.clipboard?.writeText(value).then(() => {
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(""), 1800);
    }).catch(() => {});
  }

  function switchSection(event: MouseEvent<HTMLAnchorElement>, section: AgentSection) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    onNavigate(section);
  }

  const attention = (run: Run) =>
    ["awaiting_approval", "needs_correction", "approval_rejected", "approval_invalid", "failed", "needs_verification"].includes(run.status);

  const inFlight = (run: Run) =>
    (Boolean(run.receipt) && !["accepted", "rejected"].includes(run.status) && !run.dispute) || workflowPending(run.status);

  const acceptedCount = runs?.filter(run => run.status === "accepted").length ?? 0;
  const attentionCount = runs?.filter(attention).length ?? 0;
  const submittedCount = runs?.filter(run => !!run.receipt && !["accepted", "rejected"].includes(run.status) && !run.dispute).length ?? 0;
  const totalCount = runs?.length ?? 0;
  const acceptPct = totalCount ? Math.round((acceptedCount / totalCount) * 100) : 0;
  const hasPending = runs?.some(run => workflowPending(run.status)) ?? false;

  const query = search.trim().toLowerCase();
  const visible = runs?.filter(run => {
    const matchesFilter = filter === "all"
      ? true
      : filter === "attention"
        ? attention(run)
        : filter === "accepted"
          ? run.status === "accepted"
          : inFlight(run);
    if (!matchesFilter) return false;
    if (!query) return true;
    return (
      run.number.toLowerCase().includes(query) ||
      run.id.toLowerCase().includes(query) ||
      (run.receipt?.id.toLowerCase().includes(query) ?? false) ||
      (run.receipt?.external_reference?.toLowerCase().includes(query) ?? false)
    );
  });

  const statusTone = (run: Run) =>
    run.status === "accepted" ? "success" as const : run.dispute || run.status === "failed" || run.status === "rejected"
      ? "danger" as const : attention(run) ? "warning" as const : "neutral" as const;

  const isExpanded = (run: Run) => toggled[run.id] ?? (Boolean(workflowId) || run.status === "awaiting_approval");
  const toggleRow = (run: Run) => setToggled(prev => ({...prev, [run.id]: !isExpanded(run)}));

  const toggleKpi = (next: WorkflowFilter) => setFilter(current => current === next && next !== "all" ? "all" : next);

  return <div className="ac-workspace">
    <PageHero
      eyebrow="AUTONOMOUS AP PIPELINE"
      title="Agent Centre"
      description="Approve automated invoice dispatches, audit multi-agent checks, and monitor buyer portal decisions."
    >
      {attentionCount > 0 && <button type="button" className="secondary"
        onClick={() => {if (view !== "workflows") onNavigate("workflows"); setFilter("attention");}}>
        <ShieldAlert size={15}/> {attentionCount} awaiting review
      </button>}
      <span className="hero-icon" aria-hidden="true"><Bot size={22}/></span>
    </PageHero>

    <div className="ac-command-bar">
      <nav className="ac-mode-switch" aria-label="Agent Centre sections">
        {(Object.keys(agentSections) as AgentSection[]).map(section => {
          const active = view === section;
          return <a
            key={section}
            href={workspaceHref("Agent Centre", section)}
            aria-current={active ? "page" : undefined}
            onClick={event => switchSection(event, section)}
          >
            {section === "workflows" ? <GitBranch size={15} aria-hidden="true"/> : <Send size={15} aria-hidden="true"/>}
            <span>{agentSections[section]}</span>
            {section === "workflows" && runs !== undefined && <span className="ac-mode-count">{runs.length}</span>}
            <UnreadDot show={!!alerts.unread.has(section)}/>
          </a>;
        })}
      </nav>

      <div className="ac-command-right">
        {view === "workflows" && <>
          <span className={"ac-live-pill" + (hasPending ? " is-active" : "")}>
            <span className="ac-live-dot" aria-hidden="true"/>
            {hasPending ? "Syncing queued agents" : "Agent pipeline active"}
          </span>
          {workflowId && <button type="button" className="secondary ac-btn-sm" onClick={() => openWorkflow()}>
            <ArrowLeft size={14}/> All workflows
          </button>}
          <button type="button" className="secondary ac-btn-sm" onClick={() => void load().catch(fail)}>
            <RefreshCw size={14}/> Refresh
          </button>
        </>}
      </div>
    </div>

    {view === "submissions" && <SubmissionRegister editor={editor}
      activityVersion={alerts.version("submissions")} openWorkflow={openWorkflow}/>}

    {view === "workflows" && <>
      {!workflowId && <div className="ac-kpis" role="group" aria-label="Workflow status telemetry">
        <button type="button" className="ac-kpi is-highlight" aria-pressed={filter === "all"} onClick={() => toggleKpi("all")}>
          <div className="ac-kpi-top">
            <span>Recent workflows</span>
            <span className="ac-kpi-icon" aria-hidden="true"><Layers size={16}/></span>
          </div>
          <div className="ac-kpi-value">{runs ? totalCount : "—"}</div>
          <div className="ac-kpi-bar" aria-hidden="true"><i style={{width: `${acceptPct}%`}}/></div>
          <div className="ac-kpi-sub">
            <span>{totalCount ? `${acceptPct}% buyer accepted` : "Up to 50 most recent"}</span>
          </div>
        </button>

        <button type="button" className="ac-kpi is-violet" aria-pressed={filter === "accepted"} onClick={() => toggleKpi("accepted")}>
          <div className="ac-kpi-top">
            <span>Accepted by buyer</span>
            <span className="ac-kpi-icon" aria-hidden="true"><CheckCircle2 size={16}/></span>
          </div>
          <div className="ac-kpi-value">{runs ? acceptedCount : "—"}</div>
          <div className="ac-kpi-sub"><span>Confirmed invoice delivery</span></div>
        </button>

        <button type="button" className="ac-kpi is-warn" aria-pressed={filter === "submitted"} onClick={() => toggleKpi("submitted")}>
          <div className="ac-kpi-top">
            <span>Submitted · in flight</span>
            <span className="ac-kpi-icon" aria-hidden="true"><Send size={16}/></span>
          </div>
          <div className="ac-kpi-value">{runs ? submittedCount : "—"}</div>
          <div className="ac-kpi-sub"><span>Receipt captured · awaiting buyer</span></div>
        </button>

        <button type="button" className="ac-kpi is-rose"
          aria-pressed={filter === "attention"} onClick={() => toggleKpi("attention")}>
          <div className="ac-kpi-top">
            <span>Needs attention</span>
            <span className="ac-kpi-icon" aria-hidden="true"><ShieldAlert size={16}/></span>
          </div>
          <div className="ac-kpi-value">{runs ? attentionCount : "—"}</div>
          <div className="ac-kpi-sub"><span>Approval, fix, or verify</span></div>
        </button>
      </div>}

      <section className="ac-panel" aria-label="Invoice workflows pipeline">
        <div className="ac-panel-head">
          <div>
            <h2>{workflowId ? "Focused invoice workflow" : "Invoice automation pipeline"}</h2>
            <p>{workflowId
              ? "Inspect stage checks, receipts, and approval status for this workflow."
              : "Review pre-dispatch checks, authorize portal submissions, and inspect every agent step."}</p>
          </div>
          {!workflowId && runs && <span className="count-pill">{visible?.length ?? 0} of {runs.length} shown</span>}
        </div>

        {!workflowId && <div className="ac-toolbar">
          <div className="ac-toolbar-left">
            <label className="ac-search">
              <Search size={16} aria-hidden="true"/>
              <input
                aria-label="Search workflows"
                placeholder="Search invoice number, workflow ID, or receipt..."
                value={search}
                onChange={event => setSearch(event.target.value)}
              />
            </label>
          </div>
          <div className="ac-filter-pills" role="group" aria-label="Filter workflows by stage">
            {([
              ["all", "All", totalCount],
              ["attention", "Needs attention", attentionCount],
              ["submitted", "Submitted", submittedCount],
              ["accepted", "Accepted", acceptedCount],
            ] as const).map(([key, text, count]) => <button
              key={key}
              type="button"
              className={"ac-filter-pill" + (filter === key ? " is-active" : "")}
              onClick={() => setFilter(key)}
            >
              {text}{runs ? ` (${count})` : ""}
            </button>)}
          </div>
        </div>}

        {error && <p className="ac-banner is-error" role="alert">{error}</p>}
        {!visible && !error && <p className="ac-empty" role="status">Loading automation workflows…</p>}

        {visible && visible.length === 0 && <div className="ac-empty">
          <Activity size={24} aria-hidden="true"/>
          <strong>{workflowId ? "Workflow unavailable" : runs?.length ? "No workflows match your filters" : "No automation workflows yet"}</strong>
          <p>{workflowId
            ? "Return to All workflows to view available records."
            : runs?.length
              ? "Try clearing the search input or switching stage filters."
              : "Start an AP workflow from a saved invoice with an outstanding balance."}</p>
        </div>}

        {visible && visible.length > 0 && <div className="ac-list">
          {visible.map(run => {
            const open = isExpanded(run);
            const isTestMode = run.mode === "test" || run.mode.startsWith("lab_");
            const needsAction = attention(run);
            const pendingRun = workflowPending(run.status);
            const orbClass = run.status === "accepted"
              ? ""
              : run.dispute || run.status === "failed" || run.status === "rejected"
                ? " is-danger"
                : needsAction
                  ? " is-warning"
                  : pendingRun
                    ? " is-info"
                    : "";

            const step2State = run.receipt
              ? "is-done"
              : run.status === "needs_verification" || run.status === "failed"
                ? "is-warn"
                : "";
            const step3State = run.status === "accepted"
              ? "is-done"
              : run.dispute || run.status === "rejected"
                ? "is-danger"
                : "";

            const amountText = run.approval
              ? invoiceMoney((run.approval.proposal.total_minor / 100).toFixed(2), run.approval.proposal.currency)
              : "Awaiting review";

            return <article className={"ac-row" + (open ? " is-open" : "")} key={run.id}>
              <div className="ac-row-summary" onClick={() => toggleRow(run)}>
                <div className="ac-identity">
                  <span className={"ac-row-orb" + orbClass} aria-hidden="true">
                    {pendingRun ? <Loader2 size={18} className="ac-spin"/>
                      : run.status === "accepted" ? <CheckCircle2 size={18}/>
                        : run.dispute || run.status === "failed" || run.status === "rejected" ? <XCircle size={18}/>
                          : needsAction ? <AlertTriangle size={18}/>
                            : <FileText size={18}/>}
                  </span>
                  <div className="ac-id-body">
                    <div className="ac-id-title">
                      <strong>Invoice {run.number}</strong>
                      <span className="ac-amount-chip">{amountText}</span>
                    </div>
                    <div className="ac-id-meta">
                      <span className={"ac-mode-tag" + (isTestMode ? " is-test" : "")}>
                        {isTestMode && <FlaskConical size={11} aria-hidden="true"/>}
                        {portalMode(run.mode)}
                      </span>
                      <span>Updated {shortTime(run.updated_at)}</span>
                    </div>
                  </div>
                </div>

                <div className="ac-rail" aria-label="Pipeline stages">
                  <div className={"ac-step " + (run.approval ? "is-done" : "")}>
                    <span className="ac-step-dot" aria-hidden="true">
                      {run.approval ? <Check size={11}/> : <Clock size={11}/>}
                    </span>
                    <span>Prepared</span>
                  </div>
                  <span className={"ac-rail-line " + (run.approval ? "is-done" : "")} aria-hidden="true"/>
                  <div className={"ac-step " + step2State}>
                    <span className="ac-step-dot" aria-hidden="true">
                      {run.receipt ? <Check size={11}/> : step2State === "is-warn" ? <AlertTriangle size={11}/> : <Clock size={11}/>}
                    </span>
                    <span>{run.receipt ? "Submitted" : run.status === "needs_verification" ? "Unverified" : "Submit"}</span>
                  </div>
                  <span className={"ac-rail-line " + (run.receipt ? "is-done" : step2State === "is-warn" ? "is-warn" : "")} aria-hidden="true"/>
                  <div className={"ac-step " + step3State}>
                    <span className="ac-step-dot" aria-hidden="true">
                      {run.status === "accepted" ? <Check size={11}/> : step3State === "is-danger" ? <XCircle size={11}/> : <Clock size={11}/>}
                    </span>
                    <span>{run.status === "accepted" ? "Accepted" : run.dispute ? "Dispute" : "Buyer review"}</span>
                  </div>
                </div>

                <div className="ac-row-actions" onClick={event => event.stopPropagation()}>
                  <StatusBadge tone={statusTone(run)}>{workflowLabel(run.status)}</StatusBadge>
                  <button
                    type="button"
                    className="secondary ac-inspect-btn"
                    aria-expanded={open}
                    onClick={() => toggleRow(run)}
                  >
                    Inspect <ChevronDown size={14} className="ac-chevron"/>
                  </button>
                </div>
              </div>

              {open && <div className="ac-drawer">
                {run.mode === "test" && <div className="ac-banner is-warn">
                  <span>Historical test workflow · read-only record</span>
                </div>}

                {editor && run.mode !== "test" && run.status === "awaiting_approval" && <div className="ac-review-callout">
                  <div className="ac-review-copy">
                    <strong>Ready for your review</strong>
                    <p>Verify the attached invoice PDF and balance before authorizing automated portal dispatch.</p>
                  </div>
                  <div className="actions">
                    {run.approval?.proposal.document_id && <button type="button" className="secondary"
                      onClick={() => void download("/invoice-documents/" + run.approval?.proposal.document_id + "/download").catch(fail)}>
                      <FileCheck2 size={15}/> Review invoice file
                    </button>}
                    <button type="button" disabled={busy} onClick={() => void act(run, "decision", {version: run.version, decision: "approve"})}>
                      <Check size={15}/> Approve submission
                    </button>
                    <button type="button" disabled={busy} className="secondary"
                      onClick={() => void act(run, "decision", {version: run.version, decision: "reject"})}>
                      Reject proposal
                    </button>
                    <button type="button" disabled={busy} className="text-button" onClick={() => void act(run, "retry")}>
                      Refresh stale proposal
                    </button>
                  </div>
                </div>}

                {editor && run.mode !== "test" && ["needs_correction", "approval_rejected", "approval_invalid", "failed"].includes(run.status) &&
                  <div className="ac-review-callout is-warning">
                    <div className="ac-review-copy">
                      <strong>Workflow needs recovery</strong>
                      <p>{run.status === "needs_correction"
                        ? "Ensure the invoice has an original PDF document and an outstanding balance, then request a fresh check."
                        : "Request a fresh multi-agent review once the underlying issue is resolved."}</p>
                    </div>
                    <button type="button" disabled={busy} className="secondary" onClick={() => void act(run, "retry")}>
                      Request new review
                    </button>
                  </div>}

                {editor && run.mode !== "test" && run.status === "needs_verification" &&
                  <div className="ac-review-callout is-warning">
                    <div className="ac-review-copy">
                      <strong>Delivery confirmation pending</strong>
                      <p>Confirm whether the buyer portal recorded a submission receipt for this invoice.</p>
                    </div>
                    <button type="button" disabled={busy} className="secondary" onClick={() => void act(run, "verify")}>
                      Verify portal outcome
                    </button>
                  </div>}

                {run.portal_error && <div className="ac-banner is-error">{run.portal_error}</div>}
                {run.dispute && <div className="ac-banner is-error">Dispute opened · {run.dispute.reason}</div>}

                <div className="ac-drawer-grid">
                  <div className="ac-subcard">
                    <div className="ac-subcard-head">
                      <h3>Dispatch & reference details</h3>
                      <span className="ac-subcard-tag">Proposal v{run.version}</span>
                    </div>

                    <dl className="ac-meta-grid">
                      <div className="ac-meta-item">
                        <dt>Invoice amount</dt>
                        <dd>{amountText}</dd>
                      </div>
                      <div className="ac-meta-item">
                        <dt>Delivery channel</dt>
                        <dd>{portalMode(run.mode)}</dd>
                      </div>
                      <div className="ac-meta-item">
                        <dt>{run.receipt ? "Submitted on" : "Approval expires"}</dt>
                        <dd>{run.receipt
                          ? shortTime(run.receipt.submitted_at)
                          : run.approval
                            ? shortTime(run.approval.expires_at)
                            : "Not prepared yet"}</dd>
                      </div>
                      <div className={
                        "ac-meta-item" +
                        (run.status === "accepted" ? " is-accepted" : run.status === "rejected" ? " is-declined" : "")
                      }>
                        <dt>
                          {run.status === "accepted"
                            ? "Buyer accepted on"
                            : run.status === "rejected"
                              ? "Buyer declined on"
                              : "Last updated"}
                        </dt>
                        <dd>{shortTime(
                          (run.status === "accepted" || run.status === "rejected") && run.receipt?.reviewed_at
                            ? run.receipt.reviewed_at
                            : run.updated_at
                        )}</dd>
                      </div>
                    </dl>

                    <div className="ac-ref-grid">
                      <div className="ac-ref-card">
                        <div className="ac-ref-top">
                          <span className="ac-ref-label"><GitBranch size={12} aria-hidden="true"/> Workflow ID</span>
                          <button
                            type="button"
                            className={"ac-copy-pill" + (copiedKey === `wf:${run.id}` ? " is-copied" : "")}
                            onClick={() => copyId(`wf:${run.id}`, run.id)}
                          >
                            {copiedKey === `wf:${run.id}` ? <><Check size={11}/> Copied</> : <><Copy size={11}/> Copy</>}
                          </button>
                        </div>
                        <code className="ac-ref-code" title={run.id}>{run.id}</code>
                      </div>

                      {run.receipt && <div className="ac-ref-card">
                        <div className="ac-ref-top">
                          <span className="ac-ref-label">
                            <FileCheck2 size={12} aria-hidden="true"/>
                            {run.receipt.external_reference ? "External reference" : "Receipt ID"}
                          </span>
                          <button
                            type="button"
                            className={"ac-copy-pill" + (copiedKey === `rc:${run.id}` ? " is-copied" : "")}
                            onClick={() => copyId(`rc:${run.id}`, run.receipt?.external_reference ?? run.receipt?.id ?? "")}
                          >
                            {copiedKey === `rc:${run.id}` ? <><Check size={11}/> Copied</> : <><Copy size={11}/> Copy</>}
                          </button>
                        </div>
                        <code className="ac-ref-code" title={run.receipt.external_reference ?? run.receipt.id}>
                          {run.receipt.external_reference ?? run.receipt.id}
                        </code>
                      </div>}
                    </div>

                    {run.receipt && <div className="ac-doc-footer">
                      <div className="ac-doc-info">
                        <span className="ac-doc-icon" aria-hidden="true"><FileText size={16}/></span>
                        <div>
                          <strong>Submitted invoice document</strong>
                          <small>Portal dispatch copy · Invoice {run.number}</small>
                        </div>
                      </div>
                      <button type="button" className="ac-doc-btn"
                        onClick={() => void download("/ap/test-portal/" + run.id + "/file").catch(fail)}>
                        <Download size={14}/> Download invoice
                      </button>
                    </div>}
                  </div>

                  <div className="ac-subcard">
                    <div className="ac-subcard-head">
                      <h3>Multi-agent execution trace</h3>
                      <span className="ac-subcard-tag">{run.trace.length} {run.trace.length === 1 ? "step" : "steps"}</span>
                    </div>

                    {run.trace.length ? <ol className="ac-timeline">
                      {run.trace.map(step => {
                        const cat = outcomeCategory(step.outcome);
                        const dotCls = cat === "bad" ? " is-danger" : cat === "warn" ? " is-warning" : cat === "neutral" ? " is-neutral" : "";
                        const pillCls = cat === "good" ? " is-good" : cat === "warn" ? " is-warn" : cat === "bad" ? " is-bad" : "";
                        return <li key={step.id} className="ac-timeline-item">
                          <span className={"ac-tl-dot" + dotCls} aria-hidden="true">
                            {cat === "good" ? <Check size={10}/> : cat === "bad" ? <XCircle size={10}/> : <Clock size={10}/>}
                          </span>
                          <div className="ac-tl-agent">
                            <span className="ac-agent-code">{step.agent}</span>
                            <strong>{agentRoles[step.agent] ?? `Agent ${step.agent}`}</strong>
                          </div>
                          <span className={"ac-outcome-pill" + pillCls}>{label(step.outcome)}</span>
                        </li>;
                      })}
                    </ol> : <p className="ac-review-copy">Agent trace steps will appear once verification starts.</p>}
                  </div>
                </div>
              </div>}
            </article>;
          })}
        </div>}
      </section>
    </>}
  </div>;
}
