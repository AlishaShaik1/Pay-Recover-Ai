import { useEffect, useState } from "react";
import { CheckCircle2, Clock, FileText, RefreshCw, Upload } from "lucide-react";
import { api } from "./api/client";
import "./buyer-disputes.css";

type Item = {
  id: string; label: string; invoice_number: string; sent_at: number; fulfilled_at: number | null;
  case_status: string; uploads: {id: string; filename: string; status: string; created_at: number}[];
};

export function BuyerDocuments({buyerId}: {buyerId: string}) {
  const [rows, setRows] = useState<{items: Item[]; has_more: boolean}>();
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const path = `/recovery/buyer/${buyerId}/requests`;
  const load = () => api<{items: Item[]; has_more: boolean}>(path + "?offset=" + offset).then(setRows);

  useEffect(() => {
    void load().catch(err => setError(err instanceof Error ? err.message : String(err)));
  }, [path, offset]);

  const items = rows?.items ?? [];
  const pendingCount = items.filter(r => !r.fulfilled_at && r.case_status === "open" && !r.uploads.some(u => u.status === "pending")).length;
  const reviewCount = items.filter(r => !r.fulfilled_at && r.case_status === "open" && r.uploads.some(u => u.status === "pending")).length;
  const verifiedCount = items.filter(r => !!r.fulfilled_at).length;

  return <div className="bd-stack">
    <div className="bd-kpis" role="group" aria-label="Document request summary">
      <div className="bd-kpi is-mint">
        <div className="bd-kpi-top"><span>Requests on page</span><span className="bd-kpi-icon"><FileText size={15}/></span></div>
        <div className="bd-kpi-value">{rows ? items.length : "—"}</div>
        <div className="bd-kpi-sub">Linked to disputes</div>
      </div>
      <div className="bd-kpi is-amber">
        <div className="bd-kpi-top"><span>Action needed</span><span className="bd-kpi-icon"><Upload size={15}/></span></div>
        <div className="bd-kpi-value">{rows ? pendingCount : "—"}</div>
        <div className="bd-kpi-sub">Waiting for your upload</div>
      </div>
      <div className="bd-kpi is-violet">
        <div className="bd-kpi-top"><span>Under review</span><span className="bd-kpi-icon"><Clock size={15}/></span></div>
        <div className="bd-kpi-value">{rows ? reviewCount : "—"}</div>
        <div className="bd-kpi-sub">Uploaded · pending check</div>
      </div>
      <div className="bd-kpi is-rose">
        <div className="bd-kpi-top"><span>Verified</span><span className="bd-kpi-icon"><CheckCircle2 size={15}/></span></div>
        <div className="bd-kpi-value">{rows ? verifiedCount : "—"}</div>
        <div className="bd-kpi-sub">Accepted by supplier</div>
      </div>
    </div>

    <section className="bd-panel" aria-label="Documents requested by your supplier">
      <div className="bd-panel-head">
        <div>
          <h2>Documents requested by your supplier</h2>
          <p>Upload requested files here or directly from the Disputes section.</p>
        </div>
        <button type="button" className="secondary" disabled={busy}
          onClick={() => void load().catch(err => setError(err instanceof Error ? err.message : String(err)))}>
          <RefreshCw size={15}/> Refresh
        </button>
      </div>

      <div className="bd-panel-body">
        {error && <p role="alert" className="error" style={{margin: 0}}>{error}</p>}
        {notice && <p role="status" className="bd-notice">{notice}</p>}
        {!rows && !error && <div className="bd-empty" role="status">Loading document requests…</div>}
        {rows && items.length === 0 && <div className="bd-empty">
          <FileText size={26} aria-hidden="true"/>
          <strong>No documents requested</strong>
          <p>When your supplier requests proof for an invoice or dispute, upload controls will appear here.</p>
        </div>}

        {items.map(row => {
          const isDone = !!row.fulfilled_at;
          const underReview = !isDone && row.case_status === "open" && row.uploads.some(file => file.status === "pending");
          return <article className={"bd-doc-card" + (isDone ? " is-done" : "")} key={row.id}>
            <div style={{display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: ".5rem"}}>
              <div>
                <strong>{row.label} · Invoice {row.invoice_number}</strong>
                <small style={{display: "block"}}>Requested {new Date(row.sent_at * 1000).toLocaleDateString()}</small>
              </div>
              <span className={"bd-tag " + (isDone ? "is-mint" : row.case_status !== "open" ? "" : underReview ? "is-mint" : "is-amber")}>
                {isDone ? "Verified by supplier" : row.case_status !== "open" ? "Case closed" : underReview ? "Awaiting supplier review" : "Document needed"}
              </span>
            </div>

            {row.uploads.length > 0 && <div style={{display: "grid", gap: ".25rem"}}>
              {row.uploads.map(file => <small key={file.id}>
                {file.filename} · {file.status === "pending" ? "Awaiting review" : file.status} · {new Date(file.created_at * 1000).toLocaleDateString()}
              </small>)}
            </div>}

            {!isDone && row.case_status === "open" && <form className="bd-form" onSubmit={event => {
              event.preventDefault();
              const form = event.currentTarget;
              const file = new FormData(form).get("file");
              if (!(file instanceof File) || !file.size) return;
              setBusy(true); setError(""); setNotice("");
              void api(path + "/" + row.id + "/upload?filename=" + encodeURIComponent(file.name), "POST", file)
                .then(async () => {form.reset(); await load(); setNotice("File shared with your supplier for review.");})
                .catch(err => setError(err instanceof Error ? err.message : String(err)))
                .finally(() => setBusy(false));
            }}>
              <label>Share a PDF or image (up to 5 MB)
                <input type="file" name="file" required accept="application/pdf,image/png,image/jpeg,image/webp" style={{marginTop: ".35rem"}}/>
              </label>
              <div><button disabled={busy}><Upload size={14}/> Share document</button></div>
            </form>}
          </article>;
        })}

        {(offset > 0 || rows?.has_more) && <div className="actions">
          <button type="button" className="secondary" disabled={!offset || busy} onClick={() => setOffset(value => value - 25)}>Previous</button>
          <button type="button" className="secondary" disabled={!rows?.has_more || busy} onClick={() => setOffset(value => value + 25)}>Next</button>
        </div>}
      </div>
    </section>
  </div>;
}
