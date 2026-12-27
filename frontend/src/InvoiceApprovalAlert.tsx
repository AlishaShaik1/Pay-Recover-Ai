import { useEffect, useState } from "react";
import { ArrowRight, FileCheck2 } from "lucide-react";
import type { InvoiceApprovalNotice } from "./PortalNotifications";
import { WorkbenchAlertDialog } from "./WorkbenchAlertDialog";

const noticeKey = (notice: InvoiceApprovalNotice) => `${notice.workflow_id}:${notice.version}`;

function seenNotices(key: string): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(saved) ? saved.filter(value => typeof value === "string") : [];
  } catch {
    return [];
  }
}

export function useInvoiceApprovalNotices(scope: string, notices: InvoiceApprovalNotice[], focusedWorkflow?: string) {
  const key = scope + ":seen-invoice-approvals";
  const [seen, setSeen] = useState(() => new Set(seenNotices(key)));
  useEffect(() => {setSeen(new Set(seenNotices(key)));}, [key]);
  const focused = notices.find(notice => notice.workflow_id === focusedWorkflow);
  const unread = notices.filter(notice => !seen.has(noticeKey(notice)));

  function acknowledge(reviewed: InvoiceApprovalNotice[]) {
    const next = new Set([...seen, ...seenNotices(key), ...reviewed.map(noticeKey)]);
    setSeen(next);
    try {localStorage.setItem(key, JSON.stringify([...next]));} catch { /* Storage may be unavailable. */ }
  }

  return {focused, unread, acknowledge};
}

export function InvoiceApprovalAlert({notices, onDismiss, onOpen}: {
  notices: InvoiceApprovalNotice[]; onDismiss: () => void; onOpen: (notice: InvoiceApprovalNotice) => void;
}) {
  const first = notices.length === 1 ? notices[0] : undefined;
  const reviewButton = (notice: InvoiceApprovalNotice) => <button type="button"
    aria-label={first ? undefined : `Review invoice ${notice.number} in Agent Centre`}
    className={first ? undefined : "secondary"} onClick={() => onOpen(notice)}>
    Review in Agent Centre <ArrowRight size={16} aria-hidden="true"/>
  </button>;

  return <WorkbenchAlertDialog title={first ? "Invoice ready for approval" : "Invoices ready for approval"}
    description="The invoice checks are complete. Open Agent Centre to review the details."
    icon={<FileCheck2 size={23} aria-hidden="true"/>} tone="approval" dismissLabel="Review later"
    onDismiss={onDismiss} action={first && reviewButton(first)}>
    <ul aria-label="Invoices awaiting approval">
      {notices.map(notice => <li key={noticeKey(notice)}>
        <div><strong>Invoice {notice.number}</strong><span>{notice.buyer_name}</span></div>
        {!first && reviewButton(notice)}
      </li>)}
    </ul>
  </WorkbenchAlertDialog>;
}
