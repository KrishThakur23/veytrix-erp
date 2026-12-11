import { useEffect, useState } from 'react';
import {
  AlertCircle,
  Cpu,
  CreditCard,
  FileText,
  GitBranch,
  Play,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Trash2,
} from 'lucide-react';
import { api } from '../api';
import { Modal } from '../components/Modal';
import { Pagination } from '../components/Pagination';
import { StatusBadge } from '../components/StatusBadge';
import { currentBillingPeriod, formatCurrency, formatDate, formatDateTime, formatKwh, labelize, todayISO } from '../utils';

export function BillingTariffsPage({
  currentUser,
  tariffs,
  liveJobEvent,
  onTariffsUpdated,
  onRefreshDashboard,
  onToast,
  onOpenInvoice,
  onRecordPayment,
}) {
  const canBill = ['admin', 'billing_officer'].includes(currentUser.role);
  const canPay = ['admin', 'billing_officer', 'cashier'].includes(currentUser.role);

  const [tab, setTab] = useState('bills');
  const [billsData, setBillsData] = useState({ items: [], total: 0, page: 1, page_size: 15, total_pages: 1 });
  const [jobs, setJobs] = useState([]);
  const [q, setQ] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [periodFilter, setPeriodFilter] = useState('');
  const [page, setPage] = useState(1);

  const [showCycleModal, setShowCycleModal] = useState(false);
  const [cyclePeriod, setCyclePeriod] = useState(currentBillingPeriod());
  const [cycleBusy, setCycleBusy] = useState(false);

  const [adjustBill, setAdjustBill] = useState(null);
  const [adjForm, setAdjForm] = useState({ adjustment_type: 'credit_note', amount: '10.00', reason: '' });

  const [versionBaseTariff, setVersionBaseTariff] = useState(null);
  const [verForm, setVerForm] = useState({
    fixed_monthly_charge: '',
    seasonal_multiplier: '1.000',
    subsidy_percent: '0.00',
    demand_charge_per_kw: '0.00',
  });

  const [showTariffModal, setShowTariffModal] = useState(false);
  const [tariffError, setTariffError] = useState('');
  const [tariffSaving, setTariffSaving] = useState(false);
  const [tariffForm, setTariffForm] = useState({
    code: '',
    name: '',
    connection_type: 'residential',
    billing_model: 'tiered',
    fixed_monthly_charge: '15.00',
    fuel_adjustment_per_kwh: '0.0150',
    peak_rate_per_kwh: '0.2800',
    off_peak_rate_per_kwh: '0.1100',
    demand_charge_per_kw: '0.00',
    seasonal_multiplier: '1.000',
    subsidy_percent: '0.00',
    tax_rate_percent: '8.00',
    reconnection_fee: '35.00',
    description: '',
    slabs: [
      { tier_order: 1, min_kwh: '0', max_kwh: '150', rate_per_kwh: '0.1300' },
      { tier_order: 2, min_kwh: '150', max_kwh: '', rate_per_kwh: '0.2100' },
    ],
  });

  const loadBills = (targetPage = page) => {
    api
      .listBills({
        q,
        status: statusFilter,
        billing_period: periodFilter,
        page: targetPage,
        page_size: 15,
      })
      .then((res) => setBillsData(res))
      .catch((err) => onToast(err.message));
  };

  const loadJobs = () => {
    api.listJobs().then((res) => setJobs(res)).catch(() => {});
  };

  useEffect(() => {
    const t = setTimeout(() => loadBills(1), 200);
    setPage(1);
    return () => clearTimeout(t);
  }, [q, statusFilter, periodFilter]);

  useEffect(() => {
    loadJobs();
  }, [liveJobEvent]);

  const handleStartAsyncCycle = async (e) => {
    e.preventDefault();
    setCycleBusy(true);
    try {
      const job = await api.startAsyncBillingJob({
        billing_period: cyclePeriod,
        issue_date: todayISO(),
        due_days: 15,
      });
      setShowCycleModal(false);
      setTab('jobs');
      onToast(`Async billing job ${job.job_code} queued for ${cyclePeriod}`);
      loadJobs();
      setTimeout(() => {
        loadJobs();
        loadBills(1);
        onRefreshDashboard();
      }, 600);
    } catch (err) {
      onToast(err.message);
    } finally {
      setCycleBusy(false);
    }
  };

  const handleEstimatedBilling = async () => {
    try {
      const period = periodFilter || currentBillingPeriod();
      const res = await api.generateEstimatedBills({ billing_period: period });
      onToast(`Generated ${res.length} estimated invoice(s) for ${period}`);
      loadBills(1);
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleMarkOverdue = async () => {
    try {
      const res = await api.markOverdue();
      onToast(`Overdue sweep complete: ${res.marked_overdue_count} invoices marked overdue`);
      loadBills(page);
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleVoidBill = async (bill) => {
    try {
      await api.voidBill(bill.id);
      onToast(`Invoice ${bill.invoice_number} voided and meter reading unlocked`);
      loadBills(page);
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleApplyAdjustment = async (e) => {
    e.preventDefault();
    if (!adjustBill) return;
    try {
      const updated = await api.adjustBill(adjustBill.id, adjForm);
      setAdjustBill(null);
      onToast(`Adjusted ${updated.invoice_number}: new total ${formatCurrency(updated.total_amount)}`);
      loadBills(page);
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handlePublishVersion = async (e) => {
    e.preventDefault();
    if (!versionBaseTariff) return;
    try {
      const created = await api.createTariffVersion(versionBaseTariff.id, verForm);
      setVersionBaseTariff(null);
      onToast(`Published ${created.code} v${created.version}`);
      onTariffsUpdated();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleCreateTariff = async (e) => {
    e.preventDefault();
    setTariffError('');
    setTariffSaving(true);
    try {
      const payload = {
        ...tariffForm,
        peak_rate_per_kwh:
          tariffForm.billing_model === 'time_of_use' ? tariffForm.peak_rate_per_kwh : null,
        off_peak_rate_per_kwh:
          tariffForm.billing_model === 'time_of_use' ? tariffForm.off_peak_rate_per_kwh : null,
        slabs: tariffForm.slabs.map((s, idx) => ({
          tier_order: idx + 1,
          min_kwh: s.min_kwh,
          max_kwh: s.max_kwh === '' ? null : s.max_kwh,
          rate_per_kwh: s.rate_per_kwh,
        })),
      };
      const created = await api.createTariff(payload);
      setShowTariffModal(false);
      onToast(`Tariff plan ${created.code} v${created.version} created`);
      onTariffsUpdated();
    } catch (err) {
      setTariffError(err.message);
    } finally {
      setTariffSaving(false);
    }
  };

  return (
    <>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14, flexWrap: 'wrap', gap: 12 }}>
        <div className="tabs" style={{ marginBottom: 0 }}>
          <button className={`tab-btn ${tab === 'bills' ? 'active' : ''}`} onClick={() => setTab('bills')}>
            Monthly Bills ({billsData.total})
          </button>
          <button className={`tab-btn ${tab === 'jobs' ? 'active' : ''}`} onClick={() => setTab('jobs')}>
            Async Billing Jobs ({jobs.length})
          </button>
          <button className={`tab-btn ${tab === 'tariffs' ? 'active' : ''}`} onClick={() => setTab('tariffs')}>
            Tariff Plans & Versions ({tariffs.length})
          </button>
        </div>

        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {tab === 'bills' && canBill ? (
            <>
              <button className="btn btn-secondary" onClick={handleEstimatedBilling}>
                Estimate Missing Reads
              </button>
              <button className="btn btn-secondary" onClick={handleMarkOverdue}>
                <AlertCircle size={15} /> Assess Overdue
              </button>
              <button className="btn btn-primary" onClick={() => setShowCycleModal(true)}>
                <Play size={15} /> Run Async Billing Job
              </button>
            </>
          ) : null}
          {tab === 'tariffs' && canBill ? (
            <button
              className="btn btn-primary"
              onClick={() => {
                setTariffError('');
                setShowTariffModal(true);
              }}
            >
              <Plus size={15} /> New Tariff Plan
            </button>
          ) : null}
        </div>
      </div>

      {tab === 'bills' ? (
        <>
          <div className="toolbar">
            <div className="toolbar-left">
              <div className="search-box">
                <Search size={15} />
                <input
                  placeholder="Search invoice #, customer, account #..."
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                />
              </div>
              <input
                style={{ width: 140 }}
                placeholder="Period YYYY-MM"
                value={periodFilter}
                onChange={(e) => setPeriodFilter(e.target.value)}
              />
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">All Invoice Statuses</option>
                <option value="unpaid">Unpaid</option>
                <option value="partially_paid">Partially Paid</option>
                <option value="overdue">Overdue</option>
                <option value="paid">Paid</option>
                <option value="void">Void</option>
              </select>
            </div>
          </div>

          <div className="card">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Invoice #</th>
                    <th>Customer & Connection</th>
                    <th>Period</th>
                    <th style={{ textAlign: 'right' }}>Consumption</th>
                    <th style={{ textAlign: 'right' }}>Total Billed</th>
                    <th style={{ textAlign: 'right' }}>Balance Due</th>
                    <th>Due Date</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {billsData.items.map((b) => (
                    <tr key={b.id}>
                      <td>
                        <div className="mono" style={{ fontWeight: 700 }}>{b.invoice_number}</div>
                        <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {b.tariff_name} {b.is_estimated ? '· [EST]' : ''}
                        </div>
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{b.customer_name}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {b.connection_account_number}
                        </div>
                      </td>
                      <td className="mono">{b.billing_period}</td>
                      <td className="num" style={{ textAlign: 'right' }}>{formatKwh(b.consumption_kwh)}</td>
                      <td className="num" style={{ textAlign: 'right', fontWeight: 600 }}>
                        {formatCurrency(b.total_amount)}
                      </td>
                      <td
                        className="num"
                        style={{
                          textAlign: 'right',
                          fontWeight: 700,
                          color: Number(b.balance_due) > 0 ? 'var(--rose)' : 'var(--emerald)',
                        }}
                      >
                        {formatCurrency(b.balance_due)}
                      </td>
                      <td>{formatDate(b.due_date)}</td>
                      <td><StatusBadge value={b.status} /></td>
                      <td>
                        <div className="row-actions">
                          <button className="btn btn-secondary btn-sm" onClick={() => onOpenInvoice(b.id)}>
                            <FileText size={13} /> Invoice
                          </button>
                          {canBill && b.status !== 'void' ? (
                            <button
                              className="btn btn-secondary btn-sm"
                              onClick={() => {
                                setAdjForm({ adjustment_type: 'credit_note', amount: '10.00', reason: '' });
                                setAdjustBill(b);
                              }}
                              title="Credit / Debit Adjustment"
                            >
                              <SlidersHorizontal size={13} />
                            </button>
                          ) : null}
                          {canPay && Number(b.balance_due) > 0 && b.status !== 'void' ? (
                            <button className="btn btn-emerald btn-sm" onClick={() => onRecordPayment(b)}>
                              <CreditCard size={13} /> Pay
                            </button>
                          ) : null}
                          {canBill && Number(b.amount_paid) === 0 && b.status !== 'void' ? (
                            <button className="btn btn-ghost btn-sm" onClick={() => handleVoidBill(b)} title="Void invoice">
                              <Trash2 size={13} />
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination
              page={billsData.page}
              totalPages={billsData.total_pages}
              total={billsData.total}
              pageSize={billsData.page_size}
              onPageChange={(p) => {
                setPage(p);
                loadBills(p);
              }}
            />
          </div>
        </>
      ) : null}

      {tab === 'jobs' ? (
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Asynchronous Batch Billing Jobs (Celery / SSE)</h3>
              <p className="card-subtitle">Tracks large-scale billing progress and retries failed records safely</p>
            </div>
            <button className="btn btn-secondary btn-sm" onClick={loadJobs}>
              <RefreshCw size={13} /> Refresh Jobs
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Job Code</th>
                  <th>Period</th>
                  <th>Progress</th>
                  <th style={{ textAlign: 'right' }}>Total Billed</th>
                  <th>Status</th>
                  <th>Completed</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {jobs.length === 0 ? (
                  <tr>
                    <td colSpan={7} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                      No async billing jobs launched yet.
                    </td>
                  </tr>
                ) : (
                  jobs.map((j) => {
                    const pct = j.total_items > 0 ? Math.round((j.processed_items / j.total_items) * 100) : 100;
                    return (
                      <tr key={j.id}>
                        <td className="mono" style={{ fontWeight: 700 }}>{j.job_code}</td>
                        <td className="mono">{j.billing_period}</td>
                        <td style={{ minWidth: 200 }}>
                          <div style={{ fontSize: 12, marginBottom: 4 }}>
                            {j.succeeded_items} ok / {j.failed_items} failed (of {j.total_items})
                          </div>
                          <div style={{ height: 6, background: 'var(--slate-soft)', borderRadius: 4, overflow: 'hidden' }}>
                            <div style={{ width: `${pct}%`, height: '100%', background: 'var(--accent)' }} />
                          </div>
                        </td>
                        <td className="num" style={{ textAlign: 'right', fontWeight: 700 }}>
                          {formatCurrency(j.total_billed_amount)}
                        </td>
                        <td><StatusBadge value={j.status} /></td>
                        <td style={{ fontSize: 12 }}>{formatDateTime(j.completed_at)}</td>
                        <td>
                          {canBill && j.failed_reading_ids?.length > 0 ? (
                            <button
                              className="btn btn-amber btn-sm"
                              onClick={() =>
                                api
                                  .retryBillingJob(j.id)
                                  .then(() => loadJobs())
                                  .catch((err) => onToast(err.message))
                              }
                            >
                              Retry Failed
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {tab === 'tariffs' ? (
        <div className="grid-2">
          {tariffs.map((t) => (
            <div key={t.id} className="card">
              <div className="card-header">
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <span className="mono" style={{ fontWeight: 700 }}>{t.code} v{t.version}</span>
                    <StatusBadge value={t.connection_type} />
                    <StatusBadge value={t.billing_model} />
                    {t.is_default ? <span className="badge badge-success">Default</span> : null}
                    {!t.is_active ? <span className="badge badge-neutral">Superseded</span> : null}
                  </div>
                  <h4 className="card-title" style={{ marginTop: 4 }}>{t.name}</h4>
                </div>
                {canBill && t.is_active ? (
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      setVersionBaseTariff(t);
                      setVerForm({
                        fixed_monthly_charge: String(t.fixed_monthly_charge),
                        seasonal_multiplier: String(t.seasonal_multiplier),
                        subsidy_percent: String(t.subsidy_percent),
                        demand_charge_per_kw: String(t.demand_charge_per_kw),
                      });
                    }}
                  >
                    <GitBranch size={13} /> New Version
                  </button>
                ) : null}
              </div>
              <div className="card-body">
                <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginBottom: 10 }}>
                  Fixed: <strong>{formatCurrency(t.fixed_monthly_charge)}</strong> · Demand:{' '}
                  <strong>${Number(t.demand_charge_per_kw).toFixed(2)}/kW</strong> · Tax:{' '}
                  <strong>{Number(t.tax_rate_percent).toFixed(1)}%</strong> · Seasonal:{' '}
                  <strong>{t.seasonal_multiplier}×</strong> · Subsidy:{' '}
                  <strong>{Number(t.subsidy_percent).toFixed(1)}%</strong>
                </div>
                {t.billing_model === 'time_of_use' ? (
                  <div className="alert alert-info" style={{ marginBottom: 10 }}>
                    TOU Peak Rate: <strong>${Number(t.peak_rate_per_kwh || 0).toFixed(4)}/kWh</strong> · Off-Peak:{' '}
                    <strong>${Number(t.off_peak_rate_per_kwh || 0).toFixed(4)}/kWh</strong>
                  </div>
                ) : null}
                <table>
                  <thead>
                    <tr>
                      <th>Tier</th>
                      <th>Range (kWh)</th>
                      <th style={{ textAlign: 'right' }}>Rate / kWh</th>
                    </tr>
                  </thead>
                  <tbody>
                    {t.slabs.map((s) => (
                      <tr key={s.id}>
                        <td>Tier {s.tier_order}</td>
                        <td className="mono">{Number(s.min_kwh)} – {s.max_kwh ? Number(s.max_kwh) : '∞'}</td>
                        <td className="num" style={{ textAlign: 'right', fontWeight: 700 }}>
                          ${Number(s.rate_per_kwh).toFixed(4)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 8 }}>
                  Effective: {formatDate(t.effective_from)} {t.effective_to ? `→ ${formatDate(t.effective_to)}` : '(Current)'}
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {showCycleModal ? (
        <Modal title="Launch Asynchronous Monthly Billing Job" onClose={() => setShowCycleModal(false)}>
          <form onSubmit={handleStartAsyncCycle} className="form-grid">
            <div className="form-field full">
              <label>Billing Period (YYYY-MM) *</label>
              <input
                required
                pattern="\d{4}-(0[1-9]|1[0-2])"
                value={cyclePeriod}
                onChange={(e) => setCyclePeriod(e.target.value)}
              />
              <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                Creates a background BillingJob processed in batches, publishing live progress via SSE.
              </span>
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowCycleModal(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={cycleBusy}>
                <Cpu size={14} /> {cycleBusy ? 'Queueing...' : 'Start Async Billing Job'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {adjustBill ? (
        <Modal title={`Adjust Invoice ${adjustBill.invoice_number}`} onClose={() => setAdjustBill(null)}>
          <form onSubmit={handleApplyAdjustment} className="form-grid">
            <div className="form-field">
              <label>Adjustment Type *</label>
              <select
                value={adjForm.adjustment_type}
                onChange={(e) => setAdjForm({ ...adjForm, adjustment_type: e.target.value })}
              >
                <option value="credit_note">Credit Note (Reduce Bill)</option>
                <option value="subsidy_correction">Subsidy Correction (Reduce Bill)</option>
                <option value="debit_note">Debit Note (Add Charge)</option>
                <option value="late_fee">Late Payment Fee (Add Charge)</option>
              </select>
            </div>
            <div className="form-field">
              <label>Amount ($) *</label>
              <input
                type="number"
                step="0.01"
                min="0.01"
                required
                value={adjForm.amount}
                onChange={(e) => setAdjForm({ ...adjForm, amount: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label>Audit Reason *</label>
              <input
                required
                placeholder="e.g. Meter correction credit or late penalty"
                value={adjForm.reason}
                onChange={(e) => setAdjForm({ ...adjForm, reason: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setAdjustBill(null)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary">
                Apply Adjustment
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {versionBaseTariff ? (
        <Modal
          title={`Publish New Version of ${versionBaseTariff.code} (Current v${versionBaseTariff.version})`}
          onClose={() => setVersionBaseTariff(null)}
        >
          <form onSubmit={handlePublishVersion} className="form-grid">
            <div className="form-field">
              <label>Fixed Monthly Charge ($)</label>
              <input
                type="number"
                step="0.01"
                value={verForm.fixed_monthly_charge}
                onChange={(e) => setVerForm({ ...verForm, fixed_monthly_charge: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Seasonal Multiplier</label>
              <input
                type="number"
                step="0.001"
                value={verForm.seasonal_multiplier}
                onChange={(e) => setVerForm({ ...verForm, seasonal_multiplier: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Demand Charge ($/kW)</label>
              <input
                type="number"
                step="0.01"
                value={verForm.demand_charge_per_kw}
                onChange={(e) => setVerForm({ ...verForm, demand_charge_per_kw: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Subsidy Discount (%)</label>
              <input
                type="number"
                step="0.1"
                value={verForm.subsidy_percent}
                onChange={(e) => setVerForm({ ...verForm, subsidy_percent: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setVersionBaseTariff(null)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary">
                Publish v{versionBaseTariff.version + 1}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {showTariffModal ? (
        <Modal title="Create Advanced Tariff Plan" wide onClose={() => setShowTariffModal(false)}>
          {tariffError ? <div className="alert alert-error">{tariffError}</div> : null}
          <form onSubmit={handleCreateTariff} className="form-grid">
            <div className="form-field">
              <label>Tariff Code *</label>
              <input
                required
                placeholder="RES-SUM"
                value={tariffForm.code}
                onChange={(e) => setTariffForm({ ...tariffForm, code: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Tariff Name *</label>
              <input
                required
                placeholder="Residential Summer TOU"
                value={tariffForm.name}
                onChange={(e) => setTariffForm({ ...tariffForm, name: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Connection Type *</label>
              <select
                value={tariffForm.connection_type}
                onChange={(e) => setTariffForm({ ...tariffForm, connection_type: e.target.value })}
              >
                <option value="residential">Residential</option>
                <option value="commercial">Commercial</option>
                <option value="industrial">Industrial</option>
              </select>
            </div>
            <div className="form-field">
              <label>Billing Model *</label>
              <select
                value={tariffForm.billing_model}
                onChange={(e) => setTariffForm({ ...tariffForm, billing_model: e.target.value })}
              >
                <option value="tiered">Tiered Slabs</option>
                <option value="time_of_use">Time of Use (Peak/Off-Peak)</option>
                <option value="demand_tiered">Demand + Tiered</option>
                <option value="seasonal">Seasonal Tiered</option>
              </select>
            </div>
            {tariffForm.billing_model === 'time_of_use' ? (
              <>
                <div className="form-field">
                  <label>Peak Rate ($/kWh)</label>
                  <input
                    type="number"
                    step="0.0001"
                    value={tariffForm.peak_rate_per_kwh}
                    onChange={(e) => setTariffForm({ ...tariffForm, peak_rate_per_kwh: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label>Off-Peak Rate ($/kWh)</label>
                  <input
                    type="number"
                    step="0.0001"
                    value={tariffForm.off_peak_rate_per_kwh}
                    onChange={(e) => setTariffForm({ ...tariffForm, off_peak_rate_per_kwh: e.target.value })}
                  />
                </div>
              </>
            ) : null}
            <div className="form-field">
              <label>Fixed Monthly Charge ($)</label>
              <input
                type="number"
                step="0.01"
                value={tariffForm.fixed_monthly_charge}
                onChange={(e) => setTariffForm({ ...tariffForm, fixed_monthly_charge: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Demand Charge ($/kW)</label>
              <input
                type="number"
                step="0.01"
                value={tariffForm.demand_charge_per_kw}
                onChange={(e) => setTariffForm({ ...tariffForm, demand_charge_per_kw: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Seasonal Multiplier</label>
              <input
                type="number"
                step="0.001"
                value={tariffForm.seasonal_multiplier}
                onChange={(e) => setTariffForm({ ...tariffForm, seasonal_multiplier: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Government Subsidy (%)</label>
              <input
                type="number"
                step="0.1"
                value={tariffForm.subsidy_percent}
                onChange={(e) => setTariffForm({ ...tariffForm, subsidy_percent: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowTariffModal(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={tariffSaving}>
                {tariffSaving ? 'Saving...' : 'Create Tariff Plan'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
