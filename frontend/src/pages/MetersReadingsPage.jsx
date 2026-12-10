import { useEffect, useState } from 'react';
import { ArrowRightLeft, FileSpreadsheet, Gauge, Plus, Search } from 'lucide-react';
import { api } from '../api';
import { currentBillingPeriod, formatCurrency, formatDate, formatKwh, labelize, todayISO } from '../utils';
import { Modal } from '../components/Modal';
import { Pagination } from '../components/Pagination';
import { StatusBadge } from '../components/StatusBadge';

export function MetersReadingsPage({ onRefreshDashboard, onToast, onOpenInvoice }) {
  const [tab, setTab] = useState('readings');

  // Meters state
  const [metersData, setMetersData] = useState({ items: [], total: 0, page: 1, page_size: 15, total_pages: 1 });
  const [mQ, setMQ] = useState('');
  const [mStatus, setMStatus] = useState('');
  const [mPage, setMPage] = useState(1);

  // Readings state
  const [readingsData, setReadingsData] = useState({ items: [], total: 0, page: 1, page_size: 15, total_pages: 1 });
  const [rQ, setRQ] = useState('');
  const [rPeriod, setRPeriod] = useState('');
  const [rBilled, setRBilled] = useState('');
  const [rPage, setRPage] = useState(1);

  // Shared lookup lists
  const [connections, setConnections] = useState([]);
  const [activeMeters, setActiveMeters] = useState([]);

  // Modals
  const [showCreateMeter, setShowCreateMeter] = useState(false);
  const [assignModalMeter, setAssignModalMeter] = useState(null);
  const [showRecordReading, setShowRecordReading] = useState(false);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const [busyBillId, setBusyBillId] = useState(null);

  const [meterForm, setMeterForm] = useState({
    meter_serial: '',
    connection_id: '',
    meter_type: 'smart_ami',
    manufacturer: 'Landis+Gyr',
    model_number: 'E360 LTE',
    multiplier: '1.00',
    initial_reading_kwh: '0.00',
  });

  const [assignForm, setAssignForm] = useState({
    connection_id: '',
    replace_existing: true,
    reason: 'Field installation',
  });

  const [readingForm, setReadingForm] = useState({
    meter_id: '',
    billing_period: currentBillingPeriod(),
    reading_date: todayISO(),
    current_reading_kwh: '',
    reading_source: 'manual',
    recorded_by: 'Field Operator',
    notes: '',
  });

  const loadLookups = () => {
    api.listConnections({ page: 1, page_size: 200 }).then((res) => setConnections(res.items || [])).catch(() => {});
    api.listMeters({ status: 'active', page: 1, page_size: 200 }).then((res) => setActiveMeters(res.items || [])).catch(() => {});
  };

  const loadMeters = (targetPage = mPage) => {
    api
      .listMeters({ q: mQ, status: mStatus, page: targetPage, page_size: 15 })
      .then((res) => setMetersData(res))
      .catch((err) => onToast(err.message));
  };

  const loadReadings = (targetPage = rPage) => {
    api
      .listReadings({
        q: rQ,
        billing_period: rPeriod,
        is_billed: rBilled === '' ? undefined : rBilled === 'true',
        page: targetPage,
        page_size: 15,
      })
      .then((res) => setReadingsData(res))
      .catch((err) => onToast(err.message));
  };

  useEffect(() => {
    loadLookups();
  }, []);

  useEffect(() => {
    const t = setTimeout(() => loadMeters(1), 200);
    setMPage(1);
    return () => clearTimeout(t);
  }, [mQ, mStatus]);

  useEffect(() => {
    const t = setTimeout(() => loadReadings(1), 200);
    setRPage(1);
    return () => clearTimeout(t);
  }, [rQ, rPeriod, rBilled]);

  const handleCreateMeter = async (e) => {
    e.preventDefault();
    setFormError('');
    setSaving(true);
    try {
      const res = await api.createMeter({
        meter_serial: meterForm.meter_serial || null,
        connection_id: meterForm.connection_id ? Number(meterForm.connection_id) : null,
        meter_type: meterForm.meter_type,
        manufacturer: meterForm.manufacturer,
        model_number: meterForm.model_number,
        multiplier: meterForm.multiplier,
        initial_reading_kwh: meterForm.initial_reading_kwh,
      });
      setShowCreateMeter(false);
      onToast(`Meter ${res.meter_serial} registered (${labelize(res.status)})`);
      loadMeters(1);
      loadLookups();
      onRefreshDashboard();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleAssignMeter = async (e) => {
    e.preventDefault();
    if (!assignModalMeter) return;
    setFormError('');
    setSaving(true);
    try {
      const res = await api.assignMeter(assignModalMeter.id, {
        connection_id: Number(assignForm.connection_id),
        replace_existing: assignForm.replace_existing,
        reason: assignForm.reason,
      });
      setAssignModalMeter(null);
      onToast(`Meter ${res.meter_serial} assigned to ${res.connection_account_number}`);
      loadMeters(mPage);
      loadLookups();
      onRefreshDashboard();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleUnassign = async (meter) => {
    try {
      await api.unassignMeter(meter.id, false);
      onToast(`Meter ${meter.meter_serial} returned to warehouse stock`);
      loadMeters(mPage);
      loadLookups();
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  const openRecordReading = () => {
    setFormError('');
    const first = activeMeters[0];
    setReadingForm({
      meter_id: first ? String(first.id) : '',
      billing_period: currentBillingPeriod(),
      reading_date: todayISO(),
      current_reading_kwh: first ? String(Number(first.last_reading_kwh) + 250) : '',
      reading_source: first?.meter_type === 'smart_ami' ? 'smart_ami' : 'manual',
      recorded_by: 'Field Operator',
      notes: '',
    });
    setShowRecordReading(true);
  };

  const handleMeterSelect = (meterId) => {
    const found = activeMeters.find((m) => String(m.id) === String(meterId));
    setReadingForm((prev) => ({
      ...prev,
      meter_id: meterId,
      current_reading_kwh: found ? String(Number(found.last_reading_kwh) + 200) : prev.current_reading_kwh,
      reading_source: found?.meter_type === 'smart_ami' ? 'smart_ami' : 'manual',
    }));
  };

  const handleRecordReading = async (e) => {
    e.preventDefault();
    setFormError('');
    setSaving(true);
    try {
      const created = await api.recordReading({
        ...readingForm,
        meter_id: Number(readingForm.meter_id),
        notes: readingForm.notes || null,
      });
      setShowRecordReading(false);
      onToast(
        `Reading recorded for ${created.meter_serial}: ${formatKwh(created.consumption_kwh)} consumed`
      );
      loadReadings(1);
      loadMeters(mPage);
      loadLookups();
      onRefreshDashboard();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleGenerateBillFromReading = async (readingId) => {
    setBusyBillId(readingId);
    try {
      const bill = await api.generateBill({ meter_reading_id: readingId });
      onToast(`Invoice ${bill.invoice_number} generated (${formatCurrency(bill.total_amount)})`);
      loadReadings(rPage);
      onRefreshDashboard();
      onOpenInvoice(bill.id);
    } catch (err) {
      onToast(err.message);
    } finally {
      setBusyBillId(null);
    }
  };

  const selectedMeterObj = activeMeters.find((m) => String(m.id) === String(readingForm.meter_id));
  const prevReg = selectedMeterObj ? Number(selectedMeterObj.last_reading_kwh) : 0;
  const currReg = Number(readingForm.current_reading_kwh || 0);
  const mult = selectedMeterObj ? Number(selectedMeterObj.multiplier) : 1;
  const previewValid = selectedMeterObj && readingForm.current_reading_kwh !== '' && currReg >= prevReg;
  const previewConsumption = previewValid ? (currReg - prevReg) * mult : null;

  return (
    <>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14, flexWrap: 'wrap', gap: 12 }}>
        <div className="tabs" style={{ marginBottom: 0 }}>
          <button className={`tab-btn ${tab === 'readings' ? 'active' : ''}`} onClick={() => setTab('readings')}>
            Monthly Readings & Consumption
          </button>
          <button className={`tab-btn ${tab === 'meters' ? 'active' : ''}`} onClick={() => setTab('meters')}>
            Meter Inventory & Assignments ({metersData.total})
          </button>
        </div>

        <div style={{ display: 'flex', gap: 10 }}>
          <button
            className="btn btn-secondary"
            onClick={() => {
              setFormError('');
              setShowCreateMeter(true);
            }}
          >
            <Plus size={15} /> Register Meter
          </button>
          <button className="btn btn-primary" onClick={openRecordReading}>
            <Gauge size={15} /> Record Meter Reading
          </button>
        </div>
      </div>

      {tab === 'readings' ? (
        <>
          <div className="toolbar">
            <div className="toolbar-left">
              <div className="search-box">
                <Search size={15} />
                <input
                  placeholder="Search meter serial, account #, customer..."
                  value={rQ}
                  onChange={(e) => setRQ(e.target.value)}
                />
              </div>
              <input
                style={{ width: 140 }}
                placeholder="Period YYYY-MM"
                value={rPeriod}
                onChange={(e) => setRPeriod(e.target.value)}
              />
              <select value={rBilled} onChange={(e) => setRBilled(e.target.value)}>
                <option value="">All Billing States</option>
                <option value="false">Unbilled Ready</option>
                <option value="true">Billed</option>
              </select>
            </div>
          </div>

          <div className="card">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Period & Date</th>
                    <th>Meter & Account</th>
                    <th>Customer</th>
                    <th style={{ textAlign: 'right' }}>Previous</th>
                    <th style={{ textAlign: 'right' }}>Current</th>
                    <th style={{ textAlign: 'right' }}>Mult.</th>
                    <th style={{ textAlign: 'right' }}>Consumption</th>
                    <th>Billing</th>
                  </tr>
                </thead>
                <tbody>
                  {readingsData.items.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <div className="mono" style={{ fontWeight: 700 }}>{r.billing_period}</div>
                        <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {formatDate(r.reading_date)} · {labelize(r.reading_source)}
                        </div>
                      </td>
                      <td>
                        <div className="mono" style={{ fontWeight: 600 }}>{r.meter_serial}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {r.connection_account_number}
                        </div>
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{r.customer_name}</div>
                        {r.connection_type ? <StatusBadge value={r.connection_type} /> : null}
                      </td>
                      <td className="num" style={{ textAlign: 'right' }}>{r.previous_reading_kwh}</td>
                      <td className="num" style={{ textAlign: 'right' }}>{r.current_reading_kwh}</td>
                      <td className="num" style={{ textAlign: 'right' }}>{r.multiplier}×</td>
                      <td className="num" style={{ textAlign: 'right', fontWeight: 700, color: 'var(--accent)' }}>
                        {formatKwh(r.consumption_kwh)}
                      </td>
                      <td>
                        {r.is_billed ? (
                          <span className="badge badge-success">Billed</span>
                        ) : (
                          <button
                            className="btn btn-emerald btn-sm"
                            disabled={busyBillId === r.id}
                            onClick={() => handleGenerateBillFromReading(r.id)}
                          >
                            <FileSpreadsheet size={13} />{' '}
                            {busyBillId === r.id ? 'Generating...' : 'Generate Bill'}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination
              page={readingsData.page}
              totalPages={readingsData.total_pages}
              total={readingsData.total}
              pageSize={readingsData.page_size}
              onPageChange={(p) => {
                setRPage(p);
                loadReadings(p);
              }}
            />
          </div>
        </>
      ) : (
        <>
          <div className="toolbar">
            <div className="toolbar-left">
              <div className="search-box">
                <Search size={15} />
                <input
                  placeholder="Search meter serial, model, account, customer..."
                  value={mQ}
                  onChange={(e) => setMQ(e.target.value)}
                />
              </div>
              <select value={mStatus} onChange={(e) => setMStatus(e.target.value)}>
                <option value="">All Meter Statuses</option>
                <option value="active">Active</option>
                <option value="in_stock">In Stock</option>
                <option value="faulty">Faulty</option>
                <option value="retired">Retired</option>
              </select>
            </div>
          </div>

          <div className="card">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Meter Serial</th>
                    <th>Type & Hardware</th>
                    <th>Assigned Connection</th>
                    <th style={{ textAlign: 'right' }}>Multiplier</th>
                    <th style={{ textAlign: 'right' }}>Last Register</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {metersData.items.map((m) => (
                    <tr key={m.id}>
                      <td className="mono" style={{ fontWeight: 700 }}>{m.meter_serial}</td>
                      <td>
                        <div><StatusBadge value={m.meter_type} /></div>
                        <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 3 }}>
                          {m.manufacturer} {m.model_number}
                        </div>
                      </td>
                      <td>
                        {m.connection_account_number ? (
                          <>
                            <div className="mono" style={{ fontWeight: 600 }}>{m.connection_account_number}</div>
                            <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>{m.customer_name}</div>
                          </>
                        ) : (
                          <span style={{ color: 'var(--text-muted)' }}>Warehouse Stock</span>
                        )}
                      </td>
                      <td className="num" style={{ textAlign: 'right' }}>{m.multiplier}×</td>
                      <td className="num" style={{ textAlign: 'right', fontWeight: 600 }}>
                        {m.last_reading_kwh} kWh
                      </td>
                      <td><StatusBadge value={m.status} /></td>
                      <td>
                        <div className="row-actions">
                          {m.status === 'in_stock' ? (
                            <button
                              className="btn btn-primary btn-sm"
                              onClick={() => {
                                setFormError('');
                                setAssignForm({
                                  connection_id: connections[0] ? String(connections[0].id) : '',
                                  replace_existing: true,
                                  reason: 'Meter assignment / upgrade',
                                });
                                setAssignModalMeter(m);
                              }}
                            >
                              <ArrowRightLeft size={13} /> Assign
                            </button>
                          ) : null}
                          {m.status === 'active' ? (
                            <button
                              className="btn btn-secondary btn-sm"
                              onClick={() => handleUnassign(m)}
                            >
                              Unassign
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
              page={metersData.page}
              totalPages={metersData.total_pages}
              total={metersData.total}
              pageSize={metersData.page_size}
              onPageChange={(p) => {
                setMPage(p);
                loadMeters(p);
              }}
            />
          </div>
        </>
      )}

      {showCreateMeter ? (
        <Modal title="Register Utility Meter" onClose={() => setShowCreateMeter(false)}>
          {formError ? <div className="alert alert-error">{formError}</div> : null}
          <form onSubmit={handleCreateMeter} className="form-grid">
            <div className="form-field">
              <label>Serial Number (auto if blank)</label>
              <input
                placeholder="MTR-100999"
                value={meterForm.meter_serial}
                onChange={(e) => setMeterForm({ ...meterForm, meter_serial: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Assign to Connection (optional)</label>
              <select
                value={meterForm.connection_id}
                onChange={(e) => setMeterForm({ ...meterForm, connection_id: e.target.value })}
              >
                <option value="">Keep in Warehouse Stock</option>
                {connections
                  .filter((c) => !c.active_meter_id && c.status !== 'closed')
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.account_number} — {c.customer_name}
                    </option>
                  ))}
              </select>
            </div>
            <div className="form-field">
              <label>Meter Type *</label>
              <select
                value={meterForm.meter_type}
                onChange={(e) => setMeterForm({ ...meterForm, meter_type: e.target.value })}
              >
                <option value="smart_ami">Smart AMI</option>
                <option value="single_phase">Single Phase</option>
                <option value="three_phase">Three Phase</option>
              </select>
            </div>
            <div className="form-field">
              <label>CT Multiplier *</label>
              <input
                type="number"
                step="0.5"
                min="1"
                required
                value={meterForm.multiplier}
                onChange={(e) => setMeterForm({ ...meterForm, multiplier: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Manufacturer *</label>
              <input
                required
                value={meterForm.manufacturer}
                onChange={(e) => setMeterForm({ ...meterForm, manufacturer: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Model Number *</label>
              <input
                required
                value={meterForm.model_number}
                onChange={(e) => setMeterForm({ ...meterForm, model_number: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label>Initial Register Reading (kWh) *</label>
              <input
                type="number"
                step="0.01"
                min="0"
                required
                value={meterForm.initial_reading_kwh}
                onChange={(e) => setMeterForm({ ...meterForm, initial_reading_kwh: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowCreateMeter(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Saving...' : 'Register Meter'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {assignModalMeter ? (
        <Modal title={`Assign Meter ${assignModalMeter.meter_serial}`} onClose={() => setAssignModalMeter(null)}>
          {formError ? <div className="alert alert-error">{formError}</div> : null}
          <form onSubmit={handleAssignMeter} className="form-grid">
            <div className="form-field full">
              <label>Target Connection *</label>
              <select
                required
                value={assignForm.connection_id}
                onChange={(e) => setAssignForm({ ...assignForm, connection_id: e.target.value })}
              >
                {connections
                  .filter((c) => c.status !== 'closed')
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.account_number} — {c.customer_name}{' '}
                      {c.active_meter_serial ? `(currently ${c.active_meter_serial})` : '(no meter)'}
                    </option>
                  ))}
              </select>
            </div>
            <div className="form-field full">
              <label>Work Order Reason</label>
              <input
                value={assignForm.reason}
                onChange={(e) => setAssignForm({ ...assignForm, reason: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={assignForm.replace_existing}
                  onChange={(e) => setAssignForm({ ...assignForm, replace_existing: e.target.checked })}
                  style={{ width: 'auto' }}
                />
                Automatically retire existing active meter if connection already has one
              </label>
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setAssignModalMeter(null)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Assigning...' : 'Confirm Assignment'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {showRecordReading ? (
        <Modal title="Record Monthly Meter Reading" onClose={() => setShowRecordReading(false)}>
          {formError ? <div className="alert alert-error">{formError}</div> : null}
          <form onSubmit={handleRecordReading} className="form-grid">
            <div className="form-field full">
              <label>Active Meter & Connection *</label>
              <select
                required
                value={readingForm.meter_id}
                onChange={(e) => handleMeterSelect(e.target.value)}
              >
                <option value="">Select active meter...</option>
                {activeMeters.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.meter_serial} · {m.connection_account_number} ({m.customer_name}) — Last:{' '}
                    {m.last_reading_kwh} kWh
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field">
              <label>Billing Period (YYYY-MM) *</label>
              <input
                required
                pattern="\d{4}-(0[1-9]|1[0-2])"
                value={readingForm.billing_period}
                onChange={(e) => setReadingForm({ ...readingForm, billing_period: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Reading Date *</label>
              <input
                type="date"
                required
                value={readingForm.reading_date}
                onChange={(e) => setReadingForm({ ...readingForm, reading_date: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Previous Register (kWh)</label>
              <input disabled className="mono" value={selectedMeterObj ? selectedMeterObj.last_reading_kwh : '—'} />
            </div>
            <div className="form-field">
              <label>Current Register (kWh) *</label>
              <input
                type="number"
                step="0.01"
                required
                value={readingForm.current_reading_kwh}
                onChange={(e) =>
                  setReadingForm({ ...readingForm, current_reading_kwh: e.target.value })
                }
              />
            </div>
            <div className="form-field">
              <label>Reading Source</label>
              <select
                value={readingForm.reading_source}
                onChange={(e) => setReadingForm({ ...readingForm, reading_source: e.target.value })}
              >
                <option value="manual">Manual Field Read</option>
                <option value="smart_ami">Smart AMI Telemetry</option>
                <option value="estimated">Estimated</option>
              </select>
            </div>
            <div className="form-field">
              <label>Calculated Consumption</label>
              <div
                style={{
                  padding: '8px 11px',
                  borderRadius: 6,
                  background: previewConsumption !== null ? 'var(--emerald-soft)' : 'var(--rose-soft)',
                  color: previewConsumption !== null ? '#065f46' : '#991b1b',
                  fontWeight: 700,
                }}
              >
                {previewConsumption !== null
                  ? `${formatKwh(previewConsumption)} (${mult}× mult.)`
                  : 'Current reading must be ≥ previous'}
              </div>
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowRecordReading(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving || !previewValid}>
                {saving ? 'Recording...' : 'Record Reading & Calculate Consumption'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
