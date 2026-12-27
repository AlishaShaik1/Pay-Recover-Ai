export type InvoiceWorkflow = {id: string; status: string};

const labels: Record<string, string> = {
  queued: "Queued for review",
  awaiting_approval: "Awaiting your approval",
  approved: "Approved · sending",
  submitted: "Submitted to buyer",
  accepted: "Accepted by buyer",
  rejected: "Rejected by buyer",
  needs_correction: "Needs correction",
  approval_rejected: "Proposal rejected",
  approval_invalid: "Needs a fresh review",
  needs_verification: "Delivery needs verification",
  failed: "Submission failed",
};

export const workflowLabel = (status: string) => labels[status] ?? status.replaceAll("_", " ");
export const workflowPending = (status: string) => ["queued", "approved", "submitting"].includes(status);
