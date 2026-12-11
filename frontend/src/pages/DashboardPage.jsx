import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Bolt,
  CheckCircle2,
  DollarSign,
  FileText,
  Gauge,
  ShieldAlert,
  Wrench,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import { StatusBadge } from '../components/StatusBadge';
import { formatCurrency, formatKwh, formatNumber } from '../utils';

export function DashboardPage({
  currentUser,
  summary,
  tariffs,
  filters,
  onFiltersChange,
  liveJobEvent,
  onNavigate,
  onOpenWorkflow,
  onOpenInvoice,
  onRefresh,
  onToast,
}) {
  const canGenerateBills = ['admin', 'billing_officer'].includes(currentUser.role);
  const [unbilledReadings, setUnbilledReadings] = useState([]);
  const [overdueBills, setOverdueBills] = useState([]);
  const [busyReadingId, setBusyReadingId] = useState(null);

  const loadQueues = () => {
    api
      .listReadings({ is_billed: false, page: 1, page_size: 6 })
      .then((res) => setUnbilledReadings(res.items || []))
      .catch(() => {});
    api
      .listBills({ status: 'overdue', page: 1, page_size: 6 })
      .then((res) => setOverdueBills(res.items || []))
      .catch(() => {});
  };

  useEffect(() => {
    loadQueues();
  }, [summary]);

  const handleQuickGenerateBill = async (readingId) => {
    setBusyReadingId(readingId);
    try {
      const bill = await api.generateBill({ meter_reading_id: readingId });
      onToast(`Generated invoice ${bill.invoice_number} (${formatCurrency(bill.total_amount)})`);
      onRefresh();
      loadQueues();
    } catch (err) {
      onToast(err.message);
    } finally {
      setBusyReadingId(null);
    }
  };

  if (!summary) {
    return (
      <div className="loading-state" role="status">
        <span className="spinner" aria-hidden="true" /> Loading utility operations overview...
      </div>
    );
  }

  const maxPeriodBilled = Math.max(
    1,
    ...(summary.recent_billing_periods || []).map((p) => Number(p.billed_amount || 0))
  );

  return (
    <>
      <div className="workflow-banner">
        <div>
          <div className="workflow-banner-title">
            <Zap size={18} aria-hidden="true" />
            Veytrix 2.0 — Intelligent Electricity Distribution Operations
          </div>
          <div className="workflow-steps-pills">
            <span className="wf-pill">RBAC & Audit Trails</span>
            <span className="wf-pill">Smart Telemetry & IoT</span>
            <span className="wf-pill">ML Isolation Forest</span>
            <span className="wf-pill">Field Work Orders</span>
            <span className="wf-pill">TOU & Demand Billing</span>
            <span className="wf-pill">Async SSE Jobs</span>
          </div>
        </div>
        {canGenerateBills ? (
          <button className="btn btn-amber" onClick={onOpenWorkflow}>
            Launch Guided Workflow <ArrowRight size={15} />
          </button>
        ) : null}
      </div>

      {liveJobEvent ? (
        <div className="alert alert-info alert-bar" role="status">
          <div>
            <strong>Live Billing Job {liveJobEvent.job_code}:</strong> Status{' '}
            <span className="mono">{liveJobEvent.status}</span> · Processed{' '}
            <strong>{liveJobEvent.processed_items}</strong> / {liveJobEvent.total_items} (
            {liveJobEvent.succeeded_items} succeeded, {liveJobEvent.failed_items} failed)
          </div>
          <button className="btn btn-secondary btn-sm" onClick={() => onNavigate('billing')}>
            View Jobs
          </button>
        </div>
      ) : null}

      <div className="toolbar">
        <div className="toolbar-left">
          <select
            value={filters.feeder_zone}
            onChange={(e) => onFiltersChange({ ...filters, feeder_zone: e.target.value })}
          >
            <option value="">All Geographical / Feeder Zones</option>
            {(summary.feeder_zones || []).map((z) => (
              <option key={z} value={z}>{z}</option>
            ))}
          </select>

          <select
            value={filters.connection_type}
            onChange={(e) => onFiltersChange({ ...filters, connection_type: e.target.value })}
          >
            <option value="">All Customer Categories</option>
            <option value="residential">Residential</option>
            <option value="commercial">Commercial</option>
            <option value="industrial">Industrial</option>
          </select>

          <select
            value={filters.tariff_plan_id}
            onChange={(e) => onFiltersChange({ ...filters, tariff_plan_id: e.target.value })}
          >
            <option value="">All Tariff Plans</option>
            {tariffs.map((t) => (
              <option key={t.id} value={t.id}>
                {t.code} v{t.version} — {t.name}
              </option>
            ))}
          </select>

          <input
            className="input-period"
            placeholder="Period YYYY-MM"
            value={filters.billing_period}
            onChange={(e) => onFiltersChange({ ...filters, billing_period: e.target.value })}
          />
        </div>
        {(filters.feeder_zone || filters.connection_type || filters.tariff_plan_id || filters.billing_period) ? (
          <button
            className="btn btn-secondary btn-sm"
            onClick={() =>
              onFiltersChange({
                feeder_zone: '',
                connection_type: '',
                tariff_plan_id: '',
                billing_period: '',
              })
            }
          >
            Clear Filters
          </button>
        ) : null}
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-header">
            <span>Active Connections</span>
            <div className="kpi-icon success" aria-hidden="true">
              <Bolt size={16} />
            </div>
          </div>
          <div className="kpi-value">{formatNumber(summary.active_connections)}</div>
          <div className="kpi-sub">
            {formatNumber(summary.total_connections)} total · {formatNumber(summary.disconnected_connections)} disconnected
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-header">
            <span>Consumption & Meters</span>
            <div className="kpi-icon violet" aria-hidden="true">
              <Gauge size={16} />
            </div>
          </div>
          <div className="kpi-value">{formatKwh(summary.total_consumption_kwh)}</div>
          <div className="kpi-sub">
            {summary.unbilled_readings_count} unbilled reads · {summary.faulty_meters} faulty meters
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-header">
            <span>Revenue & Collection</span>
            <div className="kpi-icon success" aria-hidden="true">
              <DollarSign size={16} />
            </div>
          </div>
          <div className="kpi-value">{formatCurrency(summary.total_collected_amount)}</div>
          <div className="kpi-sub">
            of {formatCurrency(summary.total_billed_amount)} billed ({Number(summary.collection_rate_percent).toFixed(1)}% efficiency)
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-header">
            <span>Receivables & Overdue</span>
            <div className="kpi-icon danger" aria-hidden="true">
              <AlertTriangle size={16} />
            </div>
          </div>
          <div className="kpi-value" style={{ color: Number(summary.total_outstanding_balance) > 0 ? 'var(--rose)' : 'var(--emerald)' }}>
            {formatCurrency(summary.total_outstanding_balance)}
          </div>
          <div className="kpi-sub">
            {summary.overdue_bills_count} overdue ({formatCurrency(summary.overdue_amount)})
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-header">
            <span>Anomalies & Field Ops</span>
            <div className="kpi-icon warning" aria-hidden="true">
              <ShieldAlert size={16} />
            </div>
          </div>
          <div className="kpi-value">
            {summary.open_anomaly_alerts} / {summary.pending_work_orders}
          </div>
          <div className="kpi-sub kpi-links">
            <button
              type="button"
              className="btn-link"
              onClick={() => onNavigate('anomalies')}
            >
              {summary.open_anomaly_alerts} AI alerts
            </button>
            <span aria-hidden="true">·</span>
            <button
              type="button"
              className="btn-link"
              onClick={() => onNavigate('field_ops')}
            >
              <Wrench size={11} /> {summary.pending_work_orders} work orders
            </button>
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Supply & Revenue by Connection Segment</h3>
              <p className="card-subtitle">Filtered by current operational selection</p>
            </div>
            <button className="btn btn-secondary btn-sm" onClick={() => onNavigate('connections')}>
              Connections
            </button>
          </div>
          <div className="card-body">
            <div className="metric-list">
              {(summary.by_connection_type || []).map((row) => {
                const billed = Number(row.billed_amount || 0);
                const collected = Number(row.collected_amount || 0);
                const pct = billed > 0 ? Math.min(100, Math.round((collected / billed) * 100)) : 0;
                return (
                  <div key={row.connection_type}>
                    <div className="metric-row-head">
                      <div className="hstack">
                        <StatusBadge value={row.connection_type} />
                        <span className="text-secondary">
                          {row.connections_count} connections · {formatKwh(row.consumption_kwh)}
                        </span>
                      </div>
                      <span className="num fw-700">
                        {formatCurrency(billed)}
                      </span>
                    </div>
                    <div className="progress progress-lg">
                      <div
                        className={`progress-bar ${
                          row.connection_type === 'industrial'
                            ? 'violet'
                            : row.connection_type === 'commercial'
                            ? 'warning'
                            : ''
                        }`}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                    <div className="cell-sub">
                      {pct}% collected ({formatCurrency(collected)})
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Monthly Billing & Collection Trend</h3>
              <p className="card-subtitle">Billed vs. collected revenue across recent periods</p>
            </div>
            <button className="btn btn-secondary btn-sm" onClick={() => onNavigate('billing')}>
              Open Billing
            </button>
          </div>
          <div className="card-body">
            {(summary.recent_billing_periods || []).length === 0 ? (
              <p className="text-muted">No billing period data matching filters.</p>
            ) : (
              <div className="metric-list">
                <div className="chart-legend" aria-hidden="true">
                  <span><i className="progress-bar" /> Billed</span>
                  <span><i className="progress-bar success" /> Collected</span>
                </div>
                {summary.recent_billing_periods.map((p) => {
                  const billedPct = Math.round((p.billed_amount / maxPeriodBilled) * 100);
                  const collPct = Math.round((p.collected_amount / maxPeriodBilled) * 100);
                  return (
                    <div key={p.billing_period}>
                      <div className="metric-row-head">
                        <span className="mono fw-700">{p.billing_period}</span>
                        <span className="text-secondary">
                          {formatKwh(p.consumption_kwh)} · Billed <strong>{formatCurrency(p.billed_amount)}</strong> / Paid{' '}
                          <strong className="text-success">{formatCurrency(p.collected_amount)}</strong>
                        </span>
                      </div>
                      <div className="metric-bars">
                        <div className="progress">
                          <div className="progress-bar" style={{ width: `${billedPct}%` }} />
                        </div>
                        <div className="progress">
                          <div className="progress-bar success" style={{ width: `${collPct}%` }} />
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Unbilled Meter Readings Queue</h3>
              <p className="card-subtitle">Ready for monthly or async batch invoice generation</p>
            </div>
            <button className="btn btn-primary btn-sm" onClick={() => onNavigate('meters')}>
              All Readings
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Customer</th>
                  <th>Period</th>
                  <th>Consumption</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {unbilledReadings.length === 0 ? (
                  <tr>
                    <td className="table-empty" colSpan={4}>
                      <CheckCircle2 size={15} aria-hidden="true" />
                      All meter readings have been billed!
                    </td>
                  </tr>
                ) : (
                  unbilledReadings.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <div className="fw-600">{r.customer_name}</div>
                        <div className="mono cell-sub">
                          {r.connection_account_number} · {r.meter_serial}
                        </div>
                      </td>
                      <td className="mono">{r.billing_period}</td>
                      <td className="num fw-600">{formatKwh(r.consumption_kwh)}</td>
                      <td className="text-right">
                        {canGenerateBills ? (
                          <button
                            className="btn btn-emerald btn-sm"
                            disabled={busyReadingId === r.id}
                            onClick={() => handleQuickGenerateBill(r.id)}
                          >
                            {busyReadingId === r.id ? 'Generating...' : 'Generate Bill'}
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Overdue Accounts & Collections</h3>
              <p className="card-subtitle">Invoices past due date</p>
            </div>
            <button className="btn btn-secondary btn-sm" onClick={() => onNavigate('payments')}>
              Payments
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Invoice</th>
                  <th>Customer</th>
                  <th>Balance Due</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {overdueBills.length === 0 ? (
                  <tr>
                    <td className="table-empty" colSpan={4}>
                      No overdue invoices!
                    </td>
                  </tr>
                ) : (
                  overdueBills.map((b) => (
                    <tr key={b.id}>
                      <td>
                        <div className="mono fw-600">{b.invoice_number}</div>
                        <div className="cell-sub text-danger">Period {b.billing_period}</div>
                      </td>
                      <td>
                        <div className="fw-600">{b.customer_name}</div>
                        <div className="mono cell-sub">
                          {b.connection_account_number}
                        </div>
                      </td>
                      <td className="num fw-700 text-danger">
                        {formatCurrency(b.balance_due)}
                      </td>
                      <td className="text-right">
                        <button className="btn btn-secondary btn-sm" onClick={() => onOpenInvoice(b.id)}>
                          <FileText size={13} /> View
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </>
  );
}
