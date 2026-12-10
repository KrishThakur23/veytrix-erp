import { useEffect, useState } from 'react';
import { Search, Shield } from 'lucide-react';
import { api } from '../api';
import { Pagination } from '../components/Pagination';
import { StatusBadge } from '../components/StatusBadge';
import { formatDateTime } from '../utils';

export function AuditLogsPage({ onToast }) {
  const [data, setData] = useState({ items: [], total: 0, page: 1, page_size: 25, total_pages: 1 });
  const [q, setQ] = useState('');
  const [entityType, setEntityType] = useState('');
  const [actorRole, setActorRole] = useState('');
  const [page, setPage] = useState(1);

  const loadLogs = (targetPage = page) => {
    api
      .listAuditLogs({
        q,
        entity_type: entityType,
        actor_role: actorRole,
        page: targetPage,
        page_size: 25,
      })
      .then((res) => setData(res))
      .catch((err) => onToast(err.message));
  };

  useEffect(() => {
    const t = setTimeout(() => loadLogs(1), 200);
    setPage(1);
    return () => clearTimeout(t);
  }, [q, entityType, actorRole]);

  return (
    <>
      <div className="alert alert-info" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <Shield size={18} />
        <div>
          <strong>Immutable Audit Trail:</strong> Every customer change, disconnection, meter read,
          tariff update, bill adjustment, payment, and reversal is recorded atomically with actor,
          role, timestamp, and state diff.
        </div>
      </div>

      <div className="toolbar">
        <div className="toolbar-left">
          <div className="search-box">
            <Search size={15} />
            <input
              placeholder="Search actor email, action, reference, summary..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <select value={entityType} onChange={(e) => setEntityType(e.target.value)}>
            <option value="">All Entity Types</option>
            <option value="customer">Customer</option>
            <option value="connection">Connection</option>
            <option value="meter">Meter</option>
            <option value="meter_reading">Meter Reading</option>
            <option value="tariff_plan">Tariff Plan</option>
            <option value="bill">Bill</option>
            <option value="payment">Payment</option>
            <option value="anomaly_alert">Anomaly Alert</option>
            <option value="field_work_order">Work Order</option>
            <option value="billing_job">Billing Job</option>
          </select>
          <select value={actorRole} onChange={(e) => setActorRole(e.target.value)}>
            <option value="">All Roles</option>
            <option value="admin">Admin</option>
            <option value="billing_officer">Billing Officer</option>
            <option value="field_technician">Field Technician</option>
            <option value="cashier">Cashier</option>
            <option value="customer">Customer</option>
          </select>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Actor & Role</th>
                <th>Action</th>
                <th>Reference</th>
                <th>Summary & State Diff</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((log) => (
                <tr key={log.id}>
                  <td style={{ fontSize: 12, whiteSpace: 'nowrap' }}>{formatDateTime(log.created_at)}</td>
                  <td>
                    <div style={{ fontWeight: 600, fontSize: 12.5 }}>{log.actor_email}</div>
                    <StatusBadge value={log.actor_role} />
                  </td>
                  <td className="mono" style={{ fontSize: 12, fontWeight: 700 }}>{log.action}</td>
                  <td>
                    <div className="mono" style={{ fontSize: 12 }}>{log.entity_ref || '—'}</div>
                    <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{log.entity_type}</div>
                  </td>
                  <td style={{ maxWidth: 420 }}>
                    <div style={{ fontSize: 13 }}>{log.summary}</div>
                    {log.before_state || log.after_state ? (
                      <div className="mono" style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>
                        {log.before_state ? `before=${JSON.stringify(log.before_state)} ` : ''}
                        {log.after_state ? `after=${JSON.stringify(log.after_state)}` : ''}
                      </div>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pagination
          page={data.page}
          totalPages={data.total_pages}
          total={data.total}
          pageSize={data.page_size}
          onPageChange={(p) => {
            setPage(p);
            loadLogs(p);
          }}
        />
      </div>
    </>
  );
}
