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
    return <p>Loading utility operations overview...</p>;
  }

  const maxPeriodBilled = Math.max(
    1,
    ...(summary.recent_billing_periods || []).map((p) => Number(p.billed_amount || 0))
  );

  return (
    <>
      <div className="workflow-banner">
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 16, fontWeight: 700 }}>
            <Zap size={18} color="#fbbf24" />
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
        <div className="alert alert-info" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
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
            style={{ width: 145 }}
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
            <div className="kpi-icon" style={{ background: 'var(--emerald-soft)', color: 'var(--emerald)' }}>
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
            <div className="kpi-icon" style={{ background: 'var(--violet-soft)', color: 'var(--violet)' }}>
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
            <div className="kpi-icon" style={{ background: 'var(--emerald-soft)', color: 'var(--emerald)' }}>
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
            <div className="kpi-icon" style={{ background: 'var(--rose-soft)', color: 'var(--rose)' }}>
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
            <div className="kpi-icon" style={{ background: 'var(--amber-soft)', color: 'var(--amber)' }}>
              <ShieldAlert size={16} />
            </div>
          </div>
          <div className="kpi-value">
            {summary.open_anomaly_alerts} / {summary.pending_work_orders}
          </div>
          <div className="kpi-sub" style={{ display: 'flex', gap: 10 }}>
            <button
              className="btn btn-ghost btn-sm"
              style={{ padding: 0 }}
              onClick={() => onNavigate('anomalies')}
            >
              {summary.open_anomaly_alerts} AI alerts
            </button>
            <span>·</span>
            <button
              className="btn btn-ghost btn-sm"
              style={{ padding: 0 }}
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
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              {(summary.by_connection_type || []).map((row) => {
                const billed = Number(row.billed_amount || 0);
                const collected = Number(row.collected_amount || 0);
                const pct = billed > 0 ? Math.min(100, Math.round((collected / billed) * 100)) : 0;
                return (
                  <div key={row.connection_type}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <StatusBadge value={row.connection_type} />
                        <span style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
                          {row.connections_count} connections · {formatKwh(row.consumption_kwh)}
                        </span>
                      </div>
                      <span className="num" style={{ fontWeight: 700, fontSize: 13 }}>
                        {formatCurrency(billed)}
                      </span>
                    </div>
                    <div style={{ height: 8, background: 'var(--slate-soft)', borderRadius: 999, overflow: 'hidden' }}>
                      <div
                        style={{
                          height: '100%',
                          width: `${pct}%`,
                          background:
                            row.connection_type === 'industrial'
                              ? 'var(--violet)'
                              : row.connection_type === 'commercial'
                              ? 'var(--amber)'
                              : 'var(--accent)',
                        }}
                      />
                    </div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 4 }}>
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
              <p style={{ color: 'var(--text-muted)' }}>No billing period data matching filters.</p>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                {summary.recent_billing_periods.map((p) => {
                  const billedPct = Math.round((p.billed_amount / maxPeriodBilled) * 100);
                  const collPct = Math.round((p.collected_amount / maxPeriodBilled) * 100);
                  return (
                    <div key={p.billing_period}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, marginBottom: 4 }}>
                        <span className="mono" style={{ fontWeight: 700 }}>{p.billing_period}</span>
                        <span style={{ color: 'var(--text-secondary)' }}>
                          {formatKwh(p.consumption_kwh)} · Billed <strong>{formatCurrency(p.billed_amount)}</strong> / Paid{' '}
                          <strong style={{ color: 'var(--emerald)' }}>{formatCurrency(p.collected_amount)}</strong>
                        </span>
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                        <div style={{ height: 7, background: '#e2e8f0', borderRadius: 4, overflow: 'hidden' }}>
                          <div style={{ width: `${billedPct}%`, height: '100%', background: 'var(--accent)' }} />
                        </div>
                        <div style={{ height: 7, background: '#e2e8f0', borderRadius: 4, overflow: 'hidden' }}>
                          <div style={{ width: `${collPct}%`, height: '100%', background: 'var(--emerald)' }} />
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
                    <td colSpan={4} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                      <CheckCircle2 size={15} style={{ verticalAlign: 'middle', marginRight: 6 }} />
                      All meter readings have been billed!
                    </td>
                  </tr>
                ) : (
                  unbilledReadings.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{r.customer_name}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {r.connection_account_number} · {r.meter_serial}
                        </div>
                      </td>
                      <td className="mono">{r.billing_period}</td>
                      <td className="num" style={{ fontWeight: 600 }}>{formatKwh(r.consumption_kwh)}</td>
                      <td style={{ textAlign: 'right' }}>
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
                    <td colSpan={4} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                      No overdue invoices!
                    </td>
                  </tr>
                ) : (
                  overdueBills.map((b) => (
                    <tr key={b.id}>
                      <td>
                        <div className="mono" style={{ fontWeight: 600 }}>{b.invoice_number}</div>
                        <div style={{ fontSize: 11.5, color: 'var(--rose)' }}>Period {b.billing_period}</div>
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{b.customer_name}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {b.connection_account_number}
                        </div>
                      </td>
                      <td className="num" style={{ fontWeight: 700, color: 'var(--rose)' }}>
                        {formatCurrency(b.balance_due)}
                      </td>
                      <td style={{ textAlign: 'right' }}>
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
