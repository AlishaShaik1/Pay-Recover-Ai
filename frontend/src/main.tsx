import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { ArrowRight, Building2, CheckCircle2, ChevronDown, LayoutDashboard, LogOut, Menu, MessageSquare, Pencil, Phone, Plus, Scale, Search, Trash2, Users, Wallet, X } from "lucide-react";
import { ApiError, api, authenticate, signOut } from "./api/client";
import type { Buyer, BuyerInput, BuyerPage, Company, Profile } from "./api/client";
import "./style.css";
import "./workbench-pages.css";
import { PageHero } from "./SupplierUI";
import { BuyerLedger, Invoices, Payments, invoiceMoney } from "./Receivables";
import type { BuyerFinancials } from "./Receivables";
import { OverviewPage } from "./OverviewPage";
import { FileText, CreditCard } from "lucide-react";
import { Bot } from "lucide-react";
import { NotificationSound, UnreadDot, usePortalNotifications, type PortalAlerts } from "./PortalNotifications";
import { CollectionsApprovalOverlay, CollectionsAutomation } from "./CollectionsAutomation";
import { DueInvoiceNotice, OverdueInvoiceAlert, useOverdueInvoices } from "./OverdueInvoiceAlert";
import { InvoiceApprovalAlert, useInvoiceApprovalNotices } from "./InvoiceApprovalAlert";
import { AgentCentre } from "./AgentCentre";
import { WorkbenchMessages } from "./WorkbenchMessages";
import { LivePaymentRequests, ReceivingPaymentSettings } from "./LivePaymentRequests";
import { usePaymentUpdates } from "./usePaymentUpdates";
import { Mail } from "lucide-react";
import { BuyerInvitation, BuyerPortal } from "./BuyerPortal";
import { PhoneField, PhoneSettings } from "./PhoneSettings";
import { VoiceCentre } from "./LiveCalls";
import { RecoveryCentre } from "./RecoveryCentre";
import { collectionSections, SectionNav, workspaceHref, workspaceRoute, type AgentSection, type CollectionSection, type MessageSection, type Page, type RecoverySection } from "./workspaceNavigation";

const message = (error: unknown) => error instanceof Error ? error.message : "Something went wrong";

function Brand() {
  return <div className="brand"><span className="brand-icon"><Wallet size={20}/></span>PayRecover <b>AI</b></div>;
}

function App() {
  const [profile, setProfile] = useState<Profile | null>();
  const [startupError, setStartupError] = useState("");
  const load = () => {
    setStartupError("");
    api<Profile>("/auth/me").then(setProfile).catch(error => {
      setProfile(null);
      if (!(error instanceof ApiError && error.status === 401)) setStartupError(message(error));
    });
  };
  useEffect(load, []);
  if (profile === undefined) return <main className="center" role="status">Loading workspace…</main>;
  if (startupError) return <main className="center"><p role="alert">{startupError}</p>
    <button onClick={load}>Retry</button><p><a href="/?buyer">Open Buyer Portal</a></p></main>;
  if (!profile) return <SignIn onSuccess={setProfile}/>;
  return <Workspace profile={profile} updateProfile={setProfile} onExit={() => setProfile(null)}/>;
}

function SignIn({ onSuccess }: {onSuccess: (data: Profile) => void}) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError("");
    try {
      onSuccess(await authenticate(mode, Object.fromEntries(new FormData(event.currentTarget))));
    } catch (failure) {
      setError(message(failure));
    } finally { setPending(false); }
  }
  const registering = mode === "register";
  return <main className="auth-layout">
    <section className="auth-brand"><Brand/><h1>Manage receivables in one workspace.</h1><p>Organize buyers and keep your team’s accounts receivable work together.</p></section>
    <section className="auth-form"><form onSubmit={submit}>
      <h2>{registering ? "Create your workspace" : "Sign in"}</h2>
      <p><a href="/?buyer">Buyer sign-in</a> · <a href="/?buyer&signup">Buyer sign-up</a></p>
      {registering && <><label>Your name<input name="name" required maxLength={120}/></label><label>Company name<input name="organization" required maxLength={120}/></label></>}
      <label>Email address<input name="email" type="email" autoComplete="email" required/></label>
      <label>Password<input name="password" type="password" autoComplete={registering ? "new-password" : "current-password"} minLength={10} maxLength={128} required/></label>
      <PhoneField label={registering ? "Phone number" : "Phone number (optional for first-time setup)"} required={registering}/>
      {error && <p role="alert" className="error">{error}</p>}
      <button disabled={pending}>{pending ? "Please wait…" : registering ? "Create workspace" : "Sign in"}<ArrowRight size={16}/></button>
      <button type="button" className="text-button" disabled={pending} onClick={() => {setMode(registering ? "login" : "register"); setError("");}}>
        {registering ? "Already have an account? Sign in" : "New to PayRecover? Create a workspace"}
      </button>
    </form></section>
  </main>;
}

function Workspace({ profile, updateProfile, onExit }: {profile: Profile; updateProfile: (value: Profile) => void; onExit: () => void}) {
  const [{page, section, workflowId}, setRoute] = useState(workspaceRoute);
  const [approvalRevision, setApprovalRevision] = useState(0);
  const [dueFilterRevision, setDueFilterRevision] = useState(0);
  const [focusedInvoice, setFocusedInvoice] = useState<{id: string; buyerId: string; nonce: number}>();
  const [menuOpen, setMenuOpen] = useState(false);
  const alerts = usePortalNotifications("/portal-notifications/workspace");
  const paymentVersion = usePaymentUpdates("/buyer-payments/events");
  const unreadByPage: Partial<Record<Page, boolean>> = {
    Messages: alerts.unread.has("inbox"),
    "Agent Centre": alerts.unread.has("submissions") || alerts.invoiceApprovals.length > 0,
    "Dispute Centre": alerts.unread.has("disputes"),
    Collections: ["incoming", "queue", "cases", "promises", "sandbox", "requests"].some(key => alerts.unread.has(key)),
  };
  const [visitedInvoices, setVisitedInvoices] = useState(page === "Invoices");
  const invoiceScroll = useRef(0);
  const main = useRef<HTMLElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const shouldFocus = useRef(false);
  useLayoutEffect(() => {
    window.scrollTo(0, page === "Invoices" ? invoiceScroll.current : 0);
    if (shouldFocus.current) {
      main.current?.focus({preventScroll: true});
      shouldFocus.current = false;
    }
  }, [page, section, workflowId]);
  useEffect(() => {
    const restoration = window.history.scrollRestoration;
    window.history.scrollRestoration = "manual";
    return () => {window.history.scrollRestoration = restoration;};
  }, []);
  useEffect(() => {
    function followHistory() {
      if (page === "Invoices") invoiceScroll.current = window.scrollY;
      const route = workspaceRoute();
      if (route.page === "Invoices") setVisitedInvoices(true);
      setMenuOpen(false);
      setRoute(route);
    }
    window.addEventListener("popstate", followHistory);
    return () => window.removeEventListener("popstate", followHistory);
  }, [page]);
  const {markSeen} = alerts;
  useEffect(() => {
    if (page === "Agent Centre" && section === "submissions") markSeen("submissions");
    if (page === "Dispute Centre") markSeen("disputes");
    if (page === "Collections" && section) markSeen(section);
    if (page === "Messages" && section === "inbox") markSeen("inbox");
  }, [page, section, markSeen]);
  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setMenuOpen(false);
      menuButton.current?.focus();
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [menuOpen]);
  function navigate(name: Page, nextSection?: string, nextWorkflow?: string) {
    setMenuOpen(false);
    if (name === page && (nextSection === undefined || nextSection === section) && nextWorkflow === workflowId) return;
    if (page === "Invoices") invoiceScroll.current = window.scrollY;
    if (name === "Invoices") setVisitedInvoices(true);
    shouldFocus.current = true;
    window.history.pushState(null, "", workspaceHref(name, nextSection, nextWorkflow));
    setRoute(workspaceRoute());
  }
  const [error, setError] = useState("");
  const admin = ["owner", "admin"].includes(profile.role);
  const editor = admin || ["accountant", "collector"].includes(profile.role);
  const navigation = [
    { name: "Overview", Icon: LayoutDashboard }, { name: "Buyers", Icon: Users },
    { name: "Invoices", Icon: FileText }, { name: "Payments", Icon: CreditCard },
    { name: "Collections", Icon: Mail },
    { name: "Messages", Icon: MessageSquare },
    { name: "Agent Centre", Icon: Bot },
    { name: "Voice Centre", Icon: Phone },
    { name: "Dispute Centre", Icon: Scale },
    { name: "Company settings", Icon: Building2 },
  ] as const;
  async function logout() {
    try { await signOut(); onExit(); } catch (failure) { setError(message(failure)); }
  }
  const scope = `workspace:${profile.organization.id}:${profile.id}`;
  const overdue = useOverdueInvoices(scope, paymentVersion);
  const invoiceApprovals = useInvoiceApprovalNotices(scope, alerts.invoiceApprovals,
    page === "Agent Centre" ? workflowId : undefined);
  const showingDueAlert = overdue.visible.length > 0;
  const showingInvoiceAlert = editor && !overdue.loading && !showingDueAlert &&
    !invoiceApprovals.focused && invoiceApprovals.unread.length > 0;
  const invoiceApprovalVersion = alerts.invoiceApprovals.map(({workflow_id, version}) => `${workflow_id}:${version}`).join("|");
  const dueFilter = page === "Invoices" && (section === "due" || section === "overdue") ? section : undefined;
  const collection = section as CollectionSection;
  const agent = section as AgentSection;
  const messageSection = section as MessageSection;
  return <div className="shell dashboard-shell supplier-workspace">
    {showingDueAlert && <OverdueInvoiceAlert invoices={overdue.visible} onDismiss={overdue.dismiss}
      onView={() => {
        overdue.dismiss();
        setDueFilterRevision(value => value + 1);
        navigate("Invoices", "due");
      }}/>}
    {showingInvoiceAlert && <InvoiceApprovalAlert notices={invoiceApprovals.unread}
      onDismiss={() => invoiceApprovals.acknowledge(invoiceApprovals.unread)}
      onOpen={notice => {
        invoiceApprovals.acknowledge([notice]);
        navigate("Agent Centre", "workflows", notice.workflow_id);
      }}/>}
    {editor && <CollectionsApprovalOverlay paused={overdue.loading || showingDueAlert || showingInvoiceAlert || !!invoiceApprovals.focused}
      version={[alerts.version("queue"), alerts.version("incoming"), paymentVersion].join("|")}
      onDecision={() => setApprovalRevision(value => value + 1)}/>}
    <aside className="supplier-sidebar"><div className="supplier-brand-row"><Brand/>
      <button type="button" className="supplier-menu-toggle" ref={menuButton} aria-expanded={menuOpen} aria-controls="supplier-nav-panel"
        onClick={() => setMenuOpen(value => !value)}>{menuOpen ? <X size={17}/> : <Menu size={17}/>}<span>Pages</span><UnreadDot show={Object.values(unreadByPage).some(Boolean)}/></button>
    </div><div id="supplier-nav-panel" className={"supplier-nav-panel" + (menuOpen ? " is-open" : "")}><nav aria-label="Workspace">
      {navigation.map(({ name, Icon }) => <button key={name} className={page === name ? "active" : ""} aria-current={page === name ? "page" : undefined} onClick={() => navigate(name)}><Icon size={18}/>{name}<UnreadDot show={!!unreadByPage[name]}/></button>)}
    </nav><div className="account"><strong>{profile.name}</strong><small>{profile.role}</small><button onClick={logout}><LogOut size={16}/> Sign out</button></div></div></aside>
    <div className="workspace">{page !== "Messages" && <header><Building2 size={17}/><span>{profile.organization.name}</span><NotificationSound {...alerts}/></header>}
      <main className="content supplier-page" ref={main} tabIndex={-1}>
        {error && <p role="alert" className="error">{error}</p>}
        {page === "Overview" && <OverviewPage admin={admin}
          openBuyers={() => navigate("Buyers")}
          openCollections={() => navigate("Collections")}
          openInvoices={() => navigate("Invoices")}
          openDueInvoices={() => navigate("Invoices", "due")}
          dueNotice={<DueInvoiceNotice count={overdue.count} failed={overdue.failed}
            onReview={overdue.showAll} onRetry={overdue.refresh}/>}
          paymentVersion={paymentVersion}/>}
        {page === "Buyers" && <Buyers editor={editor} admin={admin} paymentVersion={paymentVersion}
          onOpenInvoice={(invoiceId, buyerId) => {
            invoiceScroll.current = 0;
            setFocusedInvoice({id: invoiceId, buyerId, nonce: Date.now()});
            setVisitedInvoices(true);
            navigate("Invoices");
          }}/>}
        {visitedInvoices && <div hidden={page !== "Invoices"}><Invoices editor={editor} admin={admin}
          active={page === "Invoices"} dueFilter={dueFilter} dueFilterRevision={dueFilterRevision}
          initialInvoice={focusedInvoice}
          openCalls={() => navigate("Voice Centre")} paymentVersion={paymentVersion}
          openWorkflow={id => navigate("Agent Centre", "workflows", id)}/></div>}
        {page === "Payments" && <Payments editor={editor} paymentVersion={paymentVersion}/>}
        {page === "Messages" && <WorkbenchMessages editor={editor}
          view={!editor && messageSection === "compose" ? "inbox" : messageSection}
          onNavigate={next => navigate("Messages", next)} alerts={alerts} scope={scope}
          organization={profile.organization.name} paymentVersion={paymentVersion}/>}
        {page === "Agent Centre" && <AgentCentre key={workflowId ?? "agent"} editor={editor} view={agent}
          workflowId={workflowId} approvalVersion={invoiceApprovalVersion} openWorkflow={id => navigate("Agent Centre", "workflows", id)}
          onNavigate={next => navigate("Agent Centre", next)} alerts={alerts}/>}
        {page === "Collections" && <>
          <PageHero eyebrow="RECEIVABLES" title="Collections" description="Track payment requests, buyer promises, and reminders.">
            <button type="button" className="secondary" onClick={() => navigate("Messages", "inbox")}><Mail size={17}/> Buyer inbox</button>
          </PageHero>
          <SectionNav page="Collections" label="Collections sections" sections={collectionSections} active={collection}
            unread={alerts.unread} onNavigate={next => navigate("Collections", next)}/>
          <CollectionsView collection={collection} approvalRevision={approvalRevision}
            editor={editor} admin={admin} alerts={alerts} scope={scope}
            paymentVersion={paymentVersion} onOpenPayments={() => navigate("Payments")}/>
        </>}
        {page === "Voice Centre" && <VoiceCentre admin={admin} openInvoices={() => navigate("Invoices")}
          openPromises={() => navigate("Collections", "promises")} openCases={caseId => {
          navigate("Collections", "cases");
          if (caseId) window.history.replaceState(null, "", window.location.pathname + window.location.search + "#" + caseId);
        }}/>}
        {page === "Dispute Centre" && <RecoveryCentre section={section as RecoverySection} editor={editor} admin={admin}
          onNavigate={next => navigate("Dispute Centre", next)}/>}
        {page === "Company settings" && <>
          <PageHero eyebrow="WORKSPACE" title="Company settings" description="Manage company information and payment receiving details."/>
          <Settings company={profile.organization} admin={admin} onSave={organization => updateProfile({...profile, organization})}/>
          <ReceivingPaymentSettings admin={admin}/>
          <PhoneSettings description="Keep your own contact number current for callbacks and reminders."/>
        </>}
      </main>
    </div>
  </div>;
}

function CollectionsView({collection, approvalRevision, editor, admin, alerts, scope, paymentVersion, onOpenPayments}: {
  collection: CollectionSection; approvalRevision: number; editor: boolean; admin: boolean;
  alerts: PortalAlerts; scope: string; paymentVersion: string; onOpenPayments: () => void;
}) {
  const [visitedRequests, setVisitedRequests] = useState(collection === "requests");
  const [visitedAutomation, setVisitedAutomation] = useState(collection !== "requests");
  const [lastAutomation, setLastAutomation] = useState<Exclude<CollectionSection, "requests">>(
    collection === "requests" ? "queue" : collection,
  );
  if (collection === "requests" && !visitedRequests) setVisitedRequests(true);
  if (collection !== "requests") {
    if (!visitedAutomation) setVisitedAutomation(true);
    if (lastAutomation !== collection) setLastAutomation(collection);
  }
  return <>
    {visitedRequests && <div hidden={collection !== "requests"}>
      <LivePaymentRequests editor={editor} openPayments={onOpenPayments} alerts={alerts} paymentVersion={paymentVersion}/>
    </div>}
    {visitedAutomation && <div hidden={collection === "requests"}>
      <CollectionsAutomation tab={lastAutomation} active={collection !== "requests"}
        approvalRevision={approvalRevision} editor={editor} admin={admin} alerts={alerts} scope={scope}/>
    </div>}
  </>;
}

function Card({ children }: {children: ReactNode}) { return <section className="card">{children}</section>; }

function Buyers({ editor, admin, paymentVersion, onOpenInvoice }: {
  editor: boolean; admin: boolean; paymentVersion: string; onOpenInvoice: (invoiceId: string, buyerId: string) => void;
}) {
  const [selected, setSelected] = useState<Buyer>();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("name");
  const [financials, setFinancials] = useState<Record<string, BuyerFinancials>>();
  const [financialError, setFinancialError] = useState("");
  const [data, setData] = useState<BuyerPage>();
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<Buyer | "new">();
  const [removing, setRemoving] = useState<Buyer>();
  const actionPanel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (editing || removing) actionPanel.current?.scrollIntoView({block: "start"});
  }, [editing, removing]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const load = (start: number) => api<BuyerPage>("/buyers?offset=" + start).then(setData);
  useEffect(() => {
    let active = true;
    api<BuyerPage>("/buyers?offset=" + offset).then(result => { if (active) setData(result); })
      .catch(error => { if (active) setError(message(error)); });
    return () => { active = false; };
  }, [offset]);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const body: BuyerInput = {name: String(fields.get("name")), reference: String(fields.get("reference")),
      email: String(fields.get("email")) || null, phone: String(fields.get("phone")) || null,
      payment_terms_days: Number(fields.get("terms"))};
    setPending(true);
    setError("");
    try {
      if (editing && editing !== "new") await api("/buyers/" + editing.id, "PATCH", body);
      else await api("/buyers", "POST", body);
      setEditing(undefined);
      await load(offset);
    } catch (failure) { setError(message(failure)); }
    finally { setPending(false); }
  }
  async function remove() {
    if (!removing) return;
    setPending(true);
    setError("");
    try {
      await api("/buyers/" + removing.id, "DELETE");
      if (selected?.id === removing.id) setSelected(undefined);
      setRemoving(undefined);
      if (offset > 0 && data?.items.length === 1) setOffset(offset - 50);
      else await load(offset);
    } catch (failure) { setError(message(failure)); }
    finally { setPending(false); }
  }
  const record = editing === "new" ? undefined : editing;
  useEffect(() => {
    if (!data?.items.length) return;
    let current = true;
    setFinancialError("");
    const query = new URLSearchParams(data.items.map(item => ["buyer_ids", item.id]));
    api<Record<string, BuyerFinancials>>("/buyer-financials?" + query)
      .then(result => {if (current) setFinancials(result);})
      .catch(failure => {if (current) setFinancialError(message(failure));});
    return () => {current = false;};
  }, [data, paymentVersion]);
  const visibleBuyers = (data?.items ?? []).filter(item =>
    [item.name, item.email, item.reference].some(value => value?.toLowerCase().includes(search.toLowerCase()))
  ).sort((a, b) => sort === "balance"
    ? Number(financials?.[b.id]?.outstanding_inr ?? 0) - Number(financials?.[a.id]?.outstanding_inr ?? 0)
    : a.name.localeCompare(b.name));
  const totalsReady = !!data && !financialError && data.items.every(item => financials?.[item.id]);
  const sumKey = (key: "billed_inr" | "received_inr" | "outstanding_inr") =>
    data?.items.reduce((total, item) => total + Number(financials?.[item.id]?.[key] ?? 0), 0) ?? 0;
  const pageTotal = (key: "billed_inr" | "received_inr" | "outstanding_inr") => totalsReady
    ? invoiceMoney(sumKey(key).toFixed(2), "INR") : "—";
  const billedNum = sumKey("billed_inr");
  const receivedNum = sumKey("received_inr");
  const outstandingNum = sumKey("outstanding_inr");
  const collectedPct = totalsReady && billedNum > 0 ? Math.min(100, Math.round((receivedNum / billedNum) * 100)) : 0;

  return <div className="wb-stack">
    <PageHero eyebrow="CUSTOMER ACCOUNTS" title="Buyers" description="Manage buyer accounts, inspect ledgers, and track collections per company.">
      {editor && <button type="button" className="secondary" onClick={() => {setEditing("new"); setRemoving(undefined);}}><Plus size={17}/> Add buyer</button>}
    </PageHero>

    <div className="wb-kpis" aria-label="Buyer totals">
      <div className="wb-kpi is-highlight">
        <div className="wb-kpi-top">
          <span>Total buyers</span>
          <span className="wb-kpi-icon" aria-hidden="true"><Users size={16}/></span>
        </div>
        <div className="wb-kpi-value">{data?.total ?? "—"}</div>
        <div className="wb-kpi-sub"><span>Across your workspace</span></div>
      </div>

      <div className="wb-kpi is-violet">
        <div className="wb-kpi-top">
          <span>Total billed</span>
          <span className="wb-kpi-icon" aria-hidden="true"><FileText size={16}/></span>
        </div>
        <div className="wb-kpi-value">{pageTotal("billed_inr")}</div>
        <div className="wb-kpi-sub"><span>Buyers on this page · INR</span></div>
      </div>

      <div className="wb-kpi is-warn">
        <div className="wb-kpi-top">
          <span>Received on bills</span>
          <span className="wb-kpi-icon" aria-hidden="true"><CheckCircle2 size={16}/></span>
        </div>
        <div className="wb-kpi-value">{pageTotal("received_inr")}</div>
        <div className="wb-bar" aria-hidden="true"><i style={{width: `${collectedPct}%`}}/></div>
        <div className="wb-kpi-sub"><span>{totalsReady ? `${collectedPct}% collected` : "Allocated payments"}</span></div>
      </div>

      <div className="wb-kpi is-rose">
        <div className="wb-kpi-top">
          <span>Outstanding balance</span>
          <span className="wb-kpi-icon" aria-hidden="true"><Wallet size={16}/></span>
        </div>
        <div className="wb-kpi-value">{pageTotal("outstanding_inr")}</div>
        <div className="wb-kpi-sub"><span>Open receivable · INR</span></div>
      </div>
    </div>

    {error && <p role="alert" className="error" style={{margin: 0}}>{error}</p>}
    {financialError && <p role="alert" className="error" style={{margin: 0}}>Buyer totals unavailable. {financialError}</p>}

    <div ref={actionPanel} style={{display: "grid", gap: ".85rem"}}>
      {editing && <section className="wb-panel">
        <div className="wb-panel-head">
          <div>
            <h2>{record ? "Edit buyer account" : "Add buyer account"}</h2>
            <p>Maintain billing contact details and default payment terms.</p>
          </div>
        </div>
        <form key={record?.id ?? "new"} className="wb-panel-body" onSubmit={save}>
          <div className="form-grid">
            <label>Company name<input name="name" required maxLength={120} defaultValue={record?.name}/></label>
            <label>Reference<input name="reference" maxLength={80} defaultValue={record?.reference}/></label>
            <label>Email<input name="email" type="email" defaultValue={record?.email ?? ""}/></label>
            <PhoneField label="Buyer contact phone" value={record?.phone}/>
            <label>Payment terms (days)<input name="terms" type="number" min={0} max={365} required defaultValue={record?.payment_terms_days ?? 30}/></label>
          </div>
          <div className="actions">
            <button disabled={pending}>Save buyer</button>
            <button type="button" className="secondary" disabled={pending} onClick={() => setEditing(undefined)}>Cancel</button>
          </div>
        </form>
      </section>}

      {removing && <section className="wb-panel">
        <div className="wb-panel-body">
          <p style={{margin: 0}}>Delete <strong>{removing.name}</strong> from this workspace? Existing invoice history cannot be restored.</p>
          <div className="actions">
            <button className="danger" disabled={pending} onClick={remove}>Delete buyer</button>
            <button type="button" className="secondary" disabled={pending} onClick={() => setRemoving(undefined)}>Cancel</button>
          </div>
        </div>
      </section>}
    </div>

    <section className="wb-panel" aria-label="Buyer directory">
      <div className="wb-panel-head">
        <div>
          <span className="eyebrow">YOUR BUYER NETWORK</span>
          <h2>Buyer directory</h2>
          <p>Select an account to explore its bills, receipts, and portal access.</p>
        </div>
        <span className="count-pill">{visibleBuyers.length} on this page</span>
      </div>

      <div className="wb-toolbar">
        <div className="wb-toolbar-left">
          <label className="wb-search" style={{margin: 0}}>
            <Search size={16} aria-hidden="true"/>
            <input aria-label="Search buyers on this page" placeholder="Search company, email, or reference…"
              value={search} onChange={e => setSearch(e.target.value)}/>
          </label>
        </div>
        <div className="actions">
          <select aria-label="Sort buyers" className="wb-select" value={sort} onChange={e => setSort(e.target.value)}>
            <option value="name">Sort: Company name</option>
            <option value="balance">Sort: Highest outstanding</option>
          </select>
        </div>
      </div>

      {!data && <div className="wb-empty" role="status">{error ? "Buyer directory is unavailable." : "Loading buyers…"}</div>}
      {data && !visibleBuyers.length && <div className="wb-empty">
        <Users size={24} aria-hidden="true"/>
        <strong>{search ? "No matching buyers" : "Your buyer directory starts here"}</strong>
        <p>{search ? "Try another company name or reference on this page." : "Add a buyer to start tracking their invoices and payments."}</p>
      </div>}

      {!!visibleBuyers.length && <div className="wb-list">
        {visibleBuyers.map((item, idx) => {
          const totals = financials?.[item.id];
          const percent = totals && Number(totals.billed_inr) > 0
            ? Math.min(100, Math.max(0, Number(totals.received_inr) / Number(totals.billed_inr) * 100))
            : 0;
          const isSelected = selected?.id === item.id;
          const toggleBuyer = () => setSelected(current => current?.id === item.id ? undefined : item);
          return <article className={"wb-buyer-row" + (isSelected ? " is-selected" : "")} key={item.id}>
            <div className="wb-buyer-main" onClick={toggleBuyer}>
              <div className="wb-buyer-id">
                <span className="wb-avatar" data-tone={idx % 4} aria-hidden="true">
                  {item.name.split(/\s+/).slice(0, 2).map(word => word[0]).join("")}
                </span>
                <div style={{minWidth: 0}}>
                  <button type="button" className="wb-buyer-name-btn" aria-expanded={isSelected}
                    onClick={event => {event.stopPropagation(); toggleBuyer();}}>
                    {item.name}
                  </button>
                  <div className="wb-buyer-contact">
                    {[item.email || "No email", item.phone || "No phone"].join(" · ")}
                  </div>
                  <div className="wb-tags">
                    <span className="wb-tag">{totals?.bill_count ?? "—"} {totals?.bill_count === 1 ? "bill" : "bills"}</span>
                    <span className="wb-tag">{item.payment_terms_days}-day terms</span>
                    {item.reference && <span className="wb-tag">{item.reference}</span>}
                  </div>
                </div>
              </div>

              <div className="wb-buyer-nums">
                <div className="wb-num-col">
                  <span>Billed</span>
                  <strong>{totals ? invoiceMoney(totals.billed_inr, "INR") : "—"}</strong>
                </div>
                <div className="wb-num-col">
                  <span>Received</span>
                  <strong>{totals ? invoiceMoney(totals.received_inr, "INR") : "—"}</strong>
                </div>
                <div className="wb-num-col is-due">
                  <span>Outstanding</span>
                  <strong>{totals ? invoiceMoney(totals.outstanding_inr, "INR") : "—"}</strong>
                </div>
                {totals && <div className="wb-buyer-progress">
                  <div className="wb-bar" role="meter" aria-label={item.name + " collected"} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
                    <i style={{width: percent + "%"}}/>
                  </div>
                  <small>{percent.toFixed(0)}% collected</small>
                </div>}
              </div>

              <div className="wb-buyer-actions" onClick={event => event.stopPropagation()}>
                {editor && <>
                  <button type="button" className="wb-icon-btn" disabled={pending}
                    title={"Edit " + item.name} aria-label={"Edit " + item.name}
                    onClick={() => {setEditing(item); setRemoving(undefined);}}>
                    <Pencil size={15}/>
                  </button>
                  <button type="button" className="wb-icon-btn is-danger" disabled={pending}
                    title={"Delete " + item.name} aria-label={"Delete " + item.name}
                    onClick={() => {setRemoving(item); setEditing(undefined);}}>
                    <Trash2 size={15}/>
                  </button>
                </>}
                <button type="button" className="secondary wb-toggle-btn" aria-expanded={isSelected}
                  onClick={toggleBuyer}>
                  {isSelected ? "Hide" : "Details"} <ChevronDown size={14} className="wb-chevron"/>
                </button>
              </div>
            </div>

            {isSelected && <div className="wb-buyer-drawer">
              <BuyerLedger
                key={item.id}
                inline
                buyer={item}
                totals={financials?.[item.id]}
                onClose={() => setSelected(undefined)}
                onOpenInvoice={onOpenInvoice}
                paymentVersion={paymentVersion}
                portalAccess={admin ? <BuyerInvitation key={"access-" + item.id} embedded buyer={item}/> : undefined}
              />
            </div>}
          </article>;
        })}
      </div>}

      {data && data.total > 50 && <div className="wb-panel-footer">
        <span>Showing {offset + 1}–{offset + data.items.length} of {data.total}</span>
        <div className="actions">
          <button className="secondary wb-btn-sm" disabled={!offset || pending} onClick={() => setOffset(Math.max(0, offset - 50))}>Previous</button>
          <button className="secondary wb-btn-sm" disabled={offset + 50 >= data.total || pending} onClick={() => setOffset(offset + 50)}>Next</button>
        </div>
      </div>}
    </section>
  </div>;
}

function Settings({ company, admin, onSave }: {company: Company; admin: boolean; onSave: (value: Company) => void}) {
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [pending, setPending] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setSaved(false);
    setPending(true);
    try {
      onSave(await api<Company>("/organizations/current", "PATCH", Object.fromEntries(new FormData(event.currentTarget))));
      setSaved(true);
    } catch (failure) { setError(message(failure)); }
    finally { setPending(false); }
  }
  return <Card><form onSubmit={submit}><h2>Company details</h2>
    {admin && <p>Workspace ID <code>{company.id}</code></p>}
    <div className="form-grid"><label>Company name<input name="name" required maxLength={120} defaultValue={company.name} readOnly={!admin}/></label>
    <label>Time zone<input name="timezone" required maxLength={80} defaultValue={company.timezone} readOnly={!admin}/></label><label>Currency<input value={company.currency} readOnly/></label></div>
    {error && <p role="alert" className="error">{error}</p>}{saved && <p role="status">Company settings saved.</p>}
    {admin && <button disabled={pending}>Save settings</button>}
  </form></Card>;
}

createRoot(document.getElementById("root")!).render(
  new URLSearchParams(window.location.search).has("buyer") ? <BuyerPortal/> : <App/>,
);
