import { useLayoutEffect, useRef, type MouseEvent } from "react";
import {
  CalendarCheck2, CheckCircle2, Clock, FileText, FolderKanban, GitBranch,
  Scale, ScanSearch, Send, ShieldCheck, SlidersHorizontal, Wallet,
} from "lucide-react";
import { UnreadDot } from "./PortalNotifications";
import "./workspace-navigation.css";

const pages = {
  Overview: "overview", Buyers: "buyers", Invoices: "invoices", Payments: "payments",
  Messages: "messages", "Agent Centre": "agents", Collections: "collections",
  "Voice Centre": "voice", "Company settings": "settings",
  "Dispute Centre": "disputes",
} as const;

export type Page = keyof typeof pages;
export const collectionSections = {
  requests: "Payment requests", queue: "Drafts & reminders", promises: "Promises to pay",
  cases: "Cases", incoming: "Message analysis", sandbox: "Delivery history", policy: "Reminder policy",
} as const;
export const agentSections = {
  workflows: "AP workflows", submissions: "Submissions",
} as const;
export const messageSections = {
  inbox: "Inbox", compose: "Send message", companies: "Companies",
} as const;
export const recoverySections = {
  disputes: "Disputes", compliance: "Compliance Centre", approvals: "Approvals", reports: "Reports",
} as const;
export type RecoverySection = keyof typeof recoverySections;
export type CollectionSection = keyof typeof collectionSections;
export type AgentSection = keyof typeof agentSections;
export type MessageSection = keyof typeof messageSections;
export type WorkspaceRoute = {page: Page; section?: string; workflowId?: string};

export function workspaceRoute(): WorkspaceRoute {
  const params = new URLSearchParams(window.location.search);
  if (params.get("page") === "ap-portal") return {page: "Agent Centre", section: "submissions"};
  const page = (Object.keys(pages) as Page[]).find(item => pages[item] === params.get("page")) ?? "Overview";
  const section = params.get("section") ?? "";
  if (page === "Invoices" && (section === "due" || section === "overdue")) return {page, section};
  if (page === "Collections") return {page, section: Object.hasOwn(collectionSections, section) ? section : "requests"};
  if (page === "Messages") return {page, section: Object.hasOwn(messageSections, section) ? section : "inbox"};
  if (page === "Agent Centre") {
    if (Object.hasOwn(messageSections, section) || section === "sent") {
      return {page: "Messages", section: section === "sent" ? "inbox" : section};
    }
    const selected = Object.hasOwn(agentSections, section) ? section : "workflows";
    return {page, section: selected, workflowId: selected === "workflows" ? params.get("workflow") ?? undefined : undefined};
  }
  if (page === "Dispute Centre") return {page, section: Object.hasOwn(recoverySections, section) ? section : "disputes"};
  return {page};
}

export function workspaceHref(page: Page, section?: string, workflowId?: string) {
  const url = new URL(window.location.href);
  if (page === "Overview") url.searchParams.delete("page");
  else url.searchParams.set("page", pages[page]);
  if (section) url.searchParams.set("section", section);
  else url.searchParams.delete("section");
  if (workflowId) url.searchParams.set("workflow", workflowId);
  else url.searchParams.delete("workflow");
  return url.pathname + url.search;
}

const sectionIcons: Record<string, typeof Wallet> = {
  requests: Wallet,
  queue: Clock,
  promises: CalendarCheck2,
  cases: FolderKanban,
  incoming: ScanSearch,
  sandbox: Send,
  policy: SlidersHorizontal,
  disputes: Scale,
  compliance: ShieldCheck,
  approvals: CheckCircle2,
  reports: FileText,
  workflows: GitBranch,
  submissions: Send,
};

export function SectionNav<Section extends string>({page, label, sections, active, unread, onNavigate, hidden = []}: {
  page: Page; label: string; sections: Record<Section, string>; active: Section;
  unread?: Set<string>; onNavigate: (section: Section) => void; hidden?: Section[];
}) {
  const nav = useRef<HTMLDivElement>(null);
  const current = useRef<HTMLAnchorElement>(null);
  useLayoutEffect(() => {
    if (!nav.current || !current.current) return;
    const viewport = nav.current.getBoundingClientRect();
    const link = current.current.getBoundingClientRect();
    if (link.left < viewport.left) nav.current.scrollLeft += link.left - viewport.left - 5;
    else if (link.right > viewport.right) nav.current.scrollLeft += link.right - viewport.right + 5;
  }, [active]);
  function navigate(event: MouseEvent<HTMLAnchorElement>, section: Section) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    onNavigate(section);
  }
  return <nav className="workspace-sections" aria-label={label}>
    <div ref={nav} className="ws-mode-switch">
      {(Object.keys(sections) as Section[]).filter(section => !hidden.includes(section)).map(section => {
        const Icon = sectionIcons[section];
        return <a key={section} href={workspaceHref(page, section)} ref={active === section ? current : undefined}
          aria-current={active === section ? "page" : undefined} onClick={event => navigate(event, section)}>
          {Icon && <Icon size={15} aria-hidden="true"/>}
          <span>{sections[section]}</span>
          <UnreadDot show={!!unread?.has(section)}/>
        </a>;
      })}
    </div>
  </nav>;
}
