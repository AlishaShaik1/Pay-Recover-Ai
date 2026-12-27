import { PageHero, StatusBadge } from "./SupplierUI";
import { CallBuyerPanel } from "./LiveCalls";
import { useEffect, useRef, useState } from "react";
import type { DragEvent, FormEvent, ReactNode } from "react";
import {
  AlertTriangle, ArrowDownToLine, ArrowRight, ChevronDown, CircleAlert, Clock3, CreditCard, FileCheck2, FileText,
  ListChecks, Plus, RefreshCw, ShieldCheck, TrendingUp, Upload, Users, Wallet, X,
} from "lucide-react";
import { api, download } from "./api/client";
import type { Buyer, BuyerPage } from "./api/client";
import { type InvoiceWorkflow, workflowLabel } from "./invoiceWorkflow";
import { unpaidDueLabel } from "./invoiceDueStatus";
import "./invoice-register.css";
import "./workbench-pages.css";

type Page<T> = {items: T[]; has_more: boolean};
type Invoice = {
  id: string; buyer_id: string; number: string; issue_date: string; due_date: string | null;
  total: string; paid: string; outstanding: string; status: string; po_reference: string | null;
  po_total: string | null; po_total_matches: boolean | null;
  currency: string; total_inr: string; outstanding_inr: string;
  inr_rate: string | null; rate_date: string | null; rate_source: string | null;
  buyer_name?: string; ap_workflow?: InvoiceWorkflow | null;
};
type Detail = Invoice & {documents: string[]; items: {description: string; amount: string}[];
  allocations: {payment_id: string; amount: string}[]};
type Document = {id: string; job_id: string; status: string; invoice_id: string | null; vision_consent: boolean; media_type: string;
  job?: {queued_at: number; finished_at: number | null; attempts: number; retry_at: number | null}; extraction: {
  fields?: Record<string, string>; issues?: string[]; text?: string;
  evidence?: Record<string, {page: number; text: string}[]>;
  suggested_buyer_id?: string;
  analysis_error?: {code: string; message: string; http_status?: number};
}};
type QueueFilter = "queued" | "needs_review" | "attention";
type QueuePage = Page<Document> & {counts?: Record<QueueFilter, number>};
export const invoiceMoney = (value: string, currency: string) => new Intl.NumberFormat("en-IN", {
  style: "currency", currency,
}).format(Number(value));
export type BuyerFinancials = {bill_count: number; billed_inr: string; received_inr: string; outstanding_inr: string};
type BuyerReceipt = {id: string; reference: string; invoice_number: string | null; received_date: string; currency: string;
  amount: string; unallocated: string; allocations: {number: string; amount: string}[]};
type BuyerReceipts = Page<BuyerReceipt> & {totals: Record<string, string>};
const jobTime = (seconds: number) => new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium", timeStyle: "short",
}).format(seconds * 1000);
const draftType: Record<string, string> = {"application/pdf": "PDF", "image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WebP"};
type Preview = {accepted: number; errors: string[]; rows: Record<string, string | null>[]};
type Ageing = {as_of: string; outstanding: string; overdue: string; buckets: Record<string, string>; buyers: Record<string, string>};

const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Request failed";

function draftAnalysisError(document: Document) {
  if (document.status !== "needs_review" || !document.vision_consent) return undefined;
  if (document.extraction.analysis_error) return document.extraction.analysis_error.message;
  // Older drafts recorded the provider's failure only as a review issue.
  return document.extraction.issues?.find(issue => issue.startsWith("Groq ") || issue.startsWith("Groq's ") ||
    issue.startsWith("AI extraction was unavailable"));
}

function waitingForGroq(document: Document) {
  return document.status === "queued" && document.extraction.analysis_error?.http_status === 429;
}
function draftStatus(document: Document) {
  if (document.status === "reviewed") return {label: "Saved", tone: "done"};
  if (document.status === "rejected") return {label: "File rejected", tone: "attention"};
  if (document.status === "queued") return {
    label: waitingForGroq(document) ? "Rate-limited" : document.vision_consent ? "Queued for analysis" : "Awaiting review",
    tone: "queued",
  };
  if (draftAnalysisError(document)) return {label: "Analysis failed", tone: "attention"};
  return {label: "Needs review", tone: "review"};
}
const labels: Record<string, string> = {
  not_due: "Not due", due_today: "Due today", "1_30": "1–30 days", "31_60": "31–60 days",
  "61_90": "61–90 days", "90_plus": "91+ days", unknown: "Unknown due date",
};

function useBuyers(version = 0, enabled = true) {
  const [buyers, setBuyers] = useState<Buyer[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    (async () => {
      const all: Buyer[] = [];
      for (let offset = 0; !cancelled; offset += 50) {
        const page = await api<BuyerPage>("/buyers?offset=" + offset);
        all.push(...page.items);
        if (!page.items.length || all.length >= page.total) break;
      }
      if (!cancelled) setBuyers(all);
    })().catch(error => { if (!cancelled) setError(errorMessage(error)); });
    return () => { cancelled = true; };
  }, [version, enabled]);
  return {buyers, error};
}

function Pager({offset, more, setOffset}: {offset: number; more: boolean; setOffset: (offset: number) => void}) {
  if (!offset && !more) return null;
  return <div className="actions">
    <button className="secondary" disabled={!offset} onClick={() => setOffset(offset - 50)}>Previous</button>
    <button className="secondary" disabled={!more} onClick={() => setOffset(offset + 50)}>Next</button>
  </div>;
}

function CsvImport({kind, buyers, onCommit}: {kind: "invoices" | "payments"; buyers: Buyer[]; onCommit: () => void}) {
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const headers = kind === "invoices"
    ? "buyer_id,number,issue_date,due_date,total,po_reference,po_total,currency,inr_rate,rate_date,rate_source"
    : "buyer_id,reference,received_date,amount,invoice_number,currency";
  async function send(confirm: boolean) {
    if (!file) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await api<Preview>("/imports/" + kind + "?confirm=" + confirm, "POST",
        new Blob([file], {type: "text/csv"}));
      if (confirm && !result.errors.length) {
        setPreview(undefined);
        setNotice("Imported " + result.accepted + " records.");
        onCommit();
      } else setPreview(result);
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(false); }
  }
  return <section className="card">
    <h2>Import {kind} from CSV</h2>
    <details><summary>CSV format and buyer IDs</summary><p>Use these column names and YYYY-MM-DD dates.</p>
      <pre>{headers}</pre><ul>{buyers.map(buyer => <li key={buyer.id}>{buyer.name} · <code>{buyer.id}</code></li>)}</ul>
    </details>
    <label>CSV file<input type="file" accept=".csv,text/csv" disabled={busy}
      onChange={event => {setFile(event.target.files?.[0]); setPreview(undefined); setNotice("");}}/></label>
    <button className="secondary" disabled={!file || busy} onClick={() => send(false)}>Preview CSV</button>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {preview && <div>
      <p>{preview.accepted} valid rows. {preview.errors.length} errors.</p>
      {preview.errors.length > 0 && <ul>{preview.errors.map(error => <li key={error}>{error}</li>)}</ul>}
      {preview.rows.length > 0 && <div className="table-scroll"><table><thead><tr>
        {Object.keys(preview.rows[0]).filter(key => !["items", "document_id", "buyer_name"].includes(key)).map(key => <th key={key}>{key}</th>)}
      </tr></thead><tbody>{preview.rows.map((row, index) => <tr key={index}>
        {Object.entries(row).filter(([key]) => !["items", "document_id", "buyer_name"].includes(key)).map(([key, value]) =>
          <td key={key}>{key === "buyer_id" ? buyers.find(buyer => buyer.id === value)?.name ?? value : value}</td>)}
      </tr>)}</tbody></table></div>}
      <button disabled={busy || !!preview.errors.length || !preview.accepted} onClick={() => send(true)}>Confirm import</button>
    </div>}
  </section>;
}

function InvoiceForm({buyers, document, onSave}: {buyers: Buyer[]; document?: Document; onSave: (invoice: Invoice) => void}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [lines, setLines] = useState<string[]>([]);
  const [po, setPo] = useState<Document["extraction"]>();
  const [poBusy, setPoBusy] = useState(false);
  const [prepareAp, setPrepareAp] = useState(true);
  const fields = document?.extraction.fields ?? {};
  const suggestedBuyer = fields.buyer?.trim().toLowerCase();
  const matchingBuyers = buyers.filter(buyer => buyer.name.trim().toLowerCase() === suggestedBuyer);
  const suggestedId = document?.extraction.suggested_buyer_id;
  const [buyerChoice, setBuyerChoice] = useState(suggestedId ?? (matchingBuyers.length === 1
    ? matchingBuyers[0].id : !buyers.length || fields.buyer ? "new" : ""));
  const [currency, setCurrency] = useState(document ? fields.currency ?? "" : "INR");
  const foreign = !!currency && currency !== "INR";
  async function analyzePo(file: File, form: HTMLFormElement) {
    setPoBusy(true); setError(""); setPo(undefined);
    try {
      const mediaType = Object.keys(draftType).find(type => {
        const ext = file.name.split(".").pop()?.toLowerCase();
        return draftType[type].toLowerCase() === (ext === "jpg" ? "jpeg" : ext);
      });
      const result = await api<Document["extraction"]>("/purchase-order-extraction", "POST",
        new Blob([file], {type: mediaType ?? file.type}));
      setPo(result);
      const suggested = result.fields;
      const reference = form.elements.namedItem("po_reference") as HTMLInputElement;
      const total = form.elements.namedItem("po_total") as HTMLInputElement;
      const currentCurrency = (form.elements.namedItem("currency") as HTMLSelectElement).value;
      if (suggested?.number && !reference.value) reference.value = suggested.number;
      if (suggested?.total && suggested.currency === currentCurrency && !total.value) total.value = suggested.total;
    } catch (error) {setError(errorMessage(error));}
    finally {setPoBusy(false);}
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true); setError("");
    try {
      const saved = await api<Invoice>("/invoices?prepare_ap=" + prepareAp, "POST", {...Object.fromEntries(data), due_date: data.get("due_date") || null,
        buyer_id: buyerChoice === "new" ? null : buyerChoice,
        po_reference: data.get("po_reference") || null, po_total: data.get("po_total") || null, document_id: document?.id,
        items: lines.map((_, index) => ({
          description: data.get("description_" + index), amount: data.get("amount_" + index),
        })),
      });
      onSave(saved);
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(false); }
  }
  return <section className="card"><h2>{document ? "Confirm invoice fields" : "Enter invoice"}</h2>
    <form onSubmit={save}>
      <label>Purchase order file <small>Optional. Sends locally extracted text to Groq for review.</small>
        <input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp" disabled={busy || poBusy}
          onChange={event => {
            const file = event.currentTarget.files?.[0];
            const form = event.currentTarget.form;
            event.currentTarget.value = "";
            if (file && form) void analyzePo(file, form);
          }}/>
      </label>
      {poBusy && <p role="status">Reading purchase order…</p>}
      {po && <div className="invoice-review-issues">
        {po.fields?.number && <p>Suggested PO reference · {po.fields.number}</p>}
        {po.fields?.issue_date && <p>PO issue date · {po.fields.issue_date}</p>}
        {po.fields?.total && <p>Suggested PO total · {po.fields.currency ?? "Currency unconfirmed"} {po.fields.total}</p>}
        {po.fields?.total && po.fields.currency !== currency && <p>Confirm the PO currency before comparing totals.</p>}
        {po.issues?.map(issue => <p key={issue}>{issue}</p>)}
        {Object.entries(po.evidence ?? {}).map(([field, evidence]) => <p key={field}>
          {field.replaceAll("_", " ")} · {evidence.map(item => "Page " + item.page + " — " + item.text).join(" / ")}</p>)}
      </div>}
      <div className="form-grid">
        <label>Buyer<select aria-label="Buyer" required value={buyerChoice} onChange={event => setBuyerChoice(event.target.value)}>
          <option value="" disabled>Select buyer</option>
          {buyers.map(buyer => <option key={buyer.id} value={buyer.id}>{buyer.name}</option>)}
          {suggestedId && !buyers.some(buyer => buyer.id === suggestedId) &&
            <option value={suggestedId}>{fields.buyer}</option>}
          <option value="new">Add a new buyer</option>
        </select></label>
        {buyerChoice === "new" && <label>New buyer name<input name="buyer_name" required maxLength={120}
          defaultValue={fields.buyer} placeholder="Name on the invoice"/></label>}
        <label>Invoice number<input name="number" required maxLength={120} defaultValue={fields.number}/></label>
        <label>Issue date<input name="issue_date" type="date" required defaultValue={fields.issue_date}/></label>
        <label>Due date<input name="due_date" type="date" defaultValue={fields.due_date}/></label>
        <label>Invoice currency<select aria-label="Invoice currency" name="currency" required value={currency}
          onChange={event => {
            const total = event.currentTarget.form?.elements.namedItem("po_total") as HTMLInputElement | undefined;
            if (total?.value && po?.fields?.total === total.value && po.fields.currency !== event.target.value) total.value = "";
            setCurrency(event.target.value);
          }}>
          <option value="" disabled>Confirm currency</option>
          {["INR", "USD", "EUR", "CAD", "GBP"].map(value => <option key={value}>{value}</option>)}
        </select></label>
        <label>{currency ? "Total (" + currency + ")" : "Total"}<input name="total" type="number" min=".01" step=".01" required defaultValue={fields.total}/></label>
        <label>Purchase order reference<input name="po_reference" maxLength={120} defaultValue={fields.po_reference}/></label>
        <label>Purchase order total (invoice currency)<input name="po_total" type="number" min=".01" step=".01"/></label>
        {foreign && <>
          <label>INR per 1 {currency}<input name="inr_rate" type="number" min=".00000001" max="10000" step=".00000001" required/></label>
          <label>Exchange rate date<input name="rate_date" type="date" required/></label>
          <label>Exchange rate source<input name="rate_source" maxLength={120} required placeholder="Bank or published reference"/></label>
        </>}
      </div>
      {lines.map((id, index) => <div className="form-grid" key={id}>
        <label>Line {index + 1} description<input required name={"description_" + index} maxLength={240}/></label>
        <label>Line {index + 1} amount<input required name={"amount_" + index} type="number" min=".01" step=".01"/></label>
      </div>)}
      {error && <p role="alert" className="error">{error}</p>}
      {buyerChoice === "new" && <p>The buyer is added to the directory when you save the invoice.</p>}
      <label className="invoice-checkbox"><input type="checkbox" checked={prepareAp} disabled={busy}
        onChange={event => setPrepareAp(event.target.checked)}/> Prepare the Buyer Portal submission on save</label>
      {prepareAp && <p>If the buyer’s portal account is active, PayRecover queues the invoice for your approval in Agent Centre.</p>}
      <div className="actions"><button disabled={busy || poBusy}>Save verified invoice</button>
        <button type="button" className="secondary" disabled={busy || lines.length >= 100}
          onClick={() => setLines([...lines, crypto.randomUUID()])}>Add line item</button>
        {!!lines.length && <button type="button" className="secondary" disabled={busy}
          onClick={() => setLines(lines.slice(0, -1))}>Remove last line</button>}
      </div>
    </form>
  </section>;
}

export function Invoices({editor, admin, active, dueFilter, dueFilterRevision, initialInvoice, openCalls, openWorkflow, paymentVersion}: {
  editor: boolean; admin: boolean; active: boolean; openCalls: () => void; openWorkflow: (id: string) => void;
  dueFilter?: "due" | "overdue"; dueFilterRevision: number;
  initialInvoice?: {id: string; buyerId: string; nonce: number}; paymentVersion: string;
}) {
  const [buyerVersion, setBuyerVersion] = useState(0);
  const {buyers, error: buyerError} = useBuyers(buyerVersion, active);
  const [page, setPage] = useState<Page<Invoice> & {as_of: string}>();
  const [offset, setOffset] = useState(0);
  const [filter, setFilter] = useState("");
  const [buyer, setBuyer] = useState("");
  const [documents, setDocuments] = useState<QueuePage>();
  const [tab, setTab] = useState<"queue" | "register">("queue");
  const [queueFilter, setQueueFilter] = useState<QueueFilter | "">("");
  const [capture, setCapture] = useState<"upload" | "csv">();
  const [documentOffset, setDocumentOffset] = useState(0);
  const [openIds, setOpenIds] = useState<string[]>([]);
  const [callInvoice, setCallInvoice] = useState<Invoice>();
  const [detailsById, setDetailsById] = useState<Record<string, Detail>>({});
  const [startedWorkflows, setStartedWorkflows] = useState<Record<string, InvoiceWorkflow>>({});
  const [startingId, setStartingId] = useState<string>();
  const [workflowError, setWorkflowError] = useState<{id: string; message: string}>();
  const starting = useRef(false);
  const [document, setDocument] = useState<Document>();
  const [manual, setManual] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const [visionAvailable, setVisionAvailable] = useState(false);
  const [autoAnalyze, setAutoAnalyze] = useState(false);
  const [previewUrl, setPreviewUrl] = useState("");
  const [notice, setNotice] = useState("");
  const [visionCheck, setVisionCheck] = useState<{ok: boolean; message: string}>();
  const [checkingVision, setCheckingVision] = useState(false);
  const [pausedPolling, setPausedPolling] = useState("");
  const [draggingFile, setDraggingFile] = useState(false);
  const reviewSection = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!dueFilter) return;
    setTab("register");
    setFilter(dueFilter);
    setBuyer("");
    setOffset(0);
  }, [dueFilter, dueFilterRevision]);
  useEffect(() => {
    if (!initialInvoice) return;
    setTab("register");
    setFilter("");
    setBuyer(initialInvoice.buyerId);
    setOffset(0);
    setOpenIds(prev => prev.includes(initialInvoice.id) ? prev : [...prev, initialInvoice.id]);
    window.setTimeout(() => {
      window.document.getElementById("inv-row-" + initialInvoice.id)?.scrollIntoView({behavior: "smooth", block: "center"});
    }, 120);
  }, [initialInvoice]);
  useEffect(() => {
    if (!active) return;
    api<{vision_configured: boolean}>("/invoice-extraction/config")
      .then(config => setVisionAvailable(config.vision_configured)).catch(() => setVisionAvailable(false));
  }, [active]);
  const reload = () => setVersion(value => value + 1);
  const queueUrl = "/invoice-documents?offset=" + documentOffset + (queueFilter ? "&queue=" + queueFilter : "");
  useEffect(() => {
    if (!active) return;
    let current = true;
    api<QueuePage>(queueUrl).then(result => {if (current) setDocuments(result);})
      .catch(failure => {if (current) setError(errorMessage(failure));});
    return () => {current = false;};
  }, [active, queueUrl, version]);
  useEffect(() => {
    if (!active) return;
    let current = true;
    const params = new URLSearchParams({offset: String(offset)});
    if (filter) params.set("status", filter);
    if (buyer) params.set("buyer_id", buyer);
    api<Page<Invoice> & {as_of: string}>("/invoices?" + params).then(result => {if (current) setPage(result);})
      .catch(error => {if (current) setError(errorMessage(error));});
    return () => { current = false; };
  }, [active, offset, filter, buyer, version, paymentVersion]);
  const queuedJobs = documents?.items.filter(doc => doc.status === "queued" && doc.vision_consent)
    .map(doc => doc.job_id).join(",") ?? "";
  const selectedQueuedId = document?.status === "queued" && document.vision_consent ? document.id : undefined;
  const pollKey = JSON.stringify([queuedJobs, selectedQueuedId, queueUrl, version]);
  const pollingPaused = pollKey === pausedPolling;
  useEffect(() => {
    if (!active || (!queuedJobs && !selectedQueuedId) || pollingPaused) return;
    const pendingJobs = new Set(queuedJobs.split(","));
    const delays = [3000, 6000, 12000, 20000, 30000, 30000];
    let current = true;
    let timer: number;
    const poll = async (attempt: number) => {
      try {
        const result = await api<QueuePage>(queueUrl);
        const selected = selectedQueuedId && (result.items.find(doc => doc.id === selectedQueuedId)
          ?? await api<Document>("/invoice-documents/" + selectedQueuedId));
        if (!current) return;
        setDocuments(result);
        if (selected) setDocument(current => current?.id === selected.id ? selected : current);
        if ((selected && selected.status !== "queued") ||
            result.items.some(doc => pendingJobs.has(doc.job_id) && doc.status !== "queued") ||
            (queueFilter === "queued" && result.items.length < pendingJobs.size)) {
          setBuyerVersion(value => value + 1);
        }
        if (!result.items.some(doc => doc.status === "queued" && doc.vision_consent) &&
            (!selected || selected.status !== "queued")) return;
      } catch (error) {
        if (!current) return;
        setError(errorMessage(error));
      }
      if (attempt + 1 === delays.length) setPausedPolling(pollKey);
      else timer = window.setTimeout(() => void poll(attempt + 1), delays[attempt + 1]);
    };
    timer = window.setTimeout(() => void poll(0), delays[0]);
    return () => {current = false; window.clearTimeout(timer);};
  }, [active, queueFilter, queueUrl, pollKey, pollingPaused, queuedJobs, selectedQueuedId]);
  const selectedId = document?.id;
  useEffect(() => {
    setPreviewUrl("");
    if (!selectedId) return;
    let active = true;
    let url = "";
    api<Blob>("/invoice-documents/" + selectedId + "/download").then(blob => {
      if (!active) return;
      url = URL.createObjectURL(blob);
      setPreviewUrl(url);
    }).catch(error => {if (active) setError(errorMessage(error));});
    return () => {active = false; if (url) URL.revokeObjectURL(url);};
  }, [selectedId, document?.media_type]);
  useEffect(() => {
    if (selectedId || manual) reviewSection.current?.scrollIntoView({block: "start"});
  }, [selectedId, manual]);
  const openIdsKey = openIds.join(",");
  useEffect(() => {
    if (!active || !openIdsKey) return;
    const ids = openIdsKey.split(",").filter(Boolean);
    let current = true;
    for (const id of ids) {
      api<Detail>("/invoices/" + id).then(result => {
        if (!current) return;
        setDetailsById(prev => ({...prev, [result.id]: result}));
      }).catch(failure => {if (current) setError(errorMessage(failure));});
    }
    return () => {current = false;};
  }, [active, openIdsKey, version, paymentVersion]);
  const fail = (error: unknown) => setError(errorMessage(error));

  function toggleInvoice(id: string) {
    setError("");
    setOpenIds(prev => prev.includes(id) ? prev.filter(item => item !== id) : [...prev, id]);
  }

  async function startWorkflow(row: Invoice) {
    if (starting.current || row.ap_workflow || startedWorkflows[row.id]) return;
    starting.current = true;
    setStartingId(row.id);
    setWorkflowError(undefined);
    try {
      const workflow = await api<InvoiceWorkflow>("/ap/workflows/" + row.id, "POST");
      setStartedWorkflows(current => ({...current, [row.id]: workflow}));
      reload();
    } catch (failure) {setWorkflowError({id: row.id, message: errorMessage(failure)});}
    finally {starting.current = false; setStartingId(undefined);}
  }

  function workflowAction(row: Invoice, compact = false) {
    const workflow = row.ap_workflow ?? startedWorkflows[row.id];
    if (workflow) return <>
      <StatusBadge tone={workflow.status === "accepted" ? "success" : workflow.status === "awaiting_approval" ? "warning" : "neutral"}>
        {workflowLabel(workflow.status)}
      </StatusBadge>
      <button type="button" className={"secondary" + (compact ? " wb-btn-sm" : "")}
        onClick={event => {event.stopPropagation(); openWorkflow(workflow.id);}}>
        Workflow <ArrowRight size={13}/>
      </button>
    </>;
    if (!editor || row.status === "paid") return null;
    return <>
      <button type="button" className={compact ? "wb-btn-sm" : undefined} disabled={!!startingId}
        onClick={event => {event.stopPropagation(); void startWorkflow(row);}}>
        <FileCheck2 size={14}/> {startingId === row.id ? "Starting…" : "Start AP"}
      </button>
      {workflowError?.id === row.id && <small className="error" role="alert">{workflowError.message}</small>}
    </>;
  }
  async function openDraft(id: string, action: "review" | "analyze") {
    setBusy(true); setError(""); setNotice("");
    try {
      const path = "/invoice-documents/" + id;
      if (editor) await api<Document>(path + "/" + action, "POST");
      setDocument(await api<Document>(path));
      setManual(false);
      reload();
    } catch (error) { fail(error); }
    finally { setBusy(false); }
  }
  async function upload(file?: File) {
    if (!file) return;
    setBusy(true); setError("");
    try {
      const formats = {pdf: "application/pdf", jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp"};
      const extension = file.name.split(".").pop()?.toLowerCase() as keyof typeof formats;
      const uploaded = await api<Document>("/invoice-documents?use_vision=" + autoAnalyze, "POST",
        new Blob([file], {type: formats[extension] ?? file.type}));
      setDocument(uploaded);
      if (uploaded.status === "queued" && !uploaded.vision_consent) {
        await openDraft(uploaded.id, "review");
      }
      setManual(false);
      reload();
    } catch (error) { fail(error); }
    finally { setBusy(false); }
  }
  const readyForAnalysis = documents?.items.filter(doc =>
    (doc.status === "needs_review" && !doc.extraction.suggested_buyer_id) ||
    (doc.status === "queued" && !doc.vision_consent)) ?? [];
  async function analyzeDrafts() {
    setBusy(true); setError(""); setNotice("");
    let queued = 0;
    try {
      for (const draft of readyForAnalysis) {
        await api<Document>("/invoice-documents/" + draft.id + "/analyze", "POST");
        queued++;
      }
    } catch (error) { fail(error); }
    finally {
      if (queued) setNotice("Queued " + queued + " draft(s). Check the results beside each draft.");
      setBusy(false);
      reload();
    }
  }
  async function testVision() {
    setCheckingVision(true);
    setVisionCheck(undefined);
    try {
      setVisionCheck(await api<{ok: boolean; message: string}>("/invoice-extraction/check", "POST"));
    } catch (error) {
      setVisionCheck({ok: false, message: errorMessage(error)});
    } finally { setCheckingVision(false); }
  }
  const counts = documents?.counts;
  const changeQueue = (next: QueueFilter | "") => {setQueueFilter(next); setDocumentOffset(0); setTab("queue");};
  const stage = document && draftStatus(document);
  const draftFields = document?.extraction.fields ?? {};
  const draftAmount = draftFields.total && (draftFields.currency ? invoiceMoney(draftFields.total, draftFields.currency) : draftFields.total);
  return <div className="wb-stack invoice-workspace">
    <PageHero eyebrow="RECEIVABLES" title="Invoices" description="Track uploads, review AI-extracted drafts, and manage saved invoices.">
      {editor && <>
        <button type="button" className="secondary hero-quiet" onClick={() => setCapture(capture === "csv" ? undefined : "csv")}><FileText size={17}/>Import CSV</button>
        <button type="button" className="secondary hero-quiet" onClick={() => {setTab("queue"); setCapture(undefined); setDocument(undefined); setManual(true);}}><Plus size={17}/>Enter manually</button>
        <button type="button" className="secondary" onClick={() => setCapture(capture === "upload" ? undefined : "upload")}><Upload size={17}/>Upload invoice</button>
      </>}
    </PageHero>

    <div className="wb-kpis cols-3" role="group" aria-label="Draft queue totals">
      {([
        ["needs_review", "Ready for review", "Drafts ready to verify", "is-highlight", ListChecks],
        ["queued", "In queue", "Waiting for processing", "is-violet", Clock3],
        ["attention", "Needs attention", "Failed or rejected files", "is-rose", CircleAlert],
      ] as const).map(([key, label, sub, toneClass, Icon]) => {
        const val = counts?.[key];
        return <button type="button" key={key} className={`wb-kpi ${toneClass}`}
          aria-pressed={tab === "queue" && queueFilter === key}
          onClick={() => changeQueue(queueFilter === key ? "" : key)}>
          <div className="wb-kpi-top">
            <span>{label}</span>
            <span className="wb-kpi-icon" aria-hidden="true"><Icon size={17}/></span>
          </div>
          <div className="wb-kpi-value">{val ?? "—"}</div>
          <div className="wb-kpi-sub"><span>{sub}</span><ArrowRight size={14}/></div>
        </button>;
      })}
    </div>

    {(error || buyerError) && <p role="alert" className="error" style={{margin: 0}}>{error || buyerError}</p>}
    {notice && <p role="status" className="ap-notice" style={{margin: 0}}>{notice}</p>}

    {editor && capture === "upload" && <section className="wb-panel" aria-label="Upload invoice">
      <div className="wb-panel-head">
        <div>
          <h2>Upload invoice document</h2>
          <p>Drop a PDF or image invoice to extract fields automatically.</p>
        </div>
        <button type="button" className="text-button" aria-label="Close upload" onClick={() => setCapture(undefined)}><X size={18}/></button>
      </div>
      <div className="wb-panel-body">
        <div className={"wb-dropzone" + (draggingFile ? " is-dragging" : "")}
          onDragOver={(e: DragEvent<HTMLDivElement>) => {e.preventDefault(); setDraggingFile(true);}}
          onDragLeave={() => setDraggingFile(false)}
          onDrop={(e: DragEvent<HTMLDivElement>) => {
            e.preventDefault();
            setDraggingFile(false);
            const file = e.dataTransfer.files?.[0];
            if (file) {changeQueue(""); void upload(file);}
          }}>
          <input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp" aria-label="Invoice file" disabled={busy}
            onChange={event => {
              const file = event.target.files?.[0];
              event.target.value = "";
              changeQueue("");
              void upload(file);
            }}/>
          <span className="wb-dropzone-icon" aria-hidden="true"><Upload size={20}/></span>
          <strong>{busy ? "Uploading document…" : "Drop your invoice PDF or image here, or click to browse"}</strong>
          <small>PDF, JPEG, PNG or WebP · up to 5 MB</small>
        </div>
        {visionAvailable
          ? <label className="invoice-checkbox" style={{margin: 0}}>
              <input type="checkbox" checked={autoAnalyze} disabled={busy}
                onChange={event => setAutoAnalyze(event.target.checked)}/>
              Automatically analyze new uploads with Groq (locally extracted text only)
            </label>
          : <p style={{margin: 0, fontSize: ".83rem"}}>Automatic analysis needs a Groq API key configured on the backend and worker.</p>}
      </div>
    </section>}

    {editor && capture === "csv" && <CsvImport kind="invoices" buyers={buyers} onCommit={() => {setCapture(undefined); setTab("register"); reload();}}/>}

    <div className="ws-command-bar" style={{margin: 0}}>
      <div className="ws-mode-switch" role="group" aria-label="Invoice view">
        <button type="button" aria-pressed={tab === "register"} onClick={() => setTab("register")}>
          <FileCheck2 size={15} aria-hidden="true"/>
          <span>Invoice register</span>
        </button>
        <button type="button" aria-pressed={tab === "queue"} onClick={() => setTab("queue")}>
          <ListChecks size={15} aria-hidden="true"/>
          <span>Upload queue</span>
          {counts && <span className="ws-mode-count">
            {(counts.queued ?? 0) + (counts.needs_review ?? 0) + (counts.attention ?? 0)}
          </span>}
        </button>
      </div>
      <div className="ws-command-right">
        <button type="button" className="secondary ws-btn-sm" onClick={reload}>
          <RefreshCw size={14}/> Refresh
        </button>
      </div>
    </div>

    <div hidden={tab !== "queue"} style={{display: tab === "queue" ? "grid" : undefined, gap: "1rem"}}>
      <section className="wb-panel">
        <div className="wb-panel-head">
          <div>
            <h2>Uploaded drafts</h2>
            <p>Review extracted invoice fields and save drafts to move them into the invoice register.</p>
          </div>
          <div className="actions">
            {editor && visionAvailable && !!readyForAnalysis.length && <button type="button" className="wb-btn-sm" disabled={busy}
              onClick={analyzeDrafts}>Analyze visible drafts ({readyForAnalysis.length})</button>}
          </div>
        </div>

        <div className="wb-toolbar">
          <div className="wb-filter-pills" role="group" aria-label="Draft status filter">
            {([
              ["", "All drafts"],
              ["queued", "In queue"],
              ["needs_review", "Ready for review"],
              ["attention", "Needs attention"],
            ] as const).map(([val, label]) => <button key={val || "all"} type="button" className="wb-filter-pill"
              aria-pressed={queueFilter === val} onClick={() => changeQueue(val)}>{label}</button>)}
          </div>
          {editor && visionAvailable && <button className="secondary wb-btn-sm" type="button" onClick={testVision} disabled={checkingVision || busy}>
            {checkingVision ? "Testing Groq…" : "Test Groq connection"}
          </button>}
        </div>

        {visionCheck && <p role={visionCheck.ok ? "status" : "alert"} className={visionCheck.ok ? "ap-notice" : "error"}
          style={{margin: ".85rem 1.3rem 0"}}>{visionCheck.message}</p>}
        {(queuedJobs || selectedQueuedId) && pollingPaused && <p role="status" className="supplier-notice"
          style={{margin: ".85rem 1.3rem 0"}}>Some drafts are still queued. Check that the local worker is running, then click Refresh.</p>}

        <div style={{padding: documents?.items.length ? "1rem 1.3rem" : 0}}>
          {documents?.items.length ? <div className="wb-table-frame"><table className="invoice-table" aria-label="Uploaded drafts">
            <thead><tr><th scope="col" className="invoice-queue-number">Queue #</th><th scope="col">Invoice / file</th><th scope="col">Buyer</th><th scope="col">Issued</th><th scope="col">Extracted total</th><th scope="col">Stage</th><th scope="col">Latest job</th><th scope="col">Action</th></tr></thead>
            <tbody>{documents.items.map((doc, index) => {
              const fields = doc.extraction.fields ?? {};
              const status = draftStatus(doc);
              const matched = buyers.find(item => item.id === doc.extraction.suggested_buyer_id);
              return <tr key={doc.id} className={selectedId === doc.id ? "selected-draft" : undefined}>
                <td className="invoice-queue-number">{documentOffset + index + 1}</td>
                <td><strong>{fields.number || "Number pending"}</strong><small>{draftType[doc.media_type]} · {doc.id.slice(0, 8)}</small></td>
                <td>{matched?.name ?? fields.buyer ?? "—"}{!matched && fields.buyer && <small>Unverified</small>}</td>
                <td>{fields.issue_date ?? "—"}</td>
                <td>{fields.total ? fields.currency ? invoiceMoney(fields.total, fields.currency) : <>{fields.total}<small>Currency unverified</small></> : "—"}</td>
                <td><span className={"invoice-status " + status.tone}>{status.label}</span></td>
                <td>{doc.job ? <><time dateTime={new Date((doc.job.finished_at ?? doc.job.queued_at) * 1000).toISOString()}>
                  {jobTime(doc.job.finished_at ?? doc.job.queued_at)}</time>
                  {!!doc.job.attempts && <small>{doc.job.attempts} {doc.job.attempts === 1 ? "attempt" : "attempts"}</small>}</> : "—"}</td>
                <td><button type="button" className="text-button" disabled={busy} onClick={() => openDraft(doc.id, "review")}>
                  {editor && doc.status === "needs_review" ? "Review draft" : "View details"}<ArrowRight size={15}/>
                </button></td>
              </tr>;
            })}</tbody>
          </table></div> : <div className="wb-empty">
            <ListChecks size={24} aria-hidden="true"/>
            <strong>{documents ? "No drafts in this view" : "Loading drafts…"}</strong>
            <p>{documents ? "Upload an invoice or switch status filters to see queued documents." : "Fetching uploaded invoice drafts."}</p>
          </div>}
          {(documentOffset > 0 || !!documents?.has_more) && <div style={{marginTop: ".85rem"}}>
            <Pager offset={documentOffset} more={!!documents?.has_more} setOffset={setDocumentOffset}/>
          </div>}
        </div>
      </section>
    {(document || manual) && <section className="invoice-review-grid" ref={reviewSection}>
    {document && <section className="wb-panel invoice-review">
      <div className="wb-panel-head">
        <div>
          <h2>{draftFields.number || "Draft details"}</h2>
          <p>{draftType[document.media_type]} · Draft {document.id.slice(0, 8)}</p>
        </div>
        <button type="button" className="text-button" aria-label="Close draft" onClick={() => setDocument(undefined)}><X size={20}/></button>
      </div>
      <div className="wb-panel-body">
        <div className="actions invoice-review-actions" style={{marginBottom: 0}}>
          {stage && <span className={"invoice-status " + stage.tone}>{stage.label}</span>}
          <button className="secondary wb-btn-sm" onClick={() => download("/invoice-documents/" + document.id + "/download").catch(fail)}><ArrowDownToLine size={15}/> Original</button>
          {editor && ["queued", "needs_review"].includes(document.status) &&
            <button className="secondary wb-btn-sm" disabled={busy || !visionAvailable || (document.status === "queued" && document.vision_consent)}
              onClick={() => openDraft(document.id, "analyze")}>Analyze with Groq</button>}
        </div>
        {!visionAvailable && document.status === "needs_review" &&
          <p style={{margin: 0}}>AI analysis needs a Groq API key. You can enter the fields and save this invoice alongside.</p>}
        {document.status === "queued" && <p role="status" style={{margin: 0}}>{waitingForGroq(document)
          ? "Groq reached its rate limit. The worker will retry this draft automatically."
          : "Waiting for the local worker to process the document."}</p>}
        {document.status === "reviewed" && <p style={{margin: 0}}>This document is already linked to an invoice.</p>}
        <dl className="inv-calm-box">
          <div><dt>Buyer</dt><dd>{buyers.find(item => item.id === document.extraction.suggested_buyer_id)?.name ?? draftFields.buyer ?? "Unconfirmed"}</dd></div>
          <div><dt>Supplier</dt><dd>{draftFields.supplier ?? "Unconfirmed"}</dd></div>
          <div><dt>Issue date</dt><dd>{draftFields.issue_date ?? "Unconfirmed"}</dd></div>
          <div><dt>Due date</dt><dd>{draftFields.due_date ?? "Unconfirmed"}</dd></div>
          <div><dt>Extracted total</dt><dd>{draftAmount || "Unconfirmed"}</dd></div>
          <div><dt>Currency</dt><dd>{draftFields.currency ?? "Unconfirmed"}</dd></div>
        </dl>
        {document.job && <details open className="invoice-disclosure"><summary>Analysis activity</summary>
          <dl className="inv-calm-box">
            <div><dt>Queued</dt><dd>{jobTime(document.job.queued_at)}</dd></div>
            <div><dt>Finished</dt><dd>{document.job.finished_at ? jobTime(document.job.finished_at) : "Pending"}</dd></div>
            <div><dt>Attempts</dt><dd>{document.job.attempts}</dd></div>
            {document.job.retry_at && <div><dt>Retry scheduled</dt><dd>{jobTime(document.job.retry_at)}</dd></div>}
          </dl>
        </details>}
        {!waitingForGroq(document) && !!document.extraction.issues?.length && <div className="invoice-review-issues">
          <h3>Review notes</h3><ul>{document.extraction.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>
        </div>}
        {!!Object.keys(document.extraction.evidence ?? {}).length && <details className="invoice-disclosure"><summary>Field evidence</summary>
          <dl className="invoice-evidence">{Object.entries(document.extraction.evidence ?? {}).map(([field, evidence]) =>
            <div key={field}><dt>{field.replaceAll("_", " ")}</dt>
              <dd>{evidence.map(item => "Page " + item.page + " — " + item.text).join(" / ")}</dd></div>)}</dl>
        </details>}
        {document.extraction.text && <details><summary>Locally extracted text</summary><pre>{document.extraction.text}</pre></details>}
        {previewUrl && <details><summary>Preview original</summary>{document.media_type === "application/pdf"
          ? <iframe className="invoice-pdf" src={previewUrl} title="Original uploaded PDF"/>
          : <img className="invoice-preview" src={previewUrl} alt="Original uploaded invoice"/>}</details>}
      </div>
    </section>}
    {editor && (manual || document?.status === "needs_review") && <div className="invoice-edit">
      {manual && <button type="button" className="text-button" onClick={() => setManual(false)}><X size={16}/>Close manual entry</button>}
      <InvoiceForm key={document?.id ?? "manual"}
      buyers={buyers} document={document} onSave={saved => {
        setManual(false); setDocument(undefined); setFilter(""); setBuyer(""); setOffset(0);
        setTab("register");
        const workflow = saved.ap_workflow;
        if (workflow) setStartedWorkflows(current => ({...current, [saved.id]: workflow}));
        setBuyerVersion(value => value + 1);
        setNotice(workflow ? "Invoice saved. PayRecover queued its submission for approval."
          : "Invoice saved and linked to its buyer.");
        reload();
        window.scrollTo({top: 0});
      }}/></div>}
    </section>}
    </div>

    <div hidden={tab !== "register"} style={{display: tab === "register" ? "grid" : undefined, gap: "1rem"}}>
    <section className="wb-panel">
      <div className="wb-panel-head">
        <div>
          <h2>Invoice register</h2>
          <p>Inspect saved balances, trigger Buyer Portal AP workflows, and review line items.</p>
        </div>
        {page && <span className="count-pill">{page.items.length} shown</span>}
      </div>

      <div className="wb-toolbar">
        <div className="wb-toolbar-left">
          <select aria-label="Buyer filter" className="wb-select" value={buyer} onChange={event => {setBuyer(event.target.value); setOffset(0);}}>
            <option value="">All buyers</option>
            {buyers.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </div>
        <div className="wb-filter-pills" role="group" aria-label="Status filter">
          {([
            ["", "All statuses"],
            ["open", "Open"],
            ["due", "Due & overdue"],
            ["overdue", "Overdue"],
            ["paid", "Paid"],
            ["unknown_due_date", "Unknown due date"],
          ] as const).map(([val, label]) => <button key={val || "all"} type="button" className="wb-filter-pill"
            aria-pressed={filter === val} onClick={() => {setFilter(val); setOffset(0);}}>{label}</button>)}
        </div>
      </div>

      {page?.items.length ? <div className="wb-list" aria-label="Saved invoices">
        {page.items.map(row => {
          const isSelected = openIds.includes(row.id);
          const buyerLabel = row.buyer_name ?? buyers.find(item => item.id === row.buyer_id)?.name ?? "Buyer unavailable";
          const totalNum = Number(row.total);
          const paidNum = Number(row.paid);
          const paidPct = totalNum > 0 ? Math.min(100, Math.max(0, (paidNum / totalNum) * 100)) : 0;
          const dueLabel = unpaidDueLabel(row.due_date, Number(row.outstanding), page.as_of);
          const orbTone = dueLabel ? "is-overdue" : row.status === "paid" ? "is-paid" : "is-open";
          const badge = <span className={"invoice-status " + (dueLabel ? "is-unpaid-due" : row.status === "paid" ? "done" : "queued")}>
            {dueLabel ?? row.status.replaceAll("_", " ")}
          </span>;
          const activeDetail = detailsById[row.id];

          return <article key={row.id} id={"inv-row-" + row.id} className={"inv-row" + (isSelected ? " is-selected" : "")}
            data-unpaid-due={dueLabel ? "true" : undefined}>
            <div className="inv-row-main" onClick={() => toggleInvoice(row.id)}>
              <div className="invoice-record-heading" style={{alignItems: "center"}}>
                <span className={"inv-row-orb " + orbTone} aria-hidden="true"><FileText size={18}/></span>
                <div style={{minWidth: 0}}>
                  <button type="button" className="wb-buyer-name-btn" aria-expanded={isSelected}
                    onClick={event => {event.stopPropagation(); toggleInvoice(row.id);}}>
                    Invoice {row.number}
                  </button>
                  <p>{buyerLabel}</p>
                  {badge}
                </div>
              </div>

              <div className="inv-facts-strip">
                <div className="inv-fact inv-fact-balance">
                  <span>Outstanding</span>
                  <strong>{invoiceMoney(row.outstanding, row.currency)}</strong>
                  {row.currency !== "INR" && <small>≈ {invoiceMoney(row.outstanding_inr, "INR")}</small>}
                </div>
                <div className="inv-fact">
                  <span>Paid</span>
                  <strong style={{color: paidNum > 0 ? "#563aa4" : undefined}}>{invoiceMoney(row.paid, row.currency)}</strong>
                </div>
                <div className="inv-fact">
                  <span>Invoice total</span>
                  <strong>{invoiceMoney(row.total, row.currency)}</strong>
                </div>
                <div className="inv-fact">
                  <span>Due date</span>
                  <strong>{row.due_date ?? "Unknown"}</strong>
                </div>
                <div className="inv-fact">
                  <span>Issued</span>
                  <strong>{row.issue_date}</strong>
                </div>
                <div className="inv-progress-line">
                  <div className="wb-bar" role="meter" aria-label={`Invoice ${row.number} paid`} aria-valuenow={paidPct} aria-valuemin={0} aria-valuemax={100}>
                    <i style={{width: `${paidPct}%`}}/>
                  </div>
                  <small>{paidPct.toFixed(0)}% paid</small>
                </div>
              </div>

              <div className="inv-row-actions" onClick={event => event.stopPropagation()}>
                <div className="inv-wf-cluster" aria-live="polite">{workflowAction(row, true)}</div>
                <button type="button" className="secondary wb-toggle-btn" aria-expanded={isSelected}
                  onClick={() => toggleInvoice(row.id)}>
                  {isSelected ? "Hide" : "Details"} <ChevronDown size={14} className="wb-chevron"/>
                </button>
              </div>
            </div>

            {isSelected && <div className="inv-drawer">
              <section className="wb-ledger-card" aria-label={`Invoice ${row.number} details`}>
                <div className="wb-ledger-head">
                  <div className="wb-ledger-title-group">
                    <h3>Invoice {row.number} · {buyerLabel}</h3>
                    {badge}
                  </div>
                  <div className="actions">
                    {admin && row.status === "overdue" && <button type="button" className="secondary wb-btn-sm"
                      aria-label={"Call buyer for invoice " + row.number}
                      onClick={() => setCallInvoice(row)}>Call buyer</button>}
                    <button type="button" className="secondary wb-btn-sm"
                      onClick={() => setOpenIds(prev => prev.filter(id => id !== row.id))}>
                      <X size={14}/> Close
                    </button>
                  </div>
                </div>

                <div className="inv-summary-ribbon">
                  <div className="inv-ribbon-cell">
                    <span>Issued</span>
                    <strong>{activeDetail?.issue_date ?? row.issue_date}</strong>
                  </div>
                  <div className="inv-ribbon-cell">
                    <span>Due date</span>
                    <strong style={{color: dueLabel ? "#8f2534" : undefined}}>{(activeDetail?.due_date ?? row.due_date) ?? "Unknown"}</strong>
                  </div>
                  <div className="inv-ribbon-cell">
                    <span>Invoice total</span>
                    <strong>{invoiceMoney(activeDetail?.total ?? row.total, activeDetail?.currency ?? row.currency)}</strong>
                  </div>
                  <div className="inv-ribbon-cell">
                    <span>Already paid</span>
                    <strong style={{color: "#17634c"}}>{invoiceMoney(activeDetail?.paid ?? row.paid, activeDetail?.currency ?? row.currency)}</strong>
                  </div>
                  <div className="inv-ribbon-cell">
                    <span>Outstanding</span>
                    <strong style={{color: dueLabel ? "#8f2534" : Number(activeDetail?.outstanding ?? row.outstanding) > 0 ? "#8a4f0f" : "#17634c"}}>
                      {invoiceMoney(activeDetail?.outstanding ?? row.outstanding, activeDetail?.currency ?? row.currency)}
                    </strong>
                  </div>
                  <div className="inv-ribbon-progress">
                    <div className="wb-bar" aria-hidden="true"><i style={{width: `${paidPct}%`}}/></div>
                    <small>{paidPct.toFixed(0)}% collected</small>
                  </div>
                </div>

                <div className="inv-sheet-grid">
                  <div className="inv-sheet-col">
                    {((activeDetail?.ap_workflow ?? row.ap_workflow) || startedWorkflows[row.id] || (editor && row.status !== "paid")) && (
                      <section className="inv-sheet-card" aria-label="Buyer Portal submission">
                        <div className="inv-sheet-head">
                          <div style={{display: "flex", alignItems: "center", gap: ".6rem"}}>
                            <span className="record-icon" style={{width: "2.1rem", height: "2.1rem"}}><FileCheck2 size={16}/></span>
                            <div>
                              <strong>Buyer Portal submission</strong>
                              <small style={{display: "block"}}>Approve in Agent Centre before buyer delivery</small>
                            </div>
                          </div>
                          <div className="inv-wf-cluster" aria-live="polite">{workflowAction(activeDetail ?? row, true)}</div>
                        </div>
                        {editor && !(activeDetail?.ap_workflow ?? row.ap_workflow) && !startedWorkflows[row.id] && activeDetail && !activeDetail.documents.length && (
                          <p style={{margin: 0, fontSize: ".8rem", color: "#546f63"}}>PayRecover will generate a PDF from this saved invoice.</p>
                        )}
                      </section>
                    )}

                    {((activeDetail?.po_reference ?? row.po_reference) || (activeDetail?.inr_rate ?? row.inr_rate)) && (
                      <section className="inv-sheet-card" aria-label="PO and currency verification">
                        <div className="inv-sheet-head">
                          <strong>Verification</strong>
                          {(activeDetail?.po_total ?? row.po_total) && (
                            <StatusBadge tone={(activeDetail?.po_total_matches ?? row.po_total_matches) ? "success" : "warning"}>
                              {(activeDetail?.po_total_matches ?? row.po_total_matches) ? "PO matches" : "PO differs"}
                            </StatusBadge>
                          )}
                        </div>
                        {(activeDetail?.po_reference ?? row.po_reference) && (
                          <div className="inv-sheet-row">
                            <span>Purchase order</span>
                            <strong>
                              {activeDetail?.po_reference ?? row.po_reference}
                              {(activeDetail?.po_total ?? row.po_total) ? ` · ${activeDetail?.currency ?? row.currency} ${activeDetail?.po_total ?? row.po_total}` : ""}
                            </strong>
                          </div>
                        )}
                        {(activeDetail?.inr_rate ?? row.inr_rate) && (
                          <div className="inv-sheet-row">
                            <span>FX rate ({activeDetail?.rate_date ?? row.rate_date})</span>
                            <strong>₹{activeDetail?.inr_rate ?? row.inr_rate}/{activeDetail?.currency ?? row.currency} · ₹{activeDetail?.outstanding_inr ?? row.outstanding_inr} due</strong>
                          </div>
                        )}
                      </section>
                    )}

                    {activeDetail && activeDetail.items.length > 0 && (
                      <section className="inv-sheet-card" aria-label="Invoice line items">
                        <div className="inv-sheet-head">
                          <strong>Line items</strong>
                          <span className="count-pill">{activeDetail.items.length}</span>
                        </div>
                        {activeDetail.items.map((item, index) => (
                          <div className="inv-sheet-row" key={index}>
                            <span>{item.description}</span>
                            <strong>{invoiceMoney(item.amount, activeDetail.currency)}</strong>
                          </div>
                        ))}
                      </section>
                    )}
                  </div>

                  <div className="inv-sheet-col">
                    <section className="inv-sheet-card" aria-label="Payment allocations">
                      <div className="inv-sheet-head">
                        <strong>Payment allocations</strong>
                        <span className="count-pill">{activeDetail ? activeDetail.allocations.length : "…"}</span>
                      </div>
                      {!activeDetail ? (
                        <p style={{margin: 0, fontSize: ".82rem", color: "#546f63"}} role="status">Loading allocations…</p>
                      ) : activeDetail.allocations.length === 0 ? (
                        <p style={{margin: 0, fontSize: ".82rem", color: "#546f63"}}>No payments have been allocated to this invoice yet.</p>
                      ) : activeDetail.allocations.map((item, index) => (
                        <div className="inv-sheet-row" key={index}>
                          <span><CreditCard size={13} style={{verticalAlign: "middle", marginRight: ".35rem", color: "#17634c"}}/>Payment {item.payment_id.slice(0, 8)}</span>
                          <strong style={{color: "#17634c"}}>{invoiceMoney(item.amount, activeDetail.currency)}</strong>
                        </div>
                      ))}
                    </section>

                    {activeDetail && activeDetail.documents.length > 0 && (
                      <section className="inv-sheet-card" aria-label="Linked documents">
                        <div className="inv-sheet-head">
                          <strong>Linked documents</strong>
                          <span className="count-pill">{activeDetail.documents.length}</span>
                        </div>
                        {activeDetail.documents.map((id, idx) => (
                          <div className="inv-doc-row" key={id}>
                            <span style={{display: "flex", alignItems: "center", gap: ".45rem", fontSize: ".84rem", fontWeight: 600, color: "#14382b"}}>
                              <FileText size={15} style={{color: "#17634c"}}/>
                              Invoice document {activeDetail.documents.length > 1 ? idx + 1 : ""}
                            </span>
                            <button className="secondary wb-btn-sm"
                              onClick={() => download("/invoice-documents/" + id + "/download").catch(fail)}>
                              <ArrowDownToLine size={14}/> Download
                            </button>
                          </div>
                        ))}
                      </section>
                    )}
                  </div>
                </div>
              </section>
            </div>}
          </article>;
        })}
      </div>
        : <div className="wb-empty">
          <FileCheck2 size={24} aria-hidden="true"/>
          <strong>{page ? "No matching invoices" : "Loading invoices…"}</strong>
          <p>{page ? "Try adjusting your buyer or status filter." : "Fetching saved invoice records."}</p>
        </div>}

      {(offset > 0 || !!page?.has_more) && <div className="wb-panel-footer">
        <span>Page {offset / 50 + 1}</span>
        <Pager offset={offset} more={!!page?.has_more} setOffset={setOffset}/>
      </div>}
    </section>

    {admin && callInvoice && <CallBuyerPanel key={callInvoice.id} invoice={callInvoice}
      onClose={() => setCallInvoice(undefined)} onHistory={openCalls}/>}
    </div>
  </div>;
}

export function BuyerLedger({buyer, totals, onClose, paymentVersion, portalAccess, onOpenInvoice, inline = false}: {
  buyer: Buyer; totals?: BuyerFinancials; onClose: () => void; paymentVersion: string;
  portalAccess?: ReactNode; onOpenInvoice?: (invoiceId: string, buyerId: string) => void; inline?: boolean;
}) {
  const [ledgerTab, setLedgerTab] = useState<"bills" | "payments" | "access">("bills");
  const [invoiceOffset, setInvoiceOffset] = useState(0);
  const [receiptOffset, setReceiptOffset] = useState(0);
  const [invoices, setInvoices] = useState<Page<Invoice> & {as_of?: string}>();
  const [receipts, setReceipts] = useState<BuyerReceipts>();
  const [error, setError] = useState("");
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!inline) section.current?.scrollIntoView({block: "start"});
  }, [inline]);
  useEffect(() => {
    let active = true;
    Promise.all([
      api<Page<Invoice> & {as_of?: string}>("/invoices?buyer_id=" + buyer.id + "&offset=" + invoiceOffset),
      api<BuyerReceipts>("/buyers/" + buyer.id + "/receipts?offset=" + receiptOffset),
    ]).then(([bills, payments]) => {
      if (active) {setInvoices(bills); setReceipts(payments); setError("");}
    }).catch(failure => {if (active) setError(errorMessage(failure));});
    return () => {active = false;};
  }, [buyer.id, invoiceOffset, receiptOffset, paymentVersion]);

  const billedNum = Number(totals?.billed_inr ?? 0);
  const receivedNum = Number(totals?.received_inr ?? 0);
  const outstandingNum = Number(totals?.outstanding_inr ?? 0);
  const collectedPct = billedNum > 0 ? Math.min(100, Math.round((receivedNum / billedNum) * 100)) : 0;
  const formatStatus = (status: string) =>
    status.replaceAll("_", " ").replace(/^./, ch => ch.toUpperCase());

  return <section className={inline ? "wb-ledger-card" : "wb-panel buyer-ledger"} ref={section} aria-label={`${buyer.name} account details`}>
    <div className="wb-ledger-head">
      <div className="wb-ledger-title-group">
        <div className="ws-mode-switch" role="group" aria-label="Buyer detail sections">
          <button type="button" aria-pressed={ledgerTab === "bills"} onClick={() => setLedgerTab("bills")}>
            <FileText size={14} aria-hidden="true"/>
            <span>Bills</span>
            <span className="ws-mode-count">{totals?.bill_count ?? invoices?.items.length ?? "—"}</span>
          </button>
          <button type="button" aria-pressed={ledgerTab === "payments"} onClick={() => setLedgerTab("payments")}>
            <CreditCard size={14} aria-hidden="true"/>
            <span>Payment history</span>
            {receipts && <span className="ws-mode-count">{receipts.items.length}</span>}
          </button>
          {portalAccess && <button type="button" aria-pressed={ledgerTab === "access"} onClick={() => setLedgerTab("access")}>
            <ShieldCheck size={14} aria-hidden="true"/>
            <span>Portal access</span>
          </button>}
        </div>
      </div>
      <button type="button" className="secondary wb-btn-sm" onClick={onClose}><X size={14}/> Close</button>
    </div>

    {totals && <div className="wb-kpis wb-ledger-kpis" aria-label={`${buyer.name} balance summary`}>
      <div className="wb-kpi is-highlight">
        <div className="wb-kpi-top">
          <span>Saved bills</span>
          <span className="wb-kpi-icon" aria-hidden="true"><FileText size={15}/></span>
        </div>
        <div className="wb-kpi-value">{totals.bill_count}</div>
        <div className="wb-kpi-sub"><span>In this account</span></div>
      </div>
      <div className="wb-kpi is-info">
        <div className="wb-kpi-top">
          <span>Total billed</span>
          <span className="wb-kpi-icon" aria-hidden="true"><Wallet size={15}/></span>
        </div>
        <div className="wb-kpi-value">{invoiceMoney(totals.billed_inr, "INR")}</div>
        <div className="wb-kpi-sub"><span>Gross invoiced</span></div>
      </div>
      <div className="wb-kpi is-violet">
        <div className="wb-kpi-top">
          <span>Received on bills</span>
          <span className="wb-kpi-icon" aria-hidden="true"><TrendingUp size={15}/></span>
        </div>
        <div className="wb-kpi-value">{invoiceMoney(totals.received_inr, "INR")}</div>
        <div className="wb-kpi-sub"><span>{collectedPct}% collected</span></div>
      </div>
      <div className="wb-kpi is-warn">
        <div className="wb-kpi-top">
          <span>Outstanding</span>
          <span className="wb-kpi-icon" aria-hidden="true"><AlertTriangle size={15}/></span>
        </div>
        <div className="wb-kpi-value">{invoiceMoney(totals.outstanding_inr, "INR")}</div>
        <div className="wb-kpi-sub"><span>{outstandingNum > 0 ? "Remaining balance" : "All settled"}</span></div>
      </div>
    </div>}

    <div className="wb-panel-body">
      {error && <p role="alert" className="error" style={{margin: 0}}>Buyer activity unavailable. {error}</p>}

      {ledgerTab === "bills" && <div>
        {invoices?.items.length ? <div className="wb-ledger-list" role="list" aria-label={`${buyer.name} bills`}>
          {invoices.items.map(bill => {
            const totalNum = Number(bill.total);
            const paidNum = Number(bill.paid);
            const paidPct = totalNum > 0 ? Math.min(100, Math.round((paidNum / totalNum) * 100)) : 0;
            const dueLabel = unpaidDueLabel(bill.due_date, Number(bill.outstanding), invoices.as_of);
            const orbTone = dueLabel ? "is-overdue" : bill.status === "paid" ? "is-paid" : "is-open";
            return <article key={bill.id} role="listitem"
              className={"wb-ledger-row" + (dueLabel ? " is-due-alert" : "") + (onOpenInvoice ? " is-clickable" : "")}
              onClick={onOpenInvoice ? () => onOpenInvoice(bill.id, buyer.id) : undefined}>
              <span className={"inv-row-orb " + orbTone} aria-hidden="true"><FileText size={16}/></span>
              <div className="wb-ledger-row-main">
                <div className="wb-ledger-row-title">
                  <strong>Invoice {bill.number}</strong>
                  {dueLabel && <span className="invoice-status is-unpaid-due">{dueLabel}</span>}
                </div>
                <small>Issued {bill.issue_date} · {bill.due_date ? `Due ${bill.due_date}` : "No due date"}</small>
              </div>
              <div className="wb-ledger-progress">
                <div>
                  <span>{paidPct}% paid</span>
                  <span>{invoiceMoney(bill.paid, bill.currency)} / {invoiceMoney(bill.total, bill.currency)}</span>
                </div>
                <div className="wb-bar" aria-hidden="true"><i style={{width: `${paidPct}%`}}/></div>
              </div>
              <div className="wb-ledger-row-amount">
                <small>{Number(bill.outstanding) > 0 ? "Outstanding" : "Settled"}</small>
                <strong className={dueLabel ? "is-due-text" : Number(bill.outstanding) === 0 ? "is-paid-text" : undefined}>
                  {invoiceMoney(bill.outstanding, bill.currency)}
                </strong>
                {bill.currency !== "INR" && <small>≈ {invoiceMoney(bill.total_inr, "INR")}</small>}
              </div>
              <span className={"invoice-status " + (dueLabel ? "is-unpaid-due" : bill.status === "paid" ? "done" : "queued")}>
                {dueLabel ? "Unpaid" : formatStatus(bill.status)}
              </span>
              {onOpenInvoice && <button type="button" className="secondary wb-btn-sm"
                aria-label={`View details for invoice ${bill.number}`}
                onClick={event => {event.stopPropagation(); onOpenInvoice(bill.id, buyer.id);}}>
                Details <ArrowRight size={13} aria-hidden="true"/>
              </button>}
            </article>;
          })}
        </div> : <p style={{margin: 0}}>{invoices ? "No saved bills for this buyer." : error ? "Bills unavailable." : "Loading bills…"}</p>}
        {(invoiceOffset > 0 || !!invoices?.has_more) && <div style={{marginTop: ".75rem"}}>
          <Pager offset={invoiceOffset} more={!!invoices?.has_more} setOffset={setInvoiceOffset}/>
        </div>}
      </div>}

      {ledgerTab === "payments" && <div>
        {!!receipts?.items.length && <div className="wb-ledger-totals-bar">
          <span>Total received by currency</span>
          <div className="actions" style={{gap: ".4rem"}}>
            {Object.entries(receipts.totals).map(([currency, amount]) =>
              <span key={currency} className="wb-applied-chip">{currency} · {invoiceMoney(amount, currency)}</span>)}
          </div>
        </div>}
        {receipts?.items.length ? <div className="wb-ledger-list" role="list" aria-label={`${buyer.name} payments`}>
          {receipts.items.map(receipt => {
            const matched = Number(receipt.unallocated) === 0;
            return <article key={receipt.id} role="listitem" className="wb-ledger-row is-receipt">
              <span className="inv-row-orb is-paid" aria-hidden="true"><CreditCard size={16}/></span>
              <div className="wb-ledger-row-main">
                <div className="wb-ledger-row-title"><strong>{receipt.reference}</strong></div>
                <small>Received {receipt.received_date}</small>
              </div>
              <div className="wb-ledger-chips">
                {receipt.allocations.length
                  ? receipt.allocations.map(item => <span className="wb-applied-chip" key={item.number}>Inv {item.number} · {invoiceMoney(item.amount, receipt.currency)}</span>)
                  : receipt.invoice_number ? <span className="wb-applied-chip">Ref {receipt.invoice_number}</span> : <small style={{color: "#5f786c"}}>Unassigned</small>}
              </div>
              <div className="wb-ledger-row-amount">
                <small>Amount received</small>
                <strong>{invoiceMoney(receipt.amount, receipt.currency)}</strong>
              </div>
              <span className={"invoice-status " + (matched ? "done" : "queued")}>
                {matched ? "Matched" : `${invoiceMoney(receipt.unallocated, receipt.currency)} open`}
              </span>
            </article>;
          })}
        </div> : <p style={{margin: 0}}>{receipts ? "No payments recorded for this buyer." : error ? "Payments unavailable." : "Loading payments…"}</p>}
        {(receiptOffset > 0 || !!receipts?.has_more) && <div style={{marginTop: ".75rem"}}>
          <Pager offset={receiptOffset} more={!!receipts?.has_more} setOffset={setReceiptOffset}/>
        </div>}
      </div>}

      {ledgerTab === "access" && <div className="wb-access-card">{portalAccess}</div>}
    </div>
  </section>;
}

export { Payments } from "./PaymentsPage";

export function AgeingSummary({paymentVersion, buyerCount, onOpenBuyers, onOpenCollections}: {
  paymentVersion: string; buyerCount?: number; onOpenBuyers?: () => void; onOpenCollections?: () => void;
}) {
  const [data, setData] = useState<Ageing>();
  const [error, setError] = useState("");
  const {buyers, error: buyerError} = useBuyers();
  useEffect(() => {
    let current = true;
    api<Ageing>("/dashboard/ageing").then(result => {if (current) setData(result);})
      .catch(error => {if (current) setError(errorMessage(error));});
    return () => {current = false;};
  }, [paymentVersion]);
  const total = Number(data?.outstanding ?? 0);
  const overdue = Number(data?.overdue ?? 0);
  const unknown = Number(data?.buckets.unknown ?? data?.buckets.unknown_due_date ?? 0);
  const overdueShare = total ? (overdue / total * 100) : 0;
  const currentShare = total ? Math.max(0, 100 - overdueShare) : 100;
  const rankedBuyers = data ? Object.entries(data.buyers).sort((a, b) => Number(b[1]) - Number(a[1])).slice(0, 5) : [];

  return <div className="wb-stack">
    {(error || buyerError) && <p role="alert" className="error" style={{margin: 0}}>{error || buyerError}</p>}

    <div className="wb-kpis" aria-label="Workspace balances overview">
      <div className="wb-kpi is-highlight">
        <div className="wb-kpi-top">
          <span>Total outstanding</span>
          <span className="wb-kpi-icon" aria-hidden="true"><Wallet size={16}/></span>
        </div>
        <div className="wb-kpi-value">{data ? invoiceMoney(data.outstanding, "INR") : "—"}</div>
        <div className="wb-kpi-sub"><span>{data ? `As of ${data.as_of} · INR` : "Loading balances"}</span></div>
      </div>

      <div className={"wb-kpi" + (overdue > 0 ? " is-warn" : "")}>
        <div className="wb-kpi-top">
          <span>Overdue balance</span>
          <span className="wb-kpi-icon" aria-hidden="true"><AlertTriangle size={16}/></span>
        </div>
        <div className="wb-kpi-value">{data ? invoiceMoney(data.overdue, "INR") : "—"}</div>
        <div className="wb-kpi-sub"><span>Invoices past due date</span></div>
      </div>

      <div className="wb-kpi is-info">
        <div className="wb-kpi-top">
          <span>Overdue share</span>
          <span className="wb-kpi-icon" aria-hidden="true"><TrendingUp size={16}/></span>
        </div>
        <div className="wb-kpi-value">{data ? `${overdueShare.toFixed(1)}%` : "—"}</div>
        <div className="wb-bar" aria-hidden="true"><i style={{width: `${currentShare}%`}}/></div>
        <div className="wb-kpi-sub"><span>{data ? `${currentShare.toFixed(1)}% within terms` : "Of outstanding balance"}</span></div>
      </div>

      {onOpenBuyers ? <button type="button" className="wb-kpi" onClick={onOpenBuyers}>
        <div className="wb-kpi-top">
          <span>Active buyers</span>
          <span className="wb-kpi-icon" aria-hidden="true"><Users size={16}/></span>
        </div>
        <div className="wb-kpi-value">{buyerCount ?? "—"}</div>
        <div className="wb-kpi-sub"><span>View buyer accounts</span><ArrowRight size={14}/></div>
      </button> : <div className="wb-kpi">
        <div className="wb-kpi-top">
          <span>Active buyers</span>
          <span className="wb-kpi-icon" aria-hidden="true"><Users size={16}/></span>
        </div>
        <div className="wb-kpi-value">{buyerCount ?? "—"}</div>
        <div className="wb-kpi-sub"><span>Tracked in workspace</span></div>
      </div>}
    </div>

    <div className="wb-overview-grid">
      <section className="wb-panel">
        <div className="wb-panel-head">
          <div>
            <span className="eyebrow">BALANCE BREAKDOWN</span>
            <h2>Receivables ageing</h2>
            <p>Distribution of open receivable balances by due-date window.</p>
          </div>
          <span className="count-pill">INR</span>
        </div>

        {!data && !error && <div className="wb-empty" role="status">Loading receivables ageing…</div>}
        {data && <div className="wb-ageing-list">
          {Object.entries(data.buckets).map(([key, value]) => {
            const num = Number(value);
            const pct = total > 0 ? Math.min(100, Math.max(0, (num / total) * 100)) : 0;
            const toneClass = key === "not_due"
              ? "is-current"
              : (key === "due_today" || key === "1_30" || key === "31_60")
                ? "is-early"
                : (key === "61_90" || key === "90_plus")
                  ? "is-late"
                  : "";
            return <div className="wb-ageing-row" key={key}>
              <div className="wb-ageing-meta">
                <span className="wb-ageing-label">
                  <span>{labels[key] ?? key}</span>
                  <span className="wb-ageing-share">{pct.toFixed(0)}%</span>
                </span>
                <span className="wb-ageing-amount">{invoiceMoney(value, "INR")}</span>
              </div>
              <div className={"wb-ageing-track " + toneClass} role="meter" aria-label={labels[key] ?? key}
                aria-valuemin={0} aria-valuemax={Math.max(1, total)} aria-valuenow={num}>
                <i style={{width: `${pct}%`}}/>
              </div>
            </div>;
          })}
        </div>}

        <div className="wb-panel-footer">
          <span>Tracked across standard ageing periods · INR</span>
          {unknown > 0 && <strong style={{color: "#8b5416"}}>{invoiceMoney(String(unknown), "INR")} missing due date</strong>}
        </div>
      </section>

      <section className="wb-panel">
        <div className="wb-panel-head">
          <div>
            <span className="eyebrow">FOLLOW-UP FOCUS</span>
            <h2>Outstanding by buyer</h2>
            <p>Accounts ranked by open receivable balance.</p>
          </div>
          {data && <span className="count-pill">{rankedBuyers.length} {rankedBuyers.length === 1 ? "account" : "accounts"}</span>}
        </div>

        {data && !rankedBuyers.length && <div className="wb-empty">
          <Users size={22} aria-hidden="true"/>
          <strong>No open buyer balances</strong>
          <p>All saved bills are settled or none have been issued yet.</p>
        </div>}

        {data && !!rankedBuyers.length && <ol className="wb-rank-list">
          {rankedBuyers.map(([id, value], index) => {
            const name = buyers.find(buyer => buyer.id === id)?.name ?? "Buyer record unavailable";
            const initials = name.split(/\s+/).slice(0, 2).map(word => word[0]).join("");
            const sharePct = total > 0 ? Math.min(100, Math.max(0, (Number(value) / total) * 100)) : 0;
            return <li key={id}>
              <button type="button" className="wb-rank-row" onClick={() => onOpenBuyers?.()}>
                <span className="wb-rank-num">{index + 1}</span>
                <span className="wb-avatar" aria-hidden="true">{initials}</span>
                <span className="wb-rank-main">
                  <strong>{name}</strong>
                  <div className="wb-bar" aria-hidden="true"><i style={{width: `${sharePct}%`}}/></div>
                </span>
                <span className="wb-rank-val">
                  <span>{invoiceMoney(value, "INR")}</span>
                  <ArrowRight size={14}/>
                </span>
              </button>
            </li>;
          })}
        </ol>}

        <div className="wb-panel-footer">
          <span>Sorted by highest due</span>
          {onOpenCollections && <button type="button" className="text-button" onClick={onOpenCollections}>
            Manage collections <ArrowRight size={14}/>
          </button>}
        </div>
      </section>
    </div>
  </div>;
}
