import { useEffect, useState } from 'react';
import { BrainCircuit, ShieldAlert, Wrench } from 'lucide-react';
import { api } from '../api';
import { StatusBadge } from '../components/StatusBadge';
import { formatDateTime, formatKwh, labelize } from '../utils';

export function AnomaliesPage({ currentUser, onToast, onRefreshDashboard }) {
  const canAct = ['admin', 'billing_officer', 'field_technician'].includes(currentUser.role);
  const [alerts, setAlerts] = useState([]);
  const [statusFilter, setStatusFilter] = useState('');
  const [scanning, setScanning] = useState(false);

  const loadAlerts = () => {
    api
      .listAnomalies({ status: statusFilter })
      .then((res) => setAlerts(res))
      .catch((err) => onToast(err.message));
  };

  useEffect(() => {
    loadAlerts();
  }, [statusFilter]);

  const handleScan = async () => {
    setScanning(true);
    try {
      const res = await api.scanAnomalies();
      onToast(
        `ML Scan across ${res.scanned_connections} connections: ${res.new_alerts_created} new alerts (${res.total_open_alerts} open)`
      );
      loadAlerts();
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    } finally {
      setScanning(false);
    }
  };

  const handleStatusChange = async (alertId, newStatus) => {
    try {
      await api.updateAnomaly(alertId, { status: newStatus });
      onToast(`Anomaly #${alertId} marked ${labelize(newStatus)}`);
      loadAlerts();
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleDispatch = async (alertId) => {
    try {
      const wo = await api.createWorkOrderFromAnomaly(alertId);
      onToast(`Dispatched inspection work order ${wo.work_order_number}`);
      loadAlerts();
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  return (
    <>
      <div className="alert alert-warning" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <ShieldAlert size={18} />
        <div>
          <strong>Investigation Signal Notice:</strong> AI/ML Isolation Forest and statistical baseline
          flags indicate unusual drops or spikes (possible meter fault, read error, occupancy change, or
          tampering) and serve as field-inspection triggers—not proof of theft.
        </div>
      </div>

      <div className="toolbar">
        <div className="toolbar-left">
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All Alert Statuses</option>
            <option value="open">Open</option>
            <option value="investigating">Investigating</option>
            <option value="confirmed_issue">Confirmed Issue</option>
            <option value="false_positive">False Positive</option>
            <option value="resolved">Resolved</option>
          </select>
        </div>

        {canAct ? (
          <button className="btn btn-primary" disabled={scanning} onClick={handleScan}>
            <BrainCircuit size={15} /> {scanning ? 'Running Isolation Forest...' : 'Run ML Anomaly Scan'}
          </button>
        ) : null}
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Connection & Customer</th>
                <th>Method & Severity</th>
                <th style={{ textAlign: 'right' }}>Baseline</th>
                <th style={{ textAlign: 'right' }}>Actual</th>
                <th style={{ textAlign: 'right' }}>Risk Score</th>
                <th>Findings</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {alerts.length === 0 ? (
                <tr>
                  <td colSpan={8} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                    No consumption anomaly alerts matching filter.
                  </td>
                </tr>
              ) : (
                alerts.map((a) => (
                  <tr key={a.id}>
                    <td>
                      <div className="mono" style={{ fontWeight: 700 }}>{a.connection_account_number}</div>
                      <div style={{ fontWeight: 600 }}>{a.customer_name}</div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        {a.feeder_zone} · Period {a.billing_period}
                      </div>
                    </td>
                    <td>
                      <StatusBadge value={a.severity} />
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)', marginTop: 4 }}>
                        {labelize(a.detection_method)}
                      </div>
                    </td>
                    <td className="num" style={{ textAlign: 'right' }}>{formatKwh(a.expected_kwh)}</td>
                    <td className="num" style={{ textAlign: 'right', fontWeight: 700, color: 'var(--rose)' }}>
                      {formatKwh(a.actual_kwh)}
                      <div style={{ fontSize: 11 }}>{Number(a.deviation_percent).toFixed(1)}%</div>
                    </td>
                    <td className="mono" style={{ textAlign: 'right', fontWeight: 700 }}>
                      {(Number(a.anomaly_score) * 100).toFixed(0)}%
                    </td>
                    <td style={{ maxWidth: 320, fontSize: 12.5 }}>
                      <div>{a.summary}</div>
                      <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 3 }}>
                        Detected {formatDateTime(a.detected_at)}
                      </div>
                    </td>
                    <td>
                      {canAct ? (
                        <select
                          value={a.status}
                          onChange={(e) => handleStatusChange(a.id, e.target.value)}
                          style={{ fontSize: 12, padding: '4px 8px' }}
                        >
                          <option value="open">Open</option>
                          <option value="investigating">Investigating</option>
                          <option value="confirmed_issue">Confirmed Issue</option>
                          <option value="false_positive">False Positive</option>
                          <option value="resolved">Resolved</option>
                        </select>
                      ) : (
                        <StatusBadge value={a.status} />
                      )}
                    </td>
                    <td>
                      {a.linked_work_order_id ? (
                        <span className="badge badge-info">WO #{a.linked_work_order_id}</span>
                      ) : canAct ? (
                        <button className="btn btn-amber btn-sm" onClick={() => handleDispatch(a.id)}>
                          <Wrench size={13} /> Dispatch Tech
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
    </>
  );
}
