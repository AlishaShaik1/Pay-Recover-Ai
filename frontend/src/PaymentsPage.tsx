import { useEffect, useState } from "react";
import type { DragEvent, FormEvent } from "react";
import {
  ArrowLeft, ArrowRight, Check, CheckCircle2, ChevronDown, Clock, Copy, CreditCard,
  Download, FileSpreadsheet, GitCompareArrows, RefreshCw, RotateCcw, Search, TrendingUp, Upload, Wallet, X,
} from "lucide-react";
import { api } from "./api/client";
import type { Buyer, BuyerPage } from "./api/client";
import { PageHero, StatusBadge } from "./SupplierUI";
import "./payments.css";

type Page<T> = {items: T[]; has_more: boolean};

type PaymentAllocation = {
  id: string; number: string; issue_date: string; amount: string; allocated_at: number | null;
  invoice_total: string; invoice_paid: string; invoice_outstanding: string;
  reversal?: {id: string; amount: string; reason: string; reversed_by_name: string; reversed_at: number} | null;
};

type Payment = {
  id: string; buyer_id: string; reference: string; amount: string; allocated: string; remaining: string;
  received_date: string; currency: string; allocations: PaymentAllocation[];
};

type PaymentPage = Page<Payment> & {
  totals: {currency: string; received: string; allocated: string; remaining: string}[];
};

type Candidate = {
  id: string; number: string; issue_date: string; due_date: string | null;
  currency: string; outstanding: string; suggested: string; reference_match: boolean;
};

type Preview = {accepted: number; errors: string[]; rows: Record<string, string | null>[]};
type LedgerFilter = "all" | "unallocated" | "allocated" | "reversed";

const money = (value: string, currency: string) =>
  new Intl.NumberFormat("en-IN", {style: "currency", currency}).format(Number(value));

const dateTimeLabel = (seconds: number) =>
  new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"}).format(seconds * 1000);

const errorMessage = (error: unknown) => (error instanceof Error ? error.message : "Request failed");

function useAllBuyers() {
  const [buyers, setBuyers] = useState<Buyer[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const all: Buyer[] = [];
      for (let offset = 0; !cancelled; offset += 50) {
        const page = await api<BuyerPage>("/buyers?offset=" + offset);
        all.push(...page.items);
        if (!page.items.length || all.length >= page.total) break;
      }
      if (!cancelled) setBuyers(all);
    })().catch(failure => {if (!cancelled) setError(errorMessage(failure));});
    return () => {cancelled = true;};
  }, []);
  return {buyers, error};
}

function PaymentCsvPanel({
  buyers,
  onClose,
  onCommit,
}: {
  buyers: Buyer[];
  onClose: () => void;
  onCommit: (accepted: number) => void;
}) {
  const [file, setFile] = useState<File>();
  const [dragging, setDragging] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [copiedId, setCopiedId] = useState("");

  const csvHeader = "buyer_id,reference,received_date,amount,invoice_number,currency";

  function pickFile(next?: File) {
    if (!next) return;
    setFile(next);
    setPreview(undefined);
    setError("");
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    pickFile(event.dataTransfer.files?.[0]);
  }

  function downloadTemplate() {
    const sampleBuyer = buyers[0]?.id ?? "BUYER_UUID";
    const today = new Date().toISOString().slice(0, 10);
    const sample = `${csvHeader}\n${sampleBuyer},UTR-1001,${today},25000.00,INV-101,INR\n`;
    const blob = new Blob([sample], {type: "text/csv"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "payments-template.csv";
    link.click();
    URL.revokeObjectURL(url);
  }

  function copyValue(id: string, value: string) {
    void navigator.clipboard?.writeText(value).then(() => {
      setCopiedId(id);
      window.setTimeout(() => setCopiedId(""), 1800);
    }).catch(() => {});
  }

  async function send(confirm: boolean) {
    if (!file || busy) return;
    setBusy(true); setError("");
    try {
      const result = await api<Preview>("/imports/payments?confirm=" + confirm, "POST",
        new Blob([file], {type: "text/csv"}));
      if (confirm && !result.errors.length) {
        setPreview(undefined);
        setFile(undefined);
        onCommit(result.accepted);
      } else {
        setPreview(result);
      }
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  return <section className="pay-import-card" aria-label="Import payments from CSV">
    <div className="pay-import-head">
      <div>
        <h2>Import payments from CSV</h2>
        <p>Upload a bank statement or reconciliation CSV to preview transactions before importing.</p>
      </div>
      <button type="button" className="text-button" aria-label="Close CSV import" onClick={onClose}>
        <X size={18}/>
      </button>
    </div>

    <div className={"pay-dropzone" + (dragging ? " is-dragging" : "")}
      onDragOver={event => {event.preventDefault(); setDragging(true);}}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}>
      <input type="file" accept=".csv,text/csv" aria-label="CSV file" disabled={busy}
        onChange={event => pickFile(event.target.files?.[0])}/>
      <span className="pay-dropzone-icon" aria-hidden="true"><FileSpreadsheet size={22}/></span>
      {file ? <>
        <strong>{file.name}</strong>
        <small>{(file.size / 1024).toFixed(1)} KB · Drop another CSV or click to replace</small>
        <span className="pay-file-pill"><Check size={14}/> Ready to preview</span>
      </> : <>
        <strong>Drop your payments CSV here, or click to browse</strong>
        <small>Columns: {csvHeader} (dates as YYYY-MM-DD)</small>
      </>}
    </div>

    <div className="pay-import-tools">
      <div className="actions">
        <button type="button" className="secondary" onClick={downloadTemplate}>
          <Download size={15}/> Sample CSV
        </button>
        <button type="button" className="secondary" onClick={() => copyValue("headers", csvHeader)}>
          {copiedId === "headers" ? <><Check size={15}/> Copied headers</> : <><Copy size={15}/> Copy headers</>}
        </button>
      </div>
      <div className="actions">
        {file && <button type="button" className="secondary" disabled={busy}
          onClick={() => {setFile(undefined); setPreview(undefined); setError("");}}>
          Clear file
        </button>}
        <button type="button" disabled={!file || busy} onClick={() => void send(false)}>
          <FileSpreadsheet size={15}/> {busy ? "Processing…" : "Preview CSV"}
        </button>
      </div>
    </div>

    {!!buyers.length && <details style={{margin: 0}}>
      <summary style={{cursor: "pointer", fontSize: ".83rem", fontWeight: 600, color: "#2c5646"}}>
        Buyer IDs for CSV ({buyers.length}) — click any buyer to copy ID
      </summary>
      <div className="pay-buyer-chips">
        {buyers.map(buyer => <button key={buyer.id} type="button" className="pay-buyer-chip"
          onClick={() => copyValue(buyer.id, buyer.id)}>
          <span>{buyer.name}</span>
          <code>{copiedId === buyer.id ? "Copied!" : buyer.id.slice(0, 8) + "…"}</code>
        </button>)}
      </div>
    </details>}

    {error && <p role="alert" className="error" style={{margin: 0}}>{error}</p>}

    {preview && <div style={{display: "grid", gap: ".75rem"}}>
      <div className="pay-currency-strip" style={{justifyContent: "space-between"}}>
        <span><strong>{preview.accepted}</strong> valid {preview.accepted === 1 ? "row" : "rows"} · <strong>{preview.errors.length}</strong> {preview.errors.length === 1 ? "error" : "errors"}</span>
        <button type="button" disabled={busy || !!preview.errors.length || !preview.accepted}
          onClick={() => void send(true)}>
          <Check size={15}/> Confirm import
        </button>
      </div>
      {preview.errors.length > 0 && <ul className="error" style={{margin: 0, paddingLeft: "1.5rem"}}>
        {preview.errors.map(err => <li key={err}>{err}</li>)}
      </ul>}
      {preview.rows.length > 0 && <div className="pay-detail-table-wrap"><table>
        <thead><tr>
          {Object.keys(preview.rows[0]).filter(key => !["items", "document_id", "buyer_name"].includes(key)).map(key =>
            <th key={key}>{key.replaceAll("_", " ")}</th>)}
        </tr></thead>
        <tbody>{preview.rows.map((row, index) => <tr key={index}>
          {Object.entries(row).filter(([key]) => !["items", "document_id", "buyer_name"].includes(key)).map(([key, value]) =>
            <td key={key}>{key === "buyer_id" ? buyers.find(b => b.id === value)?.name ?? value : value}</td>)}
        </tr>)}</tbody>
      </table></div>}
    </div>}
  </section>;
}

export function Payments({editor, paymentVersion}: {editor: boolean; paymentVersion: string}) {
  const {buyers, error: buyerError} = useAllBuyers();
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<PaymentPage>();
  const [refreshing, setRefreshing] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [search, setSearch] = useState("");
  const [buyerFilter, setBuyerFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<LedgerFilter>("all");
  const [selection, setSelection] = useState<{payment: Payment; candidates: Candidate[]}>();
  const [approval, setApproval] = useState<{invoice: Candidate; key: string}>();
  const [reversal, setReversal] = useState<{paymentId: string; entry: PaymentAllocation; key: string}>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function load() {
    setRefreshing(true);
    try {
      const next = await api<PaymentPage>("/payments?offset=" + offset);
      setPage(next);
      setError("");
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => { void load(); }, [offset, paymentVersion]);

  async function review(payment: Payment) {
    if (busy) return;
    setBusy(true); setError(""); setApproval(undefined); setReversal(undefined);
    try {
      const candidates = await api<Candidate[]>("/payments/" + payment.id + "/candidates");
      setSelection({payment, candidates});
      if (candidates.length === 1) setApproval({invoice: candidates[0], key: crypto.randomUUID()});
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function allocate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selection || !approval || busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api("/payments/" + selection.payment.id + "/allocations", "POST", {
        invoice_id: approval.invoice.id,
        amount: new FormData(event.currentTarget).get("amount"),
        request_id: approval.key,
      });
      const invNumber = approval.invoice.number;
      const ref = selection.payment.reference;
      setSelection(undefined); setApproval(undefined);
      setNotice(`Payment ${ref} matched to Invoice ${invNumber}.`);
      await load();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function reverseAllocation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reversal || busy) return;
    const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
    if (!reason) {setError("Enter a reason for the reversal."); return;}
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/payments/${reversal.paymentId}/allocations/${reversal.entry.id}/reversal`, "POST", {
        reason, request_id: reversal.key,
      });
      setReversal(undefined);
      setNotice("Allocation reversed. The amount is available to allocate again.");
      await load();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  const items = page?.items ?? [];
  const primaryTotal = page?.totals?.[0];
  const extraTotals = page?.totals?.slice(1) ?? [];
  const receivedNum = Number(primaryTotal?.received ?? 0);
  const allocatedNum = Number(primaryTotal?.allocated ?? 0);
  const remainingNum = Number(primaryTotal?.remaining ?? 0);
  const allocatedPct = receivedNum > 0 ? Math.min(100, Math.round((allocatedNum / receivedNum) * 100)) : 0;

  const unallocatedCount = items.filter(row => Number(row.remaining) > 0).length;
  const allocatedCount = items.filter(row => Number(row.remaining) === 0).length;
  const reversedCount = items.filter(row => row.allocations?.some(a => !!a.reversal)).length;

  const q = search.trim().toLowerCase();
  const visible = items.filter(row => {
    if (buyerFilter && row.buyer_id !== buyerFilter) return false;
    if (statusFilter === "unallocated" && Number(row.remaining) <= 0) return false;
    if (statusFilter === "allocated" && Number(row.remaining) > 0) return false;
    if (statusFilter === "reversed" && !row.allocations?.some(a => !!a.reversal)) return false;
    if (!q) return true;
    const buyerName = buyers.find(b => b.id === row.buyer_id)?.name ?? "";
    const invoices = row.allocations?.map(a => a.number).join(" ") ?? "";
    return [row.reference, buyerName, row.received_date, invoices]
      .some(value => value.toLowerCase().includes(q));
  });

  function toggleRow(id: string) {
    setExpanded(prev => ({...prev, [id]: !prev[id]}));
  }

  return <div className="pay-workspace">
    <PageHero eyebrow="RECEIVABLES" title="Payments"
      description="Import transactions, review invoice matches, and manage payment allocations.">
      <button type="button" className="secondary hero-quiet" disabled={refreshing} onClick={() => void load()}>
        <RefreshCw size={16} className={refreshing ? "pay-spin" : undefined}/> {refreshing ? "Refreshing…" : "Refresh"}
      </button>
      {editor && <button type="button" className="secondary" onClick={() => setShowImport(v => !v)}>
        <Upload size={16}/> {showImport ? "Hide CSV import" : "Import CSV"}
      </button>}
    </PageHero>

    {(buyerError || (error && !reversal)) && <p role="alert" className="error" style={{margin: 0}}>{buyerError || error}</p>}
    {notice && <p role="status" className="bmsg-sent-banner" style={{margin: 0}}><CheckCircle2 size={16}/> {notice}</p>}

    {/* KPI Summary Cards */}
    <section className="pay-stats" role="group" aria-label="Payment totals and filters">
      <button type="button" className="pay-stat-card is-highlight" aria-pressed={statusFilter === "all"}
        onClick={() => setStatusFilter("all")}>
        <div className="pay-stat-top">
          <span>Total received</span>
          <span className="pay-stat-icon" aria-hidden="true"><Wallet size={17}/></span>
        </div>
        <strong className="pay-stat-value">
          {primaryTotal ? money(primaryTotal.received, primaryTotal.currency) : page ? "₹0.00" : "—"}
        </strong>
        <span className="pay-stat-sub">
          <span>{items.length} {items.length === 1 ? "payment" : "payments"} on page</span>
          <span>{primaryTotal?.currency ?? "INR"}</span>
        </span>
      </button>

      <button type="button" className="pay-stat-card is-violet" aria-pressed={statusFilter === "allocated"}
        onClick={() => setStatusFilter(current => current === "allocated" ? "all" : "allocated")}>
        <div className="pay-stat-top">
          <span>Applied to invoices</span>
          <span className="pay-stat-icon" aria-hidden="true"><CheckCircle2 size={17}/></span>
        </div>
        <strong className="pay-stat-value">
          {primaryTotal ? money(primaryTotal.allocated, primaryTotal.currency) : page ? "₹0.00" : "—"}
        </strong>
        <span className="pay-stat-sub">
          <span>{allocatedCount} fully matched</span>
          <span>{allocatedPct}%</span>
        </span>
        <div className="pay-progress" aria-hidden="true"><i style={{width: `${allocatedPct}%`}}/></div>
      </button>

      <button type="button" className="pay-stat-card is-warn"
        aria-pressed={reversedCount > 0 && statusFilter === "reversed"}
        onClick={() => setStatusFilter(current => reversedCount > 0 ? (current === "reversed" ? "all" : "reversed") : "all")}>
        <div className="pay-stat-top">
          <span>Reconciliation rate</span>
          <span className="pay-stat-icon" aria-hidden="true"><TrendingUp size={17}/></span>
        </div>
        <strong className="pay-stat-value">{page ? `${allocatedPct}%` : "—"}</strong>
        <span className="pay-stat-sub">
          <span>{reversedCount > 0 ? `${reversedCount} with reversal` : "No reversals"}</span>
          <span>{primaryTotal?.currency ?? "INR"}</span>
        </span>
      </button>

      <button type="button" className="pay-stat-card is-rose"
        aria-pressed={statusFilter === "unallocated"}
        onClick={() => setStatusFilter(current => current === "unallocated" ? "all" : "unallocated")}>
        <div className="pay-stat-top">
          <span>Unallocated balance</span>
          <span className="pay-stat-icon" aria-hidden="true"><Clock size={17}/></span>
        </div>
        <strong className="pay-stat-value">
          {primaryTotal ? money(primaryTotal.remaining, primaryTotal.currency) : page ? "₹0.00" : "—"}
        </strong>
        <span className="pay-stat-sub">
          <span>{unallocatedCount > 0 ? `${unallocatedCount} awaiting match` : "All funds matched"}</span>
        </span>
      </button>
    </section>

    {extraTotals.length > 0 && <div className="pay-currency-strip" aria-label="Additional currencies">
      <strong>Other currencies:</strong>
      {extraTotals.map(total => <span className="pay-currency-pill" key={total.currency}>
        <strong>{total.currency}</strong>
        <span>{money(total.received, total.currency)} received</span>
        <span>· {money(total.allocated, total.currency)} applied</span>
        <span>· {money(total.remaining, total.currency)} unallocated</span>
      </span>)}
    </div>}

    {editor && showImport && <PaymentCsvPanel buyers={buyers} onClose={() => setShowImport(false)}
      onCommit={accepted => {
        setShowImport(false);
        setNotice(`Imported ${accepted} payment ${accepted === 1 ? "record" : "records"}.`);
        void load();
      }}/>}

    {/* Unified Payments & Allocations Ledger */}
    <section className="pay-ledger-card" aria-label="Payments and allocations">
      <div className="pay-ledger-header">
        <div>
          <h2>Payments &amp; allocations</h2>
          <p>Search transactions, match unallocated balances to open invoices, or inspect allocation history.</p>
        </div>
        <span className="count-pill">{visible.length} {visible.length === 1 ? "payment" : "payments"}</span>
      </div>

      <div className="pay-toolbar">
        <div className="pay-toolbar-left">
          <div className="pay-search">
            <Search size={15} aria-hidden="true"/>
            <input type="search" value={search} placeholder="Search reference, buyer, or invoice…"
              aria-label="Search payments" onChange={event => setSearch(event.target.value)}/>
            {search && <button type="button" className="pay-search-clear" aria-label="Clear search"
              onClick={() => setSearch("")}><X size={14}/></button>}
          </div>
          <select className="pay-buyer-select" aria-label="Filter by buyer" value={buyerFilter}
            onChange={event => setBuyerFilter(event.target.value)}>
            <option value="">All buyers</option>
            {buyers.map(buyer => <option key={buyer.id} value={buyer.id}>{buyer.name}</option>)}
          </select>
        </div>

        <div className="pay-filter-pills" role="group" aria-label="Filter by allocation status">
          {([
            ["all", `All (${items.length})`],
            ["unallocated", `Needs matching${unallocatedCount ? ` (${unallocatedCount})` : ""}`],
            ["allocated", `Allocated (${allocatedCount})`],
            ...(reversedCount > 0 ? [["reversed", `Reversed (${reversedCount})`] as [LedgerFilter, string]] : []),
          ] as [LedgerFilter, string][]).map(([key, label]) => <button key={key} type="button"
            className="pay-filter-pill" aria-pressed={statusFilter === key}
            onClick={() => setStatusFilter(key)}>{label}</button>)}
        </div>
      </div>

      {!page && <div className="pay-empty" role="status"><p>Loading payments…</p></div>}

      {page && !visible.length && <div className="pay-empty">
        <span className="pay-stat-icon" style={{width: "3rem", height: "3rem"}}><CreditCard size={22}/></span>
        <strong>{items.length ? "No payments match your filters" : "No payments recorded yet"}</strong>
        <p>{items.length ? "Try clearing your search or status filter."
          : "Import a CSV of received payments or confirm a buyer receipt from Collections."}</p>
        {(search || buyerFilter || statusFilter !== "all") ? <button type="button" className="secondary"
          onClick={() => {setSearch(""); setBuyerFilter(""); setStatusFilter("all");}}>Reset filters</button>
          : editor && !showImport ? <button type="button" onClick={() => setShowImport(true)}>
            <Upload size={15}/> Import payments CSV
          </button> : null}
      </div>}

      {!!visible.length && <div className="pay-list">
        {visible.map(row => {
          const buyerName = buyers.find(b => b.id === row.buyer_id)?.name ?? row.buyer_id;
          const activeAllocs = row.allocations?.filter(a => !a.reversal) ?? [];
          const hasUnallocated = Number(row.remaining) > 0;
          const isOpen = !!expanded[row.id] || reversal?.paymentId === row.id;
          return <article className={"pay-row" + (isOpen ? " is-open" : "")} key={row.id}>
            <div className="pay-row-summary" onClick={() => toggleRow(row.id)}>
              <span className={"pay-row-icon" + (hasUnallocated ? " is-unallocated" : "")} aria-hidden="true">
                {hasUnallocated ? <Clock size={18}/> : <CheckCircle2 size={18}/>}
              </span>

              <div className="pay-row-main">
                <div className="pay-row-ref-line">
                  <span className="pay-row-ref">{row.reference}</span>
                  <StatusBadge tone={hasUnallocated ? "warning" : "success"}>
                    {hasUnallocated ? (Number(row.allocated) > 0 ? "Part allocated" : "Unallocated") : "Allocated"}
                  </StatusBadge>
                </div>
                <div className="pay-row-meta">
                  <strong>{buyerName}</strong>
                  <span>·</span>
                  <span>Received {row.received_date}</span>
                </div>
              </div>

              <div className="pay-row-applied">
                {activeAllocs.length ? activeAllocs.map(item => <span className="pay-inv-chip" key={item.id}>
                  Inv {item.number} · {money(item.amount, row.currency)}
                </span>) : <span className="pay-inv-chip is-empty">No invoice matched</span>}
              </div>

              <div className="pay-row-amount">
                <strong>{money(row.amount, row.currency)}</strong>
                <small className={hasUnallocated ? "is-warn" : undefined}>
                  {hasUnallocated ? `${money(row.remaining, row.currency)} unallocated`
                    : `${money(row.allocated, row.currency)} allocated`}
                </small>
              </div>

              <div className="pay-row-actions" onClick={event => event.stopPropagation()}>
                {editor && hasUnallocated && <button type="button" className="pay-match-btn" disabled={busy}
                  onClick={() => void review(row)}>
                  <GitCompareArrows size={14}/> Match
                </button>}
                <button type="button" className="secondary pay-expand-btn" aria-expanded={isOpen}
                  aria-label={`${isOpen ? "Hide" : "Show"} allocations for ${row.reference}`}
                  onClick={() => toggleRow(row.id)}>
                  <span>Details</span>
                  <ChevronDown size={15} className="pay-chevron"/>
                </button>
              </div>
            </div>

            {isOpen && <div className="pay-detail">
              <div className="pay-detail-head">
                <span>
                  <strong>{money(row.allocated, row.currency)}</strong> allocated · <strong>{money(row.remaining, row.currency)}</strong> unallocated
                </span>
                {editor && hasUnallocated && <button type="button" className="secondary" style={{minHeight: "2rem", padding: ".32rem .7rem", fontSize: ".78rem"}}
                  disabled={busy} onClick={() => void review(row)}>
                  <GitCompareArrows size={14}/> Find matching invoices
                </button>}
              </div>

              {row.allocations?.length ? <div className="pay-detail-table-wrap">
                <table aria-label={"Allocations for " + row.reference}>
                  <thead><tr>
                    <th>Invoice</th><th>Invoice date</th><th>Invoice total</th><th>Applied</th>
                    <th>Allocation date</th><th>Total paid on invoice</th><th>Remaining balance</th><th>Correction</th>
                  </tr></thead>
                  <tbody>{row.allocations.map(item => <tr key={item.id}>
                    <td><strong>{item.number}</strong></td>
                    <td>{item.issue_date}</td>
                    <td>{money(item.invoice_total, row.currency)}</td>
                    <td><strong>{money(item.amount, row.currency)}</strong></td>
                    <td>{item.allocated_at ? dateTimeLabel(item.allocated_at) : "Unavailable"}</td>
                    <td>{money(item.invoice_paid, row.currency)}</td>
                    <td>{money(item.invoice_outstanding, row.currency)}</td>
                    <td>{item.reversal ? <div>
                      <StatusBadge tone="danger">Reversed · {money(item.reversal.amount, row.currency)}</StatusBadge>
                      <small style={{display: "block", marginTop: ".25rem"}}>
                        {dateTimeLabel(item.reversal.reversed_at)} · {item.reversal.reversed_by_name}
                      </small>
                      <div className="allocation-reversal-reason">{item.reversal.reason}</div>
                    </div> : editor ? <button type="button" className="secondary"
                      style={{minHeight: "1.95rem", padding: ".3rem .65rem", fontSize: ".78rem"}}
                      disabled={busy} aria-label={"Reverse allocation to " + item.number}
                      onClick={() => {
                        setSelection(undefined); setApproval(undefined); setError(""); setNotice("");
                        setReversal({paymentId: row.id, entry: item, key: crypto.randomUUID()});
                      }}>
                      <RotateCcw size={13}/> Reverse
                    </button> : "—"}</td>
                  </tr>)}</tbody>
                </table>
              </div> : <p style={{margin: ".25rem 0", fontSize: ".85rem"}}>
                {row.allocations ? "No invoices have been allocated to this payment yet." : "Allocation history unavailable."}
              </p>}

              {reversal?.paymentId === row.id && <form key={reversal.key} className="allocation-reversal-form" onSubmit={reverseAllocation}>
                <h3 style={{margin: "0 0 .35rem"}}>Reverse allocation to Invoice {reversal.entry.number}</h3>
                <p style={{margin: "0 0 .75rem"}}>
                  {money(reversal.entry.amount, row.currency)} will return to this payment’s unallocated balance and become due on the invoice again.
                </p>
                {error && <p role="alert" className="error">{error}</p>}
                <label>Reason for reversal<textarea name="reason" rows={2} maxLength={500} required autoFocus disabled={busy}/></label>
                <div className="actions">
                  <button type="submit" className="danger" disabled={busy}>{busy ? "Reversing…" : "Confirm reversal"}</button>
                  <button type="button" className="secondary" disabled={busy} onClick={() => {
                    setReversal(undefined); setError("");
                  }}>Cancel</button>
                </div>
              </form>}
            </div>}
          </article>;
        })}
      </div>}

      {(offset > 0 || page?.has_more) && <div className="pay-pager">
        <button type="button" className="secondary" disabled={!offset || busy}
          onClick={() => {setReversal(undefined); setError(""); setOffset(Math.max(0, offset - 50));}}>
          <ArrowLeft size={14}/> Previous
        </button>
        <button type="button" className="secondary" disabled={!page?.has_more || busy}
          onClick={() => {setReversal(undefined); setError(""); setOffset(offset + 50);}}>
          Next <ArrowRight size={14}/>
        </button>
      </div>}
    </section>

    {/* Interactive Match & Allocate Modal */}
    {selection && <div className="pay-modal-backdrop" onClick={event => {
      if (event.target === event.currentTarget && !busy) {setSelection(undefined); setApproval(undefined);}
    }}>
      <section role="dialog" aria-modal="true" aria-label={`Match payment ${selection.payment.reference}`}
        className="pay-modal" onKeyDown={event => {
          if (event.key === "Escape" && !busy) {setSelection(undefined); setApproval(undefined);}
        }}>
        <div className="pay-modal-head">
          <div>
            <span className="eyebrow">RECONCILIATION MATCH</span>
            <h2>Match payment {selection.payment.reference}</h2>
          </div>
          <button type="button" className="secondary" disabled={busy} aria-label="Close match dialog"
            onClick={() => {setSelection(undefined); setApproval(undefined);}}>
            <X size={18}/>
          </button>
        </div>

        <div className="pay-modal-summary">
          <span><strong>{buyers.find(b => b.id === selection.payment.buyer_id)?.name ?? "Buyer"}</strong> · Received {selection.payment.received_date}</span>
          <strong>{money(selection.payment.remaining, selection.payment.currency)} available to allocate</strong>
        </div>

        {!selection.candidates.length ? <div className="pay-empty" style={{padding: "1.5rem 1rem"}}>
          <p>No outstanding invoices found for this buyer.</p>
        </div> : <div className="pay-candidate-list" role="group" aria-label="Candidate invoices">
          {selection.candidates.map(inv => {
            const active = approval?.invoice.id === inv.id;
            return <button key={inv.id} type="button" className="pay-candidate-btn" aria-pressed={active} disabled={busy}
              onClick={() => setApproval({invoice: inv, key: crypto.randomUUID()})}>
              <div>
                <strong>Invoice {inv.number}</strong>
                <small style={{display: "block", color: "#567065", marginTop: ".15rem"}}>
                  Issued {inv.issue_date}{inv.due_date ? ` · Due ${inv.due_date}` : ""}
                </small>
              </div>
              <div style={{textAlign: "right"}}>
                <strong style={{display: "block", fontVariantNumeric: "tabular-nums"}}>
                  {money(inv.outstanding, inv.currency)} due
                </strong>
                {inv.reference_match && <StatusBadge tone="success">Reference match</StatusBadge>}
              </div>
            </button>;
          })}
        </div>}

        {approval && <form key={approval.key} className="pay-allocate-form" onSubmit={allocate}>
          <label>Amount to allocate to Invoice {approval.invoice.number} ({approval.invoice.currency})
            <input name="amount" type="number" step=".01" min=".01" defaultValue={approval.invoice.suggested} required/>
          </label>
          <div className="actions">
            <button type="submit" disabled={busy}><Check size={15}/> {busy ? "Saving…" : "Approve allocation"}</button>
            <button type="button" className="secondary" disabled={busy} onClick={() => setApproval(undefined)}>Cancel</button>
          </div>
        </form>}
      </section>
    </div>}
  </div>;
}
