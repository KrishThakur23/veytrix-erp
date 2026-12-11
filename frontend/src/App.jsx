import { useEffect, useRef, useState } from 'react';
import {
  Activity,
  Bolt,
  BrainCircuit,
  CreditCard,
  FileSpreadsheet,
  Gauge,
  LayoutDashboard,
  LogOut,
  Radio,
  RefreshCw,
  Shield,
  ShieldCheck,
  Users,
  Wrench,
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
import { UsersRbacPage } from './pages/UsersRbacPage';

const NAV_ITEMS = [
  {
    key: 'dashboard',
    label: 'Operations Overview',
    subtitle: 'Zone-filtered grid KPIs, revenue efficiency, anomalies, and live SSE alerts',
    icon: LayoutDashboard,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'customers',
    label: 'Customers',
    subtitle: 'Customer directory, account balances, and 360° audit trails',
    icon: Users,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'connections',
    label: 'Connections',
    subtitle: 'Supply provisioning, disconnections, reconnections, and lifecycle history',
    icon: Bolt,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'meters',
    label: 'Meters & Readings',
    subtitle: 'Meter hardware, replacements, monthly readings, and kWh calculation',
    icon: Gauge,
    roles: ['admin', 'billing_officer', 'field_technician', 'cashier', 'auditor'],
  },
  {
    key: 'smart_meters',
    label: 'Smart Meters & IoT',
    subtitle: 'Timestamped telemetry ingestion, simulator, hourly/daily charts, missing reads',
    icon: Radio,
    roles: ['admin', 'billing_officer', 'field_technician', 'auditor'],
  },
  {
    key: 'anomalies',
    label: 'ML Anomaly Detection',
    subtitle: 'Isolation Forest & baseline monitoring for suspicious consumption drops/spikes',
    icon: BrainCircuit,
    roles: ['admin', 'billing_officer', 'field_technician', 'auditor'],
  },
  {
    key: 'field_ops',
    label: 'Field Operations',
    subtitle: 'Work orders, technician assignments, inspection notes, and photo evidence',
    icon: Wrench,
    roles: ['admin', 'billing_officer', 'field_technician', 'auditor'],
  },
  {
    key: 'billing',
    label: 'Billing & Tariffs',
    subtitle: 'Async billing jobs, TOU/demand/subsidy tariffs, versioning, and adjustments',
    icon: FileSpreadsheet,
    roles: ['admin', 'billing_officer', 'cashier', 'auditor'],
  },
  {
    key: 'payments',
    label: 'Payments & Reconciliation',
    subtitle: 'Idempotent receipts, FIFO settlement, reversals/refunds, and cash reconciliation',
    icon: CreditCard,
    roles: ['admin', 'billing_officer', 'cashier', 'auditor'],
  },
  {
    key: 'audit',
    label: 'Audit Trail',
    subtitle: 'Immutable log of every system operation, actor, role, and state diff',
    icon: Shield,
    roles: ['admin', 'auditor', 'billing_officer'],
  },
  {
    key: 'users',
    label: 'Users & RBAC',
    subtitle: 'Manage employee roles, permissions, and customer portal accounts',
    icon: ShieldCheck,
    roles: ['admin'],
  },
];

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
    return <div style={{ padding: 40, textAlign: 'center' }}>Checking Veytrix session...</div>;
  }

  if (!currentUser) {
    return <LoginScreen onLoggedIn={(user) => setCurrentUser(user)} />;
  }

  if (currentUser.role === 'customer') {
    return (
      <div className="app-shell">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-icon"><Zap size={20} /></div>
            <div>
              <div className="brand-title">Veytrix Portal</div>
              <div className="brand-sub">Customer Self-Service</div>
            </div>
          </div>
          <div style={{ padding: '8px 10px', fontSize: 12.5, color: '#cbd5e1', flex: 1 }}>
            <div style={{ fontWeight: 700, color: '#ffffff' }}>{currentUser.full_name}</div>
            <div style={{ fontSize: 11.5, color: '#94a3b8', marginTop: 2 }}>{currentUser.email}</div>
            <div style={{ marginTop: 8 }}><StatusBadge value="customer" /></div>
          </div>
          <div className="sidebar-footer">
            <button className="btn btn-secondary btn-sm" onClick={handleLogout}>
              <LogOut size={14} /> Switch Role / Sign Out
            </button>
          </div>
        </aside>

        <div className="main-area">
          <header className="topbar">
            <div className="topbar-title">
              <h1>My Electricity Account</h1>
              <p>View smart consumption, download bills, pay online, and submit service requests</p>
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
        {toastMsg ? <div className="toast">{toastMsg}</div> : null}
      </div>
    );
  }

  const allowedNav = NAV_ITEMS.filter((item) => item.roles.includes(currentUser.role));
  const activeMeta = allowedNav.find((n) => n.key === activePage) || allowedNav[0];
  const currentKey = activeMeta.key;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-icon"><Zap size={20} /></div>
          <div>
            <div className="brand-title">Veytrix ERP 2.0</div>
            <div className="brand-sub">Intelligent Grid Platform</div>
          </div>
        </div>

        <div className="nav-section-label">Utility Modules</div>
        <nav className="nav-list" style={{ overflowY: 'auto' }}>
          {allowedNav.map((item) => {
            const Icon = item.icon;
            const badge =
              item.key === 'anomalies' && summary?.open_anomaly_alerts > 0
                ? summary.open_anomaly_alerts
                : item.key === 'field_ops' && summary?.pending_work_orders > 0
                ? summary.pending_work_orders
                : item.key === 'meters' && summary?.unbilled_readings_count > 0
                ? summary.unbilled_readings_count
                : null;
            return (
              <button
                key={item.key}
                className={`nav-item ${currentKey === item.key ? 'active' : ''}`}
                onClick={() => setActivePage(item.key)}
              >
                <span className="nav-item-left">
                  <Icon size={16} />
                  {item.label}
                </span>
                {badge ? <span className="nav-pill">{badge}</span> : null}
              </button>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          {['admin', 'billing_officer'].includes(currentUser.role) ? (
            <button
              className="btn btn-amber"
              style={{ width: '100%' }}
              onClick={() => setShowWorkflowWizard(true)}
            >
              <Activity size={15} /> Guided Billing Flow
            </button>
          ) : null}

          <div style={{ padding: '6px 8px', background: 'rgba(255,255,255,0.06)', borderRadius: 8 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: '#ffffff' }}>{currentUser.full_name}</div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 }}>
              <StatusBadge value={currentUser.role} />
              <button
                className="btn btn-ghost btn-sm"
                style={{ color: '#cbd5e1', padding: '2px 6px' }}
                onClick={handleLogout}
                title="Switch Role / Sign Out"
              >
                <LogOut size={13} /> Switch
              </button>
            </div>
          </div>

          <div className="system-status">
            <span className={`status-dot ${health.status === 'ok' ? '' : 'offline'}`} />
            <span>
              API {health.status === 'ok' ? 'Online' : 'Offline'} ·{' '}
              <strong style={{ color: '#e2e8f0' }}>{health.database_dialect}</strong>
            </span>
          </div>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-title">
            <h1>{activeMeta.label}</h1>
            <p>{activeMeta.subtitle}</p>
          </div>
          <div className="topbar-actions">
            <button className="btn btn-secondary btn-sm" onClick={() => refreshCore()}>
              <RefreshCw size={14} /> Refresh
            </button>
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

      {toastMsg ? <div className="toast">{toastMsg}</div> : null}
    </div>
  );
}
