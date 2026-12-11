import { useEffect, useState } from 'react';
import {
  ArrowRightLeft,
  CheckCircle2,
  DatabaseZap,
  Gavel,
  Link2,
  LogIn,
  LogOut,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
} from 'lucide-react';
import { api, sapIsuApi } from '../api';
import { Pagination } from '../components/Pagination';
import { formatCurrency, formatDate, formatDateTime, formatKwh, labelize, todayISO } from '../utils';

const PAGE_SIZE = 15;
const ENTITY_TYPES = ['customer', 'connection', 'meter', 'meter_reading', 'bill', 'payment'];

const TONES = {
  success: 'badge-success',
  approved: 'badge-success',
  corrected: 'badge-success',
  cleared: 'badge-success',
  paid: 'badge-success',
  pending: 'badge-info',
  waiting: 'badge-warning',
  failed: 'badge-warning',
  issued: 'badge-warning',
  implausible: 'badge-danger',
  dead: 'badge-danger',
  overdue: 'badge-danger',
};

function Badge({ value }) {
  return <span className={`badge ${TONES[value] || 'badge-neutral'}`}>{labelize(value)}</span>;
}

function LevelBadge({ level }) {
  const tone = level >= 3 ? 'badge-danger' : level === 2 ? 'badge-warning' : 'badge-info';
  return <span className={`badge ${tone}`}>Level {level}</span>;
}

function EmptyRow({ colSpan, text }) {
  return (
    <tr>
      <td colSpan={colSpan} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
        {text}
      </td>
    </tr>
  );
}

// ------------------------------------------------------------------ integration

function IntegrationTab({ canAct, onToast }) {
  const [status, setStatus] = useState(null);
  const [jobs, setJobs] = useState({ items: [], total: 0, page: 1, total_pages: 1 });
  const [jobFilter, setJobFilter] = useState('');
  const [jobPage, setJobPage] = useState(1);
  const [links, setLinks] = useState({ items: [], total: 0, page: 1, total_pages: 1 });
  const [linkFilter, setLinkFilter] = useState('');
  const [linkPage, setLinkPage] = useState(1);
  const [busy, setBusy] = useState(false);
  const [syncForm, setSyncForm] = useState({ entity_type: 'customer', entity_id: '' });

  const loadStatus = (probe = false) =>
    sapIsuApi
      .status(probe ? { probe: true } : {})
      .then(setStatus)
      .catch((err) => onToast(err.message));
  const loadJobs = () =>
    sapIsuApi
      .listSyncJobs({ status: jobFilter, page: jobPage, page_size: PAGE_SIZE })
      .then(setJobs)
      .catch((err) => onToast(err.message));
  const loadLinks = () =>
    sapIsuApi
      .listLinks({ local_entity_type: linkFilter, page: linkPage, page_size: PAGE_SIZE })
      .then(setLinks)
      .catch((err) => onToast(err.message));
  const reloadAll = () => {
    loadStatus();
    loadJobs();
    loadLinks();
  };

  useEffect(() => {
    loadStatus();
  }, []);
  useEffect(() => {
    loadJobs();
  }, [jobFilter, jobPage]);
  useEffect(() => {
    loadLinks();
  }, [linkFilter, linkPage]);

  const handleProcess = async () => {
    setBusy(true);
    try {
      const res = await sapIsuApi.processQueue();
      onToast(
        `Processed ${res.processed} job(s) via ${res.effective_mode}: ${res.succeeded} ok, ${res.failed} failed, ${res.waiting} waiting, ${res.dead} dead`
      );
      reloadAll();
    } catch (err) {
      onToast(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleRetry = async (job) => {
    try {
      await sapIsuApi.retryJob(job.id);
      onToast(`Job #${job.id} queued again`);
      reloadAll();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleManualSync = async (e) => {
    e.preventDefault();
    if (!syncForm.entity_id) return;
    setBusy(true);
    try {
      const res = await sapIsuApi.requestSync(syncForm.entity_type, Number(syncForm.entity_id), true);
      onToast(
        `${labelize(syncForm.entity_type)} #${syncForm.entity_id}: job #${res.job.id} ${labelize(res.job.status)}`
      );
      reloadAll();
    } catch (err) {
      onToast(err.message);
    } finally {
      setBusy(false);
    }
  };

  const counts = status?.queue_counts || {};
  const enabled = Boolean(status?.enabled);

  return (
    <>
      {status && !enabled ? (
        <div className="alert alert-info">
          SAP IS-U integration is <strong>disabled</strong>. Set <span className="mono">SAP_ISU_ENABLED=true</span>{' '}
          (mock mode needs no credentials) to queue and send records. Plausibility checks, dunning and
          move-in/move-out below work either way.
        </div>
      ) : null}
      {status?.fallback_reason ? <div className="alert alert-warning">{status.fallback_reason}</div> : null}

      <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
        <div className="kpi-card">
          <div className="kpi-header">Integration</div>
          <div className="kpi-value" style={{ color: enabled ? 'var(--emerald)' : 'var(--text-muted)' }}>
            {status ? (enabled ? 'Enabled' : 'Disabled') : '—'}
          </div>
          <div className="kpi-sub">
            Mode {status?.configured_mode || '—'} → effective {status?.effective_mode || '—'}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-header">SAP System</div>
          <div className="kpi-value mono" style={{ fontSize: 18 }}>
            {status?.base_url_host || 'Mock connector'}
          </div>
          <div className="kpi-sub">
            Client {status?.sap_client || '—'} · Division {status?.division || '—'} · CC{' '}
            {status?.company_code || '—'}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-header">Queue</div>
          <div className="kpi-value">{(counts.pending || 0) + (counts.waiting || 0) + (counts.failed || 0)}</div>
          <div className="kpi-sub">
            {counts.pending || 0} pending · {counts.waiting || 0} waiting · {counts.failed || 0} failed ·{' '}
            {counts.dead || 0} dead
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-header">Synced</div>
          <div className="kpi-value">{counts.success || 0}</div>
          <div className="kpi-sub">
            {status?.link_count || 0} SAP objects · last {formatDateTime(status?.last_successful_sync_at)}
          </div>
        </div>
      </div>
      {status?.last_error ? (
        <div className="alert alert-error" style={{ fontSize: 12.5 }}>
          Last error: {status.last_error}
        </div>
      ) : null}
      {status?.connection_probe ? (
        <div className={`alert ${status.connection_probe.reachable ? 'alert-success' : 'alert-error'}`}>
          Connection test ({status.connection_probe.mode}):{' '}
          {status.connection_probe.reachable ? 'SAP reachable' : status.connection_probe.error || 'not reachable'}
        </div>
      ) : null}

      <div className="toolbar">
        <div className="toolbar-left">
          <select
            value={jobFilter}
            onChange={(e) => {
              setJobFilter(e.target.value);
              setJobPage(1);
            }}
          >
            <option value="">All Job Statuses</option>
            {['pending', 'waiting', 'failed', 'dead', 'success'].map((s) => (
              <option key={s} value={s}>
                {labelize(s)}
              </option>
            ))}
          </select>
          <button className="btn btn-secondary btn-sm" onClick={reloadAll}>
            <RefreshCw size={13} /> Refresh
          </button>
          {enabled ? (
            <button className="btn btn-secondary btn-sm" onClick={() => loadStatus(true)}>
              <DatabaseZap size={13} /> Test Connection
            </button>
          ) : null}
        </div>
        {canAct ? (
          <button className="btn btn-primary" disabled={busy || !enabled} onClick={handleProcess}>
            <Play size={15} /> {busy ? 'Processing...' : 'Process Queue'}
          </button>
        ) : null}
      </div>

      {canAct && enabled ? (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">Sync a Record Now</h3>
          </div>
          <div className="card-body">
            <form className="form-grid" onSubmit={handleManualSync}>
              <div className="form-field">
                <label>Record Type</label>
                <select
                  value={syncForm.entity_type}
                  onChange={(e) => setSyncForm({ ...syncForm, entity_type: e.target.value })}
                >
                  {ENTITY_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {labelize(t)}
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-field">
                <label>Record ID</label>
                <input
                  type="number"
                  min="1"
                  required
                  value={syncForm.entity_id}
                  onChange={(e) => setSyncForm({ ...syncForm, entity_id: e.target.value })}
                />
              </div>
              <div className="form-field full">
                <button className="btn btn-secondary" type="submit" disabled={busy}>
                  <ArrowRightLeft size={14} /> Queue &amp; Process (parents first)
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Sync Jobs (Outbox)</h3>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Job</th>
                <th>Record</th>
                <th>Status</th>
                <th style={{ textAlign: 'right' }}>Attempts</th>
                <th>SAP Key</th>
                <th>Next Attempt / Done</th>
                <th>Last Error</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {jobs.items.length === 0 ? (
                <EmptyRow colSpan={8} text="No sync jobs." />
              ) : (
                jobs.items.map((j) => (
                  <tr key={j.id}>
                    <td className="mono">#{j.id}</td>
                    <td>
                      <div style={{ fontWeight: 600 }}>
                        {labelize(j.entity_type)} #{j.entity_id}
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{labelize(j.operation)}</div>
                    </td>
                    <td>
                      <Badge value={j.status} />
                    </td>
                    <td className="num" style={{ textAlign: 'right' }}>
                      {j.attempts}
                    </td>
                    <td className="mono">{j.sap_key || '—'}</td>
                    <td style={{ fontSize: 12 }}>
                      {j.status === 'success' ? formatDateTime(j.completed_at) : formatDateTime(j.next_attempt_at)}
                    </td>
                    <td style={{ maxWidth: 320, fontSize: 12 }}>{j.last_error || '—'}</td>
                    <td>
                      {canAct && enabled && ['failed', 'dead', 'waiting'].includes(j.status) ? (
                        <button className="btn btn-amber btn-sm" onClick={() => handleRetry(j)}>
                          <RotateCcw size={13} /> Retry
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <Pagination
          page={jobs.page}
          totalPages={jobs.total_pages}
          total={jobs.total}
          pageSize={PAGE_SIZE}
          onPageChange={setJobPage}
        />
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            <Link2 size={15} /> SAP Object Links
          </h3>
          <select
            value={linkFilter}
            onChange={(e) => {
              setLinkFilter(e.target.value);
              setLinkPage(1);
            }}
          >
            <option value="">All Record Types</option>
            {ENTITY_TYPES.map((t) => (
              <option key={t} value={t}>
                {labelize(t)}
              </option>
            ))}
          </select>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Veytrix Record</th>
                <th>SAP Object</th>
                <th>SAP Key</th>
                <th>Last Synced</th>
              </tr>
            </thead>
            <tbody>
              {links.items.length === 0 ? (
                <EmptyRow colSpan={4} text="No records linked to SAP yet." />
              ) : (
                links.items.map((l) => (
                  <tr key={l.id}>
                    <td>
                      {labelize(l.local_entity_type)} #{l.local_entity_id}
                    </td>
                    <td>{l.sap_object_type}</td>
                    <td className="mono">{l.sap_key}</td>
                    <td style={{ fontSize: 12 }}>{formatDateTime(l.last_synced_at)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <Pagination
          page={links.page}
          totalPages={links.total_pages}
          total={links.total}
          pageSize={PAGE_SIZE}
          onPageChange={setLinkPage}
        />
      </div>
    </>
  );
}

// ---------------------------------------------------------------------- dunning

function DunningTab({ canAct, onToast }) {
  const [notices, setNotices] = useState({ items: [], total: 0, page: 1, total_pages: 1 });
  const [page, setPage] = useState(1);
  const [levelFilter, setLevelFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('issued');
  const [asOf, setAsOf] = useState(todayISO());
  const [running, setRunning] = useState(false);

  const load = () =>
    sapIsuApi
      .listDunningNotices({ level: levelFilter, status: statusFilter, page, page_size: PAGE_SIZE })
      .then(setNotices)
      .catch((err) => onToast(err.message));

  useEffect(() => {
    load();
  }, [page, levelFilter, statusFilter]);

  const handleRun = async () => {
    setRunning(true);
    try {
      const res = await sapIsuApi.runDunning({ as_of_date: asOf || null });
      const lv = res.notices_by_level;
      onToast(
        `Dunning run: ${res.notices_created} notice(s) (L1 ${lv['1']}, L2 ${lv['2']}, L3 ${lv['3']}), ${res.work_orders_created.length} disconnection order(s), ${res.cleared_notices} cleared`
      );
      load();
    } catch (err) {
      onToast(err.message);
    } finally {
      setRunning(false);
    }
  };

  return (
    <>
      <div className="toolbar">
        <div className="toolbar-left">
          <select
            value={levelFilter}
            onChange={(e) => {
              setLevelFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All Levels</option>
            <option value="1">Level 1 · Reminder</option>
            <option value="2">Level 2 · Final Notice</option>
            <option value="3">Level 3 · Disconnection</option>
          </select>
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All Statuses</option>
            <option value="issued">Issued</option>
            <option value="cleared">Cleared</option>
          </select>
        </div>
        {canAct ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
            <button className="btn btn-primary" disabled={running} onClick={handleRun}>
              <Gavel size={15} /> {running ? 'Running...' : 'Run Dunning'}
            </button>
          </div>
        ) : null}
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Notice</th>
                <th>Customer & Connection</th>
                <th>Invoice</th>
                <th>Level</th>
                <th style={{ textAlign: 'right' }}>Days Overdue</th>
                <th style={{ textAlign: 'right' }}>Amount Due</th>
                <th>Status</th>
                <th>Work Order</th>
              </tr>
            </thead>
            <tbody>
              {notices.items.length === 0 ? (
                <EmptyRow colSpan={8} text="No dunning notices matching filter." />
              ) : (
                notices.items.map((n) => (
                  <tr key={n.id}>
                    <td>
                      <div className="mono" style={{ fontWeight: 700 }}>
                        {n.notice_number}
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{formatDate(n.issued_at)}</div>
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{n.customer_name}</div>
                      <div className="mono" style={{ fontSize: 11.5 }}>
                        {n.connection_account_number}
                      </div>
                    </td>
                    <td>
                      <div className="mono">{n.invoice_number}</div>
                      {n.bill_status ? <Badge value={n.bill_status} /> : null}
                    </td>
                    <td>
                      <LevelBadge level={n.dunning_level} />
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 3 }}>
                        {labelize(n.level_label)}
                      </div>
                    </td>
                    <td className="num" style={{ textAlign: 'right' }}>
                      {n.days_overdue}
                    </td>
                    <td className="num" style={{ textAlign: 'right', fontWeight: 700 }}>
                      {formatCurrency(n.amount_due)}
                    </td>
                    <td>
                      <Badge value={n.status} />
                    </td>
                    <td>{n.work_order_id ? <span className="badge badge-info">WO #{n.work_order_id}</span> : '—'}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <Pagination
          page={notices.page}
          totalPages={notices.total_pages}
          total={notices.total}
          pageSize={PAGE_SIZE}
          onPageChange={setPage}
        />
      </div>
    </>
  );
}

// ----------------------------------------------------------------- plausibility

function PlausibilityTab({ canAct, onToast }) {
  const [checks, setChecks] = useState({ items: [], total: 0, page: 1, total_pages: 1 });
  const [page, setPage] = useState(1);
  const [includeResolved, setIncludeResolved] = useState(false);
  const [corrections, setCorrections] = useState({});

  const load = () =>
    sapIsuApi
      .listImplausibleReadings({ include_resolved: includeResolved, page, page_size: PAGE_SIZE })
      .then(setChecks)
      .catch((err) => onToast(err.message));

  useEffect(() => {
    load();
  }, [page, includeResolved]);

  const resolve = async (check, action) => {
    const body = { action };
    if (action === 'correct') {
      const value = corrections[check.meter_reading_id];
      if (!value) {
        onToast('Enter the corrected meter register value first.');
        return;
      }
      body.corrected_reading_kwh = value;
    }
    try {
      const res = await sapIsuApi.resolvePlausibility(check.meter_reading_id, body);
      onToast(`Reading #${check.meter_reading_id} ${labelize(res.status)}`);
      load();
    } catch (err) {
      onToast(err.message);
    }
  };

  return (
    <>
      <div className="alert alert-warning" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <ShieldAlert size={18} />
        <div>
          Readings whose consumption falls outside the expected range (average daily use × days since the last
          reading, with tolerance) are flagged here. They stay recorded, but are held back from SAP until approved or
          corrected. Only the latest, unbilled reading of a meter can be corrected.
        </div>
      </div>

      <div className="toolbar">
        <div className="toolbar-left">
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={includeResolved}
              onChange={(e) => {
                setIncludeResolved(e.target.checked);
                setPage(1);
              }}
              style={{ width: 'auto' }}
            />
            Show approved / corrected
          </label>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Reading</th>
                <th>Customer & Meter</th>
                <th style={{ textAlign: 'right' }}>Expected</th>
                <th style={{ textAlign: 'right' }}>Actual</th>
                <th>Finding</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {checks.items.length === 0 ? (
                <EmptyRow colSpan={7} text="No implausible meter readings." />
              ) : (
                checks.items.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <div className="mono" style={{ fontWeight: 700 }}>
                        #{c.meter_reading_id}
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        {c.billing_period} · {formatDate(c.reading_date)} · {labelize(c.reading_reason)}
                      </div>
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{c.customer_name}</div>
                      <div className="mono" style={{ fontSize: 11.5 }}>
                        {c.connection_account_number} · {c.meter_serial}
                      </div>
                    </td>
                    <td className="num" style={{ textAlign: 'right' }}>
                      {c.expected_kwh != null ? formatKwh(c.expected_kwh) : '—'}
                      <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                        {c.lower_limit_kwh != null ? `${Number(c.lower_limit_kwh)}–${Number(c.upper_limit_kwh)}` : ''}
                      </div>
                    </td>
                    <td className="num" style={{ textAlign: 'right', fontWeight: 700 }}>
                      {formatKwh(c.actual_kwh)}
                      {c.deviation_percent != null ? (
                        <div style={{ fontSize: 11 }}>{Number(c.deviation_percent).toFixed(1)}%</div>
                      ) : null}
                    </td>
                    <td style={{ maxWidth: 300, fontSize: 12 }}>
                      {c.reason}
                      {c.resolution_note ? (
                        <div style={{ color: 'var(--text-muted)', marginTop: 3 }}>Note: {c.resolution_note}</div>
                      ) : null}
                    </td>
                    <td>
                      <Badge value={c.status} />
                    </td>
                    <td>
                      {canAct && c.status === 'implausible' ? (
                        <div className="row-actions" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          <button className="btn btn-emerald btn-sm" onClick={() => resolve(c, 'approve')}>
                            <CheckCircle2 size={13} /> Approve
                          </button>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            placeholder="Register kWh"
                            value={corrections[c.meter_reading_id] || ''}
                            onChange={(e) => setCorrections({ ...corrections, [c.meter_reading_id]: e.target.value })}
                            style={{ width: 120, fontSize: 12, padding: '4px 8px' }}
                          />
                          <button className="btn btn-secondary btn-sm" onClick={() => resolve(c, 'correct')}>
                            Correct
                          </button>
                        </div>
                      ) : null}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <Pagination
          page={checks.page}
          totalPages={checks.total_pages}
          total={checks.total}
          pageSize={PAGE_SIZE}
          onPageChange={setPage}
        />
      </div>
    </>
  );
}

// -------------------------------------------------------------- move-in / out

const EMPTY_MOVE_IN = {
  customer_id: '',
  move_in_date: todayISO(),
  initial_reading_kwh: '',
  premise_connection_id: '',
  connection_type: 'residential',
  service_address: '',
  feeder_zone: '',
  meter_id: '',
  manufacturer: '',
  model_number: '',
};

const EMPTY_MOVE_OUT = {
  connection_id: '',
  move_out_date: todayISO(),
  final_reading_kwh: '',
  reason: '',
  generate_final_bill: true,
};

function MoveTab({ canAct, onToast }) {
  const [customers, setCustomers] = useState([]);
  const [connections, setConnections] = useState([]);
  const [stockMeters, setStockMeters] = useState([]);
  const [moveIn, setMoveIn] = useState(EMPTY_MOVE_IN);
  const [moveOut, setMoveOut] = useState(EMPTY_MOVE_OUT);
  const [lastResult, setLastResult] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadLists = () => {
    api
      .listCustomers({ page_size: 200 })
      .then((res) => setCustomers(res.items || []))
      .catch((err) => onToast(err.message));
    api
      .listConnections({ page_size: 200 })
      .then((res) => setConnections(res.items || []))
      .catch((err) => onToast(err.message));
    api
      .listMeters({ status: 'in_stock', page_size: 200 })
      .then((res) => setStockMeters(res.items || []))
      .catch((err) => onToast(err.message));
  };

  useEffect(() => {
    loadLists();
  }, []);

  const closedPremises = connections.filter((c) => c.status === 'closed');
  const openConnections = connections.filter((c) => c.status !== 'closed');
  const usePremise = Boolean(moveIn.premise_connection_id);

  const submitMoveIn = async (e) => {
    e.preventDefault();
    const body = {
      customer_id: Number(moveIn.customer_id),
      move_in_date: moveIn.move_in_date,
      initial_reading_kwh: moveIn.initial_reading_kwh,
    };
    if (usePremise) {
      body.premise_connection_id = Number(moveIn.premise_connection_id);
    } else {
      body.connection_type = moveIn.connection_type;
      body.service_address = moveIn.service_address;
      body.feeder_zone = moveIn.feeder_zone;
    }
    if (moveIn.meter_id) {
      body.meter_id = Number(moveIn.meter_id);
    } else if (moveIn.manufacturer && moveIn.model_number) {
      body.new_meter = { manufacturer: moveIn.manufacturer, model_number: moveIn.model_number };
    }
    setBusy(true);
    try {
      const res = await sapIsuApi.moveIn(body);
      onToast(`Move-in complete: ${res.connection.account_number} with meter ${res.meter_serial}`);
      setLastResult({
        kind: 'Move-in',
        lines: [
          `Contract / connection ${res.connection.account_number} (${labelize(res.connection.status)})`,
          `Meter ${res.meter_serial}, move-in reading ${formatKwh(res.initial_reading_kwh)}`,
          res.sap_sync_queued ? 'Queued for SAP IS-U sync' : 'SAP IS-U sync disabled',
        ],
      });
      setMoveIn(EMPTY_MOVE_IN);
      loadLists();
    } catch (err) {
      onToast(err.message);
    } finally {
      setBusy(false);
    }
  };

  const submitMoveOut = async (e) => {
    e.preventDefault();
    const body = {
      connection_id: Number(moveOut.connection_id),
      move_out_date: moveOut.move_out_date,
      reason: moveOut.reason || null,
      generate_final_bill: moveOut.generate_final_bill,
    };
    if (moveOut.final_reading_kwh !== '') body.final_reading_kwh = moveOut.final_reading_kwh;
    setBusy(true);
    try {
      const res = await sapIsuApi.moveOut(body);
      onToast(`Move-out complete: ${res.account_number} closed (${labelize(res.final_billing_status)})`);
      setLastResult({
        kind: 'Move-out',
        lines: [
          `Connection ${res.account_number} is ${labelize(res.status)}`,
          res.consumption_kwh != null ? `Final consumption ${formatKwh(res.consumption_kwh)}` : 'No meter installed',
          res.final_invoice_number
            ? `Final bill ${res.final_invoice_number}: ${formatCurrency(res.final_bill_total)}`
            : `Final billing: ${labelize(res.final_billing_status)}${res.final_billing_note ? ` — ${res.final_billing_note}` : ''}`,
          res.plausibility_status ? `Plausibility: ${labelize(res.plausibility_status)}` : null,
        ].filter(Boolean),
      });
      setMoveOut(EMPTY_MOVE_OUT);
      loadLists();
    } catch (err) {
      onToast(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!canAct) {
    return <div className="alert alert-info">Move-in and move-out can be performed by admins and billing officers.</div>;
  }

  return (
    <>
      {lastResult ? (
        <div className="alert alert-success">
          <strong>{lastResult.kind}:</strong>
          {lastResult.lines.map((line) => (
            <div key={line}>{line}</div>
          ))}
        </div>
      ) : null}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <LogIn size={15} /> Move-In
              </h3>
              <p className="card-subtitle">New contract for a premise with a move-in meter reading</p>
            </div>
          </div>
          <div className="card-body">
            <form className="form-grid" onSubmit={submitMoveIn}>
              <div className="form-field full">
                <label>Customer *</label>
                <select
                  required
                  value={moveIn.customer_id}
                  onChange={(e) => setMoveIn({ ...moveIn, customer_id: e.target.value })}
                >
                  <option value="">Select a customer...</option>
                  {customers.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.customer_code} — {c.full_name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-field full">
                <label>Vacated Premise (optional)</label>
                <select
                  value={moveIn.premise_connection_id}
                  onChange={(e) => setMoveIn({ ...moveIn, premise_connection_id: e.target.value })}
                >
                  <option value="">New premise — enter details below</option>
                  {closedPremises.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.account_number} — {c.service_address}
                    </option>
                  ))}
                </select>
              </div>
              {!usePremise ? (
                <>
                  <div className="form-field">
                    <label>Connection Type *</label>
                    <select
                      value={moveIn.connection_type}
                      onChange={(e) => setMoveIn({ ...moveIn, connection_type: e.target.value })}
                    >
                      <option value="residential">Residential</option>
                      <option value="commercial">Commercial</option>
                      <option value="industrial">Industrial</option>
                    </select>
                  </div>
                  <div className="form-field">
                    <label>Feeder Zone *</label>
                    <input
                      required
                      value={moveIn.feeder_zone}
                      onChange={(e) => setMoveIn({ ...moveIn, feeder_zone: e.target.value })}
                    />
                  </div>
                  <div className="form-field full">
                    <label>Service Address *</label>
                    <input
                      required
                      value={moveIn.service_address}
                      onChange={(e) => setMoveIn({ ...moveIn, service_address: e.target.value })}
                    />
                  </div>
                </>
              ) : null}
              <div className="form-field">
                <label>Move-In Date *</label>
                <input
                  type="date"
                  required
                  max={todayISO()}
                  value={moveIn.move_in_date}
                  onChange={(e) => setMoveIn({ ...moveIn, move_in_date: e.target.value })}
                />
              </div>
              <div className="form-field">
                <label>Move-In Reading (kWh) *</label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  required
                  value={moveIn.initial_reading_kwh}
                  onChange={(e) => setMoveIn({ ...moveIn, initial_reading_kwh: e.target.value })}
                />
              </div>
              <div className="form-field full">
                <label>Meter</label>
                <select value={moveIn.meter_id} onChange={(e) => setMoveIn({ ...moveIn, meter_id: e.target.value })}>
                  <option value="">
                    {usePremise ? "Premise's previous meter, or a new meter below" : 'Register a new meter below'}
                  </option>
                  {stockMeters.map((mt) => (
                    <option key={mt.id} value={mt.id}>
                      {mt.meter_serial} — {mt.manufacturer} {mt.model_number} (last {Number(mt.last_reading_kwh)} kWh)
                    </option>
                  ))}
                </select>
              </div>
              {!moveIn.meter_id ? (
                <>
                  <div className="form-field">
                    <label>New Meter Manufacturer</label>
                    <input
                      value={moveIn.manufacturer}
                      onChange={(e) => setMoveIn({ ...moveIn, manufacturer: e.target.value })}
                    />
                  </div>
                  <div className="form-field">
                    <label>New Meter Model</label>
                    <input
                      value={moveIn.model_number}
                      onChange={(e) => setMoveIn({ ...moveIn, model_number: e.target.value })}
                    />
                  </div>
                </>
              ) : null}
              <div className="form-field full">
                <button className="btn btn-primary" type="submit" disabled={busy}>
                  <LogIn size={14} /> Perform Move-In
                </button>
              </div>
            </form>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <LogOut size={15} /> Move-Out
              </h3>
              <p className="card-subtitle">Final reading, final bill and contract end</p>
            </div>
          </div>
          <div className="card-body">
            <form className="form-grid" onSubmit={submitMoveOut}>
              <div className="form-field full">
                <label>Connection *</label>
                <select
                  required
                  value={moveOut.connection_id}
                  onChange={(e) => setMoveOut({ ...moveOut, connection_id: e.target.value })}
                >
                  <option value="">Select a connection...</option>
                  {openConnections.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.account_number} — {c.customer_name} ({labelize(c.status)})
                      {c.active_meter_serial ? ` · ${c.active_meter_serial}` : ''}
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-field">
                <label>Move-Out Date *</label>
                <input
                  type="date"
                  required
                  max={todayISO()}
                  value={moveOut.move_out_date}
                  onChange={(e) => setMoveOut({ ...moveOut, move_out_date: e.target.value })}
                />
              </div>
              <div className="form-field">
                <label>Final Reading (kWh)</label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={moveOut.final_reading_kwh}
                  onChange={(e) => setMoveOut({ ...moveOut, final_reading_kwh: e.target.value })}
                />
              </div>
              <div className="form-field full">
                <label>Reason</label>
                <input value={moveOut.reason} onChange={(e) => setMoveOut({ ...moveOut, reason: e.target.value })} />
              </div>
              <div className="form-field full">
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={moveOut.generate_final_bill}
                    onChange={(e) => setMoveOut({ ...moveOut, generate_final_bill: e.target.checked })}
                    style={{ width: 'auto' }}
                  />
                  Create the final bill now (otherwise mark for final billing)
                </label>
              </div>
              <div className="form-field full">
                <button className="btn btn-danger" type="submit" disabled={busy}>
                  <LogOut size={14} /> Perform Move-Out
                </button>
              </div>
            </form>
          </div>
        </div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------------ page

const TABS = [
  { id: 'integration', label: 'Integration & Sync' },
  { id: 'dunning', label: 'Dunning' },
  { id: 'plausibility', label: 'Implausible Readings' },
  { id: 'move', label: 'Move-In / Move-Out' },
];

export function SapIsuPage({ currentUser, onToast }) {
  const canAct = ['admin', 'billing_officer'].includes(currentUser?.role);
  const [tab, setTab] = useState('integration');

  return (
    <>
      <div className="tabs">
        {TABS.map((t) => (
          <button key={t.id} className={`tab-btn ${tab === t.id ? 'active' : ''}`} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'integration' ? <IntegrationTab canAct={canAct} onToast={onToast} /> : null}
      {tab === 'dunning' ? <DunningTab canAct={canAct} onToast={onToast} /> : null}
      {tab === 'plausibility' ? <PlausibilityTab canAct={canAct} onToast={onToast} /> : null}
      {tab === 'move' ? <MoveTab canAct={canAct} onToast={onToast} /> : null}
    </>
  );
}
