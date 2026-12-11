import { useEffect, useRef, useState } from 'react';
import {
  Activity,
  Bell,
  Bolt,
  BrainCircuit,
  ChevronDown,
  CreditCard,
  FileSpreadsheet,
  Gauge,
  Home,
  LayoutDashboard,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Radio,
  RefreshCw,
  Database,
  Link2,
  Shield,
  ShieldCheck,
  Users,
  Wrench,
  X,
  Zap,
} from 'lucide-react';
import { api, getAuthToken, getEventStreamUrl, setAuthToken, setUnauthorizedHandler } from './api';
import { LoginScreen } from './components/LoginScreen';
import { PrintableInvoiceModal } from './components/PrintableInvoiceModal';
import { PrintableReceiptModal } from './components/PrintableReceiptModal';
import { StatusBadge } from './components/StatusBadge';
import { WorkflowWizardModal } from './components/WorkflowWizardModal';
import { AnomaliesPage } from './pages/AnomaliesPage';
import { AuditLogsPage } from './pages/AuditLogsPage';
import { BillingTariffsPage } from './pages/BillingTariffsPage';
import { ConnectionsPage } from './pages/ConnectionsPage';
import { CustomerPortalPage } from './pages/CustomerPortalPage';
import { CustomersPage } from './pages/CustomersPage';
import { DashboardPage } from './pages/DashboardPage';
import { FieldOpsPage } from './pages/FieldOpsPage';
import { MetersReadingsPage } from './pages/MetersReadingsPage';
import { PaymentsPage } from './pages/PaymentsPage';
import { SmartMetersPage } from './pages/SmartMetersPage';
import { SapIsuPage } from './pages/SapIsuPage';
import { SystemSettingsPage } from './pages/SystemSettingsPage';
import { UsersRbacPage } from './pages/UsersRbacPage';

// Sidebar navigation.
//
// Each item belongs to a sidebar section through its `group` field. Sections are shown in the
// order of NAV_GROUPS; inside a section, items keep their order in NAV_ITEMS. To add a page,
// add ONE entry to NAV_ITEMS with an existing group name, e.g.
//   { key: 'sap_isu', group: 'Billing & Revenue', label: 'SAP IS-U Integration', subtitle: '...', icon: Link2, roles: ['admin'] },
//   { key: 'system', group: 'Administration', label: 'System & Database', subtitle: '...', icon: Database, roles: ['admin'] },
// (import the icon from lucide-react), then render the page for that key in <main> below.
// A group name that is not in NAV_GROUPS still works: it becomes a new section after the listed ones.
const NAV_GROUPS = ['Operations', 'Customers & Network', 'Billing & Revenue', 'Field & Assets', 'Administration'];

const NAV_ITEMS = [
  {
    key: 'dashboard',
    group: 'Operations',
    label: 'Operations Overview',
    subtitle: 'Zone-filtered grid KPIs, revenue efficiency, anomalies, and live SSE alerts',
    icon: LayoutDashboard,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'customers',
    group: 'Customers & Network',
    label: 'Customers',
    subtitle: 'Customer directory, account balances, and 360° audit trails',
    icon: Users,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'connections',
    group: 'Customers & Network',
    label: 'Connections',
    subtitle: 'Supply provisioning, disconnections, reconnections, and lifecycle history',
    icon: Bolt,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'meters',
    group: 'Field & Assets',
    label: 'Meters & Readings',
    subtitle: 'Meter hardware, replacements, monthly readings, and kWh calculation',
    icon: Gauge,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'smart_meters',
    group: 'Field & Assets',
    label: 'Smart Meters & IoT',
    subtitle: 'Timestamped telemetry ingestion, simulator, hourly/daily charts, missing reads',
    icon: Radio,
    roles: ['admin', 'billing_officer', 'field_technician', 'auditor'],
  },
  {
    key: 'anomalies',
    group: 'Operations',
    label: 'ML Anomaly Detection',
    subtitle: 'Isolation Forest & baseline monitoring for suspicious consumption drops/spikes',
    icon: BrainCircuit,
    roles: ['admin', 'billing_officer', 'field_technician', 'auditor'],
  },
  {
    key: 'field_ops',
    group: 'Field & Assets',
    label: 'Field Operations',
    subtitle: 'Work orders, technician assignments, inspection notes, and photo evidence',
    icon: Wrench,
    roles: ['admin', 'billing_officer', 'field_technician', 'auditor'],
  },
  {
    key: 'billing',
    group: 'Billing & Revenue',
    label: 'Billing & Tariffs',
    subtitle: 'Async billing jobs, TOU/demand/subsidy tariffs, versioning, and adjustments',
    icon: FileSpreadsheet,
    roles: ['admin', 'billing_officer', 'cashier', 'auditor'],
  },
  {
    key: 'payments',
    group: 'Billing & Revenue',
    label: 'Payments & Reconciliation',
    subtitle: 'Idempotent receipts, FIFO settlement, reversals/refunds, and cash reconciliation',
    icon: CreditCard,
    roles: ['admin', 'billing_officer', 'cashier', 'auditor'],
  },
  {
    key: 'sap_isu',
    group: 'Billing & Revenue',
    label: 'SAP IS-U Integration',
    subtitle: 'SAP sync queue, dunning runs, implausible readings, and move-in / move-out',
    icon: Link2,
    roles: ['admin', 'billing_officer', 'auditor'],
  },
  {
    key: 'audit',
    group: 'Administration',
    label: 'Audit Trail',
    subtitle: 'Immutable log of every system operation, actor, role, and state diff',
    icon: Shield,
    roles: ['admin', 'auditor', 'billing_officer'],
  },
  {
    key: 'users',
    group: 'Administration',
    label: 'Users & RBAC',
    subtitle: 'Manage employee roles, permissions, and customer portal accounts',
    icon: ShieldCheck,
    roles: ['admin'],
  },
  {
    key: 'system',
    group: 'Administration',
    label: 'System & Database',
    subtitle: 'Active database (local or online) and online connection testing',
    icon: Database,
    roles: ['admin', 'auditor'],
  },
];

// Groups the role-filtered nav items into sidebar sections (see NAV_GROUPS above).
function groupNavItems(items) {
  const order = [...NAV_GROUPS];
  items.forEach((item) => {
    const group = item.group || 'Other';
    if (!order.includes(group)) order.push(group);
  });
  return order
    .map((group) => ({ group, items: items.filter((item) => (item.group || 'Other') === group) }))
    .filter((section) => section.items.length > 0);
}

function initials(name) {
  return (
    String(name || '')
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0].toUpperCase())
      .join('') || '?'
  );
}

const SIDEBAR_COLLAPSED_KEY = 'veytrix.sidebarCollapsed';

function readSidebarCollapsed() {
  try {
    return window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === '1';
  } catch {
    return false;
  }
}

function LiveStatus({ health }) {
  const state = health.status === 'ok' ? 'online' : health.status === 'checking' ? 'checking' : 'offline';
  const label = state === 'online' ? 'Live' : state === 'checking' ? 'Connecting' : 'Offline';
  return (
    <div
      className={`live-status ${state}`}
      role="status"
      title={`API ${state} · database ${health.database_dialect}`}
    >
      <span className={`status-dot ${state === 'online' ? '' : state}`} aria-hidden="true" />
      <span className="live-label">{label}</span>
      {state === 'online' ? <span className="live-meta">API · {health.database_dialect}</span> : null}
      {state !== 'online' ? <span className="visually-hidden">API {state}</span> : null}
    </div>
  );
}

function UserMenu({ user, onLogout, logoutLabel = 'Sign out' }) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef(null);
  const triggerRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false);
    };
    const onKey = (e) => {
      if (e.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div className="user-menu" ref={wrapRef}>
      <button
        ref={triggerRef}
        type="button"
        className="user-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Account menu for ${user.full_name}`}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="avatar" aria-hidden="true">{initials(user.full_name)}</span>
        <span className="user-menu-name">{user.full_name}</span>
        <ChevronDown size={15} aria-hidden="true" />
      </button>
      {open ? (
        <div className="user-menu-panel" role="menu">
          <div className="user-menu-header">
            <span className="avatar avatar-lg" aria-hidden="true">{initials(user.full_name)}</span>
            <div>
              <div className="name">{user.full_name}</div>
              <div className="email">{user.email}</div>
              <StatusBadge value={user.role} />
            </div>
          </div>
          <button
            type="button"
            role="menuitem"
            className="user-menu-item danger"
            onClick={() => {
              setOpen(false);
              onLogout();
            }}
          >
            <LogOut size={15} aria-hidden="true" /> {logoutLabel}
          </button>
        </div>
      ) : null}
    </div>
  );
}

function Toast({ message, onDismiss }) {
  return (
    <div className="toast" role="status" aria-live="polite">
      <Bell size={16} aria-hidden="true" />
      <span className="toast-msg">{message}</span>
      <button type="button" className="toast-close" onClick={onDismiss} aria-label="Dismiss notification">
        <X size={14} />
      </button>
    </div>
  );
}

export default function App() {
  const [currentUser, setCurrentUser] = useState(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [activePage, setActivePage] = useState('dashboard');

  const [summary, setSummary] = useState(null);
  const [tariffs, setTariffs] = useState([]);
  const [health, setHealth] = useState({ status: 'checking', database_dialect: 'postgres' });
  const [dashFilters, setDashFilters] = useState({
    feeder_zone: '',
    connection_type: '',
    tariff_plan_id: '',
    billing_period: '',
  });
  const [liveJobEvent, setLiveJobEvent] = useState(null);

  const [invoiceModalBillId, setInvoiceModalBillId] = useState(null);
  const [receiptModalPaymentId, setReceiptModalPaymentId] = useState(null);
  const [showWorkflowWizard, setShowWorkflowWizard] = useState(false);
  const [prefillPayment, setPrefillPayment] = useState(null);
  const [toastMsg, setToastMsg] = useState('');

  const showToast = (msg) => setToastMsg(msg);

  // Shell-only UI state: desktop icon-rail collapse (remembered) and the mobile nav drawer.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(readSidebarCollapsed);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const toggleSidebarCollapsed = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_COLLAPSED_KEY, next ? '1' : '0');
      } catch {
        // storage unavailable (private mode); keep the in-memory value
      }
      return next;
    });
  };

  useEffect(() => {
    if (!mobileNavOpen) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') setMobileNavOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mobileNavOpen]);

  useEffect(() => {
    if (!toastMsg) return;
    const t = setTimeout(() => setToastMsg(''), 4200);
    return () => clearTimeout(t);
  }, [toastMsg]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      resetSession();
    });
    const token = getAuthToken();
    if (!token) {
      setCheckingAuth(false);
      return;
    }
    api
      .me()
      .then((user) => setCurrentUser(user))
      .catch(() => setAuthToken(''))
      .finally(() => setCheckingAuth(false));
  }, []);

  // Live-event handlers are created once per login, so read the current filters through a
  // ref; otherwise every SSE event refreshes the dashboard with the filters from login time.
  const dashFiltersRef = useRef(dashFilters);
  dashFiltersRef.current = dashFilters;

  const refreshCore = (overrideFilters = dashFiltersRef.current) => {
    api
      .health()
      .then((res) => setHealth(res))
      .catch(() => setHealth({ status: 'offline', database_dialect: 'unknown' }));

    if (!currentUser) return;
    if (currentUser.role !== 'customer') {
      api
        .dashboardSummary(overrideFilters)
        .then((res) => setSummary(res))
        .catch((err) => showToast(err.message));
    }
    api
      .listTariffs()
      .then((res) => setTariffs(res))
      .catch(() => {});
  };

  useEffect(() => {
    if (currentUser) {
      refreshCore();
    }
  }, [currentUser, dashFilters]);

  // Connect live SSE EventSource stream when authenticated
  useEffect(() => {
    if (!currentUser) return undefined;
    const es = new EventSource(getEventStreamUrl());
    es.onmessage = (evt) => {
      try {
        const parsed = JSON.parse(evt.data);
        if (parsed.type === 'billing_job_progress') {
          setLiveJobEvent(parsed.data);
          if (parsed.data?.status === 'completed' || parsed.data?.status === 'completed_with_errors') {
            refreshCore();
          }
        } else if (parsed.type === 'anomaly_detected') {
          showToast(`ML Scan: ${parsed.data.new_alerts} new anomaly alert(s) flagged!`);
          refreshCore();
        } else if (parsed.type === 'payment_recorded') {
          refreshCore();
        }
      } catch {
        // ignore keepalives
      }
    };
    es.onerror = () => {
      // EventSource retries forever on its own. If the token has expired the retries all
      // fail with 401, so check the session once and sign out instead of looping.
      // (A 401 from /auth/me clears the token and signs out; a plain network error doesn't,
      // so the stream keeps retrying until the API is back.)
      if (es.readyState === EventSource.CLOSED || es.readyState === EventSource.CONNECTING) {
        api.me().catch(() => {
          if (!getAuthToken()) es.close();
        });
      }
    };
    return () => es.close();
  }, [currentUser]);

  const resetSession = () => {
    setAuthToken('');
    setCurrentUser(null);
    setSummary(null);
    setLiveJobEvent(null);
    setInvoiceModalBillId(null);
    setReceiptModalPaymentId(null);
    setPrefillPayment(null);
    setShowWorkflowWizard(false);
    setActivePage('dashboard');
  };

  const handleLogout = resetSession;

  const handlePayFromBill = (bill) => {
    setInvoiceModalBillId(null);
    setPrefillPayment({
      customerId: bill.customer_id,
      billId: bill.id,
      amount: bill.balance_due,
    });
    setActivePage('payments');
  };

  const handlePayFromCustomer = (customer) => {
    setPrefillPayment({
      customerId: customer.id,
      billId: null,
      amount: customer.outstanding_balance,
    });
    setActivePage('payments');
  };

  if (checkingAuth) {
    return (
      <div className="app-loading" role="status">
        <span className="spinner" aria-hidden="true" />
        Checking Veytrix session...
      </div>
    );
  }

  if (!currentUser) {
    return <LoginScreen onLoggedIn={(user) => setCurrentUser(user)} />;
  }

  const shellClass = `app-shell${sidebarCollapsed ? ' sidebar-collapsed' : ''}${mobileNavOpen ? ' mobile-nav-open' : ''}`;

  const sidebarBrand = (title, sub) => (
    <div className="brand">
      <div className="brand-icon" aria-hidden="true"><Zap size={18} /></div>
      <div className="brand-text">
        <div className="brand-title">{title}</div>
        <div className="brand-sub">{sub}</div>
      </div>
    </div>
  );

  const collapseButton = (
    <button
      type="button"
      className="sidebar-collapse-btn"
      onClick={toggleSidebarCollapsed}
      aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
      aria-expanded={!sidebarCollapsed}
      aria-controls="app-sidebar"
      title={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
    >
      {sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
      <span className="collapse-label">Collapse</span>
    </button>
  );

  const mobileMenuButton = (
    <button
      type="button"
      className="btn btn-ghost btn-icon topbar-menu-btn"
      onClick={() => setMobileNavOpen(true)}
      aria-label="Open navigation"
      aria-controls="app-sidebar"
      aria-expanded={mobileNavOpen}
    >
      <Menu size={18} />
    </button>
  );

  if (currentUser.role === 'customer') {
    return (
      <div className={shellClass}>
        <aside className="sidebar" id="app-sidebar" aria-label="Portal navigation">
          {sidebarBrand('Veytrix Portal', 'Customer Self-Service')}
          <nav className="sidebar-nav">
            <div className="nav-group">
              <div className="nav-group-label">My Account</div>
              <ul className="nav-list">
                <li>
                  <button
                    type="button"
                    className="nav-item active"
                    aria-current="page"
                    title="My Electricity Account"
                    onClick={() => setMobileNavOpen(false)}
                  >
                    <Home size={17} aria-hidden="true" />
                    <span className="nav-label">My Electricity Account</span>
                  </button>
                </li>
              </ul>
            </div>
          </nav>
          <div className="sidebar-footer">
            <div className="sidebar-user" title={currentUser.email}>
              <span className="avatar" aria-hidden="true">{initials(currentUser.full_name)}</span>
              <div className="sidebar-user-text">
                <div className="sidebar-user-name">{currentUser.full_name}</div>
                <div className="sidebar-user-meta">{currentUser.email}</div>
              </div>
            </div>
            {collapseButton}
          </div>
        </aside>
        <div className="sidebar-overlay" onClick={() => setMobileNavOpen(false)} aria-hidden="true" />

        <div className="main-area">
          <header className="topbar">
            <div className="topbar-left">
              {mobileMenuButton}
              <div className="topbar-title">
                <ol className="breadcrumb" aria-label="Breadcrumb">
                  <li>Customer Portal</li>
                  <li aria-current="page">My Account</li>
                </ol>
                <h1>My Electricity Account</h1>
                <p>View smart consumption, download bills, pay online, and submit service requests</p>
              </div>
            </div>
            <div className="topbar-actions">
              <LiveStatus health={health} />
              <span className="topbar-divider" aria-hidden="true" />
              <UserMenu user={currentUser} onLogout={handleLogout} logoutLabel="Switch Role / Sign Out" />
            </div>
          </header>
          <main className="page-content">
            <CustomerPortalPage
              currentUser={currentUser}
              onToast={showToast}
              onOpenInvoice={(id) => setInvoiceModalBillId(id)}
              onOpenReceipt={(id) => setReceiptModalPaymentId(id)}
            />
          </main>
        </div>

        {invoiceModalBillId ? (
          <PrintableInvoiceModal
            billId={invoiceModalBillId}
            onClose={() => setInvoiceModalBillId(null)}
          />
        ) : null}
        {receiptModalPaymentId ? (
          <PrintableReceiptModal
            paymentId={receiptModalPaymentId}
            onClose={() => setReceiptModalPaymentId(null)}
          />
        ) : null}
        {toastMsg ? <Toast message={toastMsg} onDismiss={() => setToastMsg('')} /> : null}
      </div>
    );
  }

  const allowedNav = NAV_ITEMS.filter((item) => item.roles.includes(currentUser.role));
  const activeMeta = allowedNav.find((n) => n.key === activePage) || allowedNav[0];
  const currentKey = activeMeta.key;
  const navSections = groupNavItems(allowedNav);

  return (
    <div className={shellClass}>
      <aside className="sidebar" id="app-sidebar" aria-label="Main navigation">
        {sidebarBrand('Veytrix ERP 2.0', 'Intelligent Grid Platform')}

        <nav className="sidebar-nav">
          {navSections.map((section) => (
            <div className="nav-group" key={section.group}>
              <div className="nav-group-label">{section.group}</div>
              <ul className="nav-list">
                {section.items.map((item) => {
                  const Icon = item.icon;
                  const badge =
                    item.key === 'anomalies' && summary?.open_anomaly_alerts > 0
                      ? summary.open_anomaly_alerts
                      : item.key === 'field_ops' && summary?.pending_work_orders > 0
                      ? summary.pending_work_orders
                      : item.key === 'meters' && summary?.unbilled_readings_count > 0
                      ? summary.unbilled_readings_count
                      : null;
                  const isActive = currentKey === item.key;
                  return (
                    <li key={item.key}>
                      <button
                        type="button"
                        className={`nav-item ${isActive ? 'active' : ''}`}
                        aria-current={isActive ? 'page' : undefined}
                        title={item.label}
                        onClick={() => {
                          setActivePage(item.key);
                          setMobileNavOpen(false);
                        }}
                      >
                        <Icon size={17} aria-hidden="true" />
                        <span className="nav-label">{item.label}</span>
                        {badge ? (
                          <span className="nav-pill">
                            {badge}
                            <span className="visually-hidden"> pending</span>
                          </span>
                        ) : null}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>

        <div className="sidebar-footer">
          {['admin', 'billing_officer'].includes(currentUser.role) ? (
            <button
              type="button"
              className="btn sidebar-cta"
              onClick={() => setShowWorkflowWizard(true)}
              title="Guided Billing Flow"
            >
              <Activity size={16} aria-hidden="true" />
              <span className="sidebar-cta-label">Guided Billing Flow</span>
            </button>
          ) : null}
          {collapseButton}
        </div>
      </aside>
      <div className="sidebar-overlay" onClick={() => setMobileNavOpen(false)} aria-hidden="true" />

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            {mobileMenuButton}
            <div className="topbar-title">
              <ol className="breadcrumb" aria-label="Breadcrumb">
                <li>Veytrix ERP</li>
                <li>{activeMeta.group}</li>
              </ol>
              <h1>{activeMeta.label}</h1>
              <p>{activeMeta.subtitle}</p>
            </div>
          </div>
          <div className="topbar-actions">
            <LiveStatus health={health} />
            <button className="btn btn-secondary btn-sm" onClick={() => refreshCore()} aria-label="Refresh data">
              <RefreshCw size={14} aria-hidden="true" /> <span className="refresh-label">Refresh</span>
            </button>
            <span className="topbar-divider" aria-hidden="true" />
            <UserMenu user={currentUser} onLogout={handleLogout} logoutLabel="Switch Role / Sign Out" />
          </div>
        </header>

        <main className="page-content">
          {currentKey === 'dashboard' ? (
            <DashboardPage
              currentUser={currentUser}
              summary={summary}
              tariffs={tariffs}
              filters={dashFilters}
              onFiltersChange={setDashFilters}
              liveJobEvent={liveJobEvent}
              onNavigate={setActivePage}
              onOpenWorkflow={() => setShowWorkflowWizard(true)}
              onOpenInvoice={(id) => setInvoiceModalBillId(id)}
              onRefresh={() => refreshCore()}
              onToast={showToast}
            />
          ) : null}

          {currentKey === 'customers' ? (
            <CustomersPage
              onRefreshDashboard={() => refreshCore()}
              onToast={showToast}
              onOpenInvoice={(id) => setInvoiceModalBillId(id)}
              onOpenReceipt={(id) => setReceiptModalPaymentId(id)}
              onQuickPay={handlePayFromCustomer}
            />
          ) : null}

          {currentKey === 'connections' ? (
            <ConnectionsPage
              tariffs={tariffs}
              onRefreshDashboard={() => refreshCore()}
              onToast={showToast}
            />
          ) : null}

          {currentKey === 'meters' ? (
            <MetersReadingsPage
              onRefreshDashboard={() => refreshCore()}
              onToast={showToast}
              onOpenInvoice={(id) => setInvoiceModalBillId(id)}
            />
          ) : null}

          {currentKey === 'smart_meters' ? (
            <SmartMetersPage
              currentUser={currentUser}
              onToast={showToast}
              onRefreshDashboard={() => refreshCore()}
            />
          ) : null}

          {currentKey === 'anomalies' ? (
            <AnomaliesPage
              currentUser={currentUser}
              onToast={showToast}
              onRefreshDashboard={() => refreshCore()}
            />
          ) : null}

          {currentKey === 'field_ops' ? (
            <FieldOpsPage
              currentUser={currentUser}
              onToast={showToast}
              onRefreshDashboard={() => refreshCore()}
            />
          ) : null}

          {currentKey === 'billing' ? (
            <BillingTariffsPage
              currentUser={currentUser}
              tariffs={tariffs}
              liveJobEvent={liveJobEvent}
              onTariffsUpdated={() => refreshCore()}
              onRefreshDashboard={() => refreshCore()}
              onToast={showToast}
              onOpenInvoice={(id) => setInvoiceModalBillId(id)}
              onRecordPayment={handlePayFromBill}
            />
          ) : null}

          {currentKey === 'payments' ? (
            <PaymentsPage
              currentUser={currentUser}
              prefillPayment={prefillPayment}
              onClearPrefill={() => setPrefillPayment(null)}
              onRefreshDashboard={() => refreshCore()}
              onToast={showToast}
              onOpenReceipt={(id) => setReceiptModalPaymentId(id)}
            />
          ) : null}

          {currentKey === 'audit' ? <AuditLogsPage onToast={showToast} /> : null}

          {currentKey === 'users' ? <UsersRbacPage onToast={showToast} /> : null}

          {currentKey === 'sap_isu' ? <SapIsuPage currentUser={currentUser} onToast={showToast} /> : null}

          {currentKey === 'system' ? <SystemSettingsPage currentUser={currentUser} onToast={showToast} /> : null}
        </main>
      </div>

      {invoiceModalBillId ? (
        <PrintableInvoiceModal
          billId={invoiceModalBillId}
          onClose={() => setInvoiceModalBillId(null)}
          onRecordPayment={
            ['admin', 'billing_officer', 'cashier'].includes(currentUser.role)
              ? handlePayFromBill
              : null
          }
        />
      ) : null}

      {receiptModalPaymentId ? (
        <PrintableReceiptModal
          paymentId={receiptModalPaymentId}
          onClose={() => setReceiptModalPaymentId(null)}
        />
      ) : null}

      {showWorkflowWizard ? (
        <WorkflowWizardModal
          tariffs={tariffs}
          onClose={() => setShowWorkflowWizard(false)}
          onCompleted={() => refreshCore()}
          onOpenInvoice={(id) => {
            setShowWorkflowWizard(false);
            setInvoiceModalBillId(id);
          }}
          onOpenReceipt={(id) => {
            setShowWorkflowWizard(false);
            setReceiptModalPaymentId(id);
          }}
        />
      ) : null}

      {toastMsg ? <Toast message={toastMsg} onDismiss={() => setToastMsg('')} /> : null}
    </div>
  );
}
