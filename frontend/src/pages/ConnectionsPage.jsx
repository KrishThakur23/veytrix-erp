import { useEffect, useState } from 'react';
import { History, Plus, Power, PowerOff, Search } from 'lucide-react';
import { api } from '../api';
import { formatCurrency, formatDateTime, labelize } from '../utils';
import { Modal } from '../components/Modal';
import { Pagination } from '../components/Pagination';
import { StatusBadge } from '../components/StatusBadge';

export function ConnectionsPage({ tariffs, onRefreshDashboard, onToast }) {
  const [data, setData] = useState({ items: [], total: 0, page: 1, page_size: 15, total_pages: 1 });
  const [customers, setCustomers] = useState([]);
  const [q, setQ] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const [showCreate, setShowCreate] = useState(false);
  const [detailConn, setDetailConn] = useState(null);
  const [actionModal, setActionModal] = useState(null); // { type: 'disconnect'|'reconnect', conn }
  const [actionReason, setActionReason] = useState('');
  const [applyFee, setApplyFee] = useState(true);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);

  const [form, setForm] = useState({
    customer_id: '',
    connection_type: 'residential',
    tariff_plan_id: '',
    service_address: '',
    feeder_zone: 'Central Substation - Feeder 01',
    sanctioned_load_kw: '5.00',
  });

  const loadConnections = (targetPage = page) => {
    setLoading(true);
    api
      .listConnections({
        q,
        connection_type: typeFilter,
        status: statusFilter,
        page: targetPage,
        page_size: 15,
      })
      .then((res) => setData(res))
      .catch((err) => onToast(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    api
      .listCustomers({ page: 1, page_size: 200 })
      .then((res) => setCustomers(res.items || []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => loadConnections(1), 200);
    setPage(1);
    return () => clearTimeout(timer);
  }, [q, typeFilter, statusFilter]);

  const handlePageChange = (newPage) => {
    setPage(newPage);
    loadConnections(newPage);
  };

  const openCreateModal = () => {
    setFormError('');
    const first = customers[0];
    setForm({
      customer_id: first ? String(first.id) : '',
      connection_type: 'residential',
      tariff_plan_id: '',
      service_address: first ? `${first.address}, ${first.city}` : '',
      feeder_zone: 'Central Substation - Feeder 01',
      sanctioned_load_kw: '5.00',
    });
    setShowCreate(true);
  };

  const handleCustomerPick = (custId) => {
    const found = customers.find((c) => String(c.id) === String(custId));
    setForm((prev) => ({
      ...prev,
      customer_id: custId,
      service_address: found ? `${found.address}, ${found.city}` : prev.service_address,
    }));
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setFormError('');
    setSaving(true);
    try {
      const created = await api.createConnection({
        customer_id: Number(form.customer_id),
        connection_type: form.connection_type,
        tariff_plan_id: form.tariff_plan_id ? Number(form.tariff_plan_id) : null,
        service_address: form.service_address,
        feeder_zone: form.feeder_zone,
        sanctioned_load_kw: form.sanctioned_load_kw,
      });
      setShowCreate(false);
      onToast(`Connection ${created.account_number} provisioned for ${created.customer_name}`);
      loadConnections(1);
      onRefreshDashboard();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleStatusAction = async (e) => {
    e.preventDefault();
    if (!actionModal) return;
    setSaving(true);
    setFormError('');
    try {
      if (actionModal.type === 'disconnect') {
        await api.disconnectConnection(actionModal.conn.id, { reason: actionReason });
        onToast(`Connection ${actionModal.conn.account_number} disconnected`);
      } else {
        await api.reconnectConnection(actionModal.conn.id, {
          reason: actionReason,
          apply_reconnection_fee: applyFee,
        });
        onToast(`Connection ${actionModal.conn.account_number} reconnected`);
      }
      setActionModal(null);
      loadConnections(page);
      onRefreshDashboard();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const openDetails = async (connId) => {
    try {
      const res = await api.getConnection(connId);
      setDetailConn(res);
    } catch (err) {
      onToast(err.message);
    }
  };

  const filteredTariffs = tariffs.filter(
    (t) => t.connection_type === form.connection_type && t.is_active
  );

  return (
    <>
      <div className="toolbar">
        <div className="toolbar-left">
          <div className="search-box">
            <Search size={15} />
            <input
              placeholder="Search account #, customer, address, feeder..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
            <option value="">All Connection Types</option>
            <option value="residential">Residential</option>
            <option value="commercial">Commercial</option>
            <option value="industrial">Industrial</option>
          </select>
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All Statuses</option>
            <option value="active">Active</option>
            <option value="disconnected">Disconnected</option>
            <option value="pending">Pending</option>
            <option value="closed">Closed</option>
          </select>
        </div>
        <button className="btn btn-primary" onClick={openCreateModal}>
          <Plus size={15} /> Provision Connection
        </button>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Account #</th>
                <th>Customer</th>
                <th>Type & Tariff</th>
                <th>Service Address & Feeder</th>
                <th>Active Meter</th>
                <th>Load</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={8} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                    Loading electricity connections...
                  </td>
                </tr>
              ) : data.items.length === 0 ? (
                <tr>
                  <td colSpan={8} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                    No connections match the current filter.
                  </td>
                </tr>
              ) : (
                data.items.map((conn) => (
                  <tr key={conn.id}>
                    <td className="mono" style={{ fontWeight: 700 }}>{conn.account_number}</td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{conn.customer_name}</div>
                      <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        {conn.customer_code}
                      </div>
                    </td>
                    <td>
                      <div><StatusBadge value={conn.connection_type} /></div>
                      <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 3 }}>
                        {conn.tariff_code} · {conn.tariff_name}
                      </div>
                    </td>
                    <td>
                      <div>{conn.service_address}</div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{conn.feeder_zone}</div>
                    </td>
                    <td className="mono">
                      {conn.active_meter_serial ? (
                        <>
                          <div>{conn.active_meter_serial}</div>
                          <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                            {conn.active_meter_last_reading} kWh
                          </div>
                        </>
                      ) : (
                        <span style={{ color: 'var(--text-muted)' }}>No active meter</span>
                      )}
                    </td>
                    <td className="num">{conn.sanctioned_load_kw} kW</td>
                    <td>
                      <StatusBadge value={conn.status} />
                      {Number(conn.pending_reconnection_fee) > 0 ? (
                        <div style={{ fontSize: 11, color: 'var(--amber)', marginTop: 3 }}>
                          Pending reconn fee: {formatCurrency(conn.pending_reconnection_fee)}
                        </div>
                      ) : null}
                    </td>
                    <td>
                      <div className="row-actions">
                        {conn.status === 'active' || conn.status === 'pending' ? (
                          <button
                            className="btn btn-danger btn-sm"
                            onClick={() => {
                              setFormError('');
                              setActionReason('Overdue balance non-payment');
                              setActionModal({ type: 'disconnect', conn });
                            }}
                          >
                            <PowerOff size={13} /> Disconnect
                          </button>
                        ) : null}
                        {conn.status === 'disconnected' || conn.status === 'pending' ? (
                          <button
                            className="btn btn-emerald btn-sm"
                            onClick={() => {
                              setFormError('');
                              setActionReason('Payment cleared & safety verified');
                              setApplyFee(true);
                              setActionModal({ type: 'reconnect', conn });
                            }}
                          >
                            <Power size={13} /> Reconnect
                          </button>
                        ) : null}
                        <button className="btn btn-secondary btn-sm" onClick={() => openDetails(conn.id)}>
                          <History size={13} /> Audit
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <Pagination
          page={data.page}
          totalPages={data.total_pages}
          total={data.total}
          pageSize={data.page_size}
          onPageChange={handlePageChange}
        />
      </div>

      {showCreate ? (
        <Modal title="Assign New Electricity Connection" onClose={() => setShowCreate(false)}>
          {formError ? <div className="alert alert-error">{formError}</div> : null}
          <form onSubmit={handleCreate} className="form-grid">
            <div className="form-field full">
              <label>Customer *</label>
              <select
                required
                value={form.customer_id}
                onChange={(e) => handleCustomerPick(e.target.value)}
              >
                <option value="">Select a customer...</option>
                {customers.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.customer_code} — {c.full_name} ({c.city})
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field">
              <label>Connection Type *</label>
              <select
                value={form.connection_type}
                onChange={(e) =>
                  setForm({ ...form, connection_type: e.target.value, tariff_plan_id: '' })
                }
              >
                <option value="residential">Residential</option>
                <option value="commercial">Commercial</option>
                <option value="industrial">Industrial</option>
              </select>
            </div>
            <div className="form-field">
              <label>Tariff Plan</label>
              <select
                value={form.tariff_plan_id}
                onChange={(e) => setForm({ ...form, tariff_plan_id: e.target.value })}
              >
                <option value="">Use Default Tariff</option>
                {filteredTariffs.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.code} — {t.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field full">
              <label>Service Address *</label>
              <input
                required
                value={form.service_address}
                onChange={(e) => setForm({ ...form, service_address: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Feeder / Substation Zone *</label>
              <input
                required
                value={form.feeder_zone}
                onChange={(e) => setForm({ ...form, feeder_zone: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Sanctioned Load (kW) *</label>
              <input
                type="number"
                step="0.5"
                min="1"
                required
                value={form.sanctioned_load_kw}
                onChange={(e) => setForm({ ...form, sanctioned_load_kw: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowCreate(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Provisioning...' : 'Provision Connection'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {actionModal ? (
        <Modal
          title={
            actionModal.type === 'disconnect'
              ? `Disconnect ${actionModal.conn.account_number}`
              : `Reconnect ${actionModal.conn.account_number}`
          }
          onClose={() => setActionModal(null)}
        >
          {formError ? <div className="alert alert-error">{formError}</div> : null}
          <form onSubmit={handleStatusAction} className="form-grid">
            <div className="form-field full">
              <label>Reason / Work Order Note *</label>
              <input
                required
                value={actionReason}
                onChange={(e) => setActionReason(e.target.value)}
              />
            </div>
            {actionModal.type === 'reconnect' ? (
              <div className="form-field full">
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={applyFee}
                    onChange={(e) => setApplyFee(e.target.checked)}
                    style={{ width: 'auto' }}
                  />
                  Apply standard tariff reconnection fee to next monthly invoice
                </label>
              </div>
            ) : null}
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setActionModal(null)}>
                Cancel
              </button>
              <button
                type="submit"
                className={`btn ${actionModal.type === 'disconnect' ? 'btn-danger' : 'btn-emerald'}`}
                disabled={saving}
              >
                {saving
                  ? 'Updating...'
                  : actionModal.type === 'disconnect'
                  ? 'Confirm Disconnection'
                  : 'Confirm Reconnection'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {detailConn ? (
        <Modal
          title={`Connection Lifecycle · ${detailConn.account_number}`}
          wide
          onClose={() => setDetailConn(null)}
          footer={
            <button className="btn btn-secondary" onClick={() => setDetailConn(null)}>
              Close
            </button>
          }
        >
          <div className="doc-meta-grid">
            <div>
              <strong>Customer:</strong> {detailConn.customer_name} ({detailConn.customer_code})
              <br />
              <strong>Address:</strong> {detailConn.service_address}
              <br />
              <strong>Feeder:</strong> {detailConn.feeder_zone}
            </div>
            <div>
              <strong>Type:</strong> <StatusBadge value={detailConn.connection_type} />{' '}
              <StatusBadge value={detailConn.status} />
              <br />
              <strong>Tariff:</strong> {detailConn.tariff_code} — {detailConn.tariff_name}
              <br />
              <strong>Active Meter:</strong>{' '}
              <span className="mono">{detailConn.active_meter_serial || 'None'}</span>
            </div>
          </div>

          <h4 style={{ margin: '0 0 10px' }}>Connection Status & Meter Event Log</h4>
          <table>
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Event</th>
                <th>Transition</th>
                <th>Reason / Notes</th>
              </tr>
            </thead>
            <tbody>
              {(detailConn.events || []).map((ev) => (
                <tr key={ev.id}>
                  <td>{formatDateTime(ev.occurred_at)}</td>
                  <td><strong>{labelize(ev.event_type)}</strong></td>
                  <td className="mono">
                    {ev.previous_status ? `${ev.previous_status} → ` : ''}
                    {ev.new_status}
                  </td>
                  <td>
                    <div>{ev.reason || '—'}</div>
                    {ev.notes ? (
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{ev.notes}</div>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Modal>
      ) : null}
    </>
  );
}
