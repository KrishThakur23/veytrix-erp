import { useEffect, useState } from 'react';
import { Camera, CheckCircle, Plus, Wrench } from 'lucide-react';
import { api, openProtectedFile } from '../api';
import { Modal } from '../components/Modal';
import { StatusBadge } from '../components/StatusBadge';
import { formatDateTime, labelize } from '../utils';

export function FieldOpsPage({ currentUser, onToast, onRefreshDashboard }) {
  const canCreate = ['admin', 'billing_officer', 'field_technician'].includes(currentUser.role);
  const canUpdate = ['admin', 'field_technician', 'billing_officer'].includes(currentUser.role);
  // The photo upload endpoint only allows admins and field technicians.
  const canUploadPhoto = ['admin', 'field_technician'].includes(currentUser.role);

  const [orders, setOrders] = useState([]);
  const [statusFilter, setStatusFilter] = useState('');
  const [technicians, setTechnicians] = useState([]);
  const [customers, setCustomers] = useState([]);

  const [showCreate, setShowCreate] = useState(false);
  const [editWo, setEditWo] = useState(null);
  const [formErr, setFormErr] = useState('');
  const [saving, setSaving] = useState(false);

  const [createForm, setCreateForm] = useState({
    customer_id: '',
    request_type: 'faulty_meter',
    priority: 'medium',
    assigned_technician_id: '',
    title: '',
    description: '',
  });

  const [editForm, setEditForm] = useState({
    assigned_technician_id: '',
    status: 'assigned',
    priority: 'medium',
    inspection_notes: '',
  });
  const [photoFile, setPhotoFile] = useState(null);

  const loadOrders = () => {
    api
      .listWorkOrders({ status: statusFilter })
      .then((res) => setOrders(res))
      .catch((err) => onToast(err.message));
  };

  useEffect(() => {
    loadOrders();
  }, [statusFilter]);

  useEffect(() => {
    api.listUsers({ role: 'field_technician' }).then((res) => setTechnicians(res)).catch(() => {});
    api.listCustomers({ page: 1, page_size: 100 }).then((res) => setCustomers(res.items || [])).catch(() => {});
  }, []);

  const handleCreate = async (e) => {
    e.preventDefault();
    setFormErr('');
    setSaving(true);
    try {
      const wo = await api.createWorkOrder({
        customer_id: Number(createForm.customer_id),
        request_type: createForm.request_type,
        priority: createForm.priority,
        assigned_technician_id: createForm.assigned_technician_id
          ? Number(createForm.assigned_technician_id)
          : null,
        title: createForm.title,
        description: createForm.description,
      });
      setShowCreate(false);
      onToast(`Work order ${wo.work_order_number} created`);
      loadOrders();
      onRefreshDashboard();
    } catch (err) {
      setFormErr(err.message);
    } finally {
      setSaving(false);
    }
  };

  const openEditModal = (wo) => {
    setFormErr('');
    setPhotoFile(null);
    setEditForm({
      assigned_technician_id: wo.assigned_technician_id ? String(wo.assigned_technician_id) : '',
      status: wo.status,
      priority: wo.priority,
      inspection_notes: wo.inspection_notes || '',
    });
    setEditWo(wo);
  };

  const handleUpdate = async (e) => {
    e.preventDefault();
    if (!editWo) return;
    setSaving(true);
    setFormErr('');
    try {
      await api.updateWorkOrder(editWo.id, {
        assigned_technician_id: editForm.assigned_technician_id
          ? Number(editForm.assigned_technician_id)
          : null,
        status: editForm.status,
        priority: editForm.priority,
        inspection_notes: editForm.inspection_notes || null,
      });
      if (photoFile && canUploadPhoto) {
        await api.uploadWorkOrderPhoto(editWo.id, photoFile);
      }
      setEditWo(null);
      onToast(`Updated work order ${editWo.work_order_number}`);
      loadOrders();
      onRefreshDashboard();
    } catch (err) {
      setFormErr(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="toolbar">
        <div className="toolbar-left">
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All Work Order Statuses</option>
            <option value="open">Open</option>
            <option value="assigned">Assigned</option>
            <option value="in_progress">In Progress</option>
            <option value="completed">Completed</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </div>

        {canCreate ? (
          <button
            className="btn btn-primary"
            onClick={() => {
              setFormErr('');
              setCreateForm({
                customer_id: customers[0] ? String(customers[0].id) : '',
                request_type: 'faulty_meter',
                priority: 'medium',
                assigned_technician_id: technicians[0] ? String(technicians[0].id) : '',
                title: '',
                description: '',
              });
              setShowCreate(true);
            }}
          >
            <Plus size={15} /> New Work Order
          </button>
        ) : null}
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Work Order</th>
                <th>Customer & Location</th>
                <th>Type & Priority</th>
                <th>Technician</th>
                <th>Inspection & Evidence</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {orders.map((wo) => (
                <tr key={wo.id}>
                  <td>
                    <div className="mono" style={{ fontWeight: 700 }}>{wo.work_order_number}</div>
                    <div style={{ fontWeight: 600 }}>{wo.title}</div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                      Source: {labelize(wo.source)} · {formatDateTime(wo.created_at)}
                    </div>
                  </td>
                  <td>
                    <div style={{ fontWeight: 600 }}>{wo.customer_name}</div>
                    <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                      {wo.connection_account_number || wo.customer_code}
                      {wo.service_address ? ` · ${wo.service_address}` : ''}
                    </div>
                  </td>
                  <td>
                    <div>{labelize(wo.request_type)}</div>
                    <div style={{ marginTop: 4 }}><StatusBadge value={wo.priority} /></div>
                  </td>
                  <td>{wo.assigned_technician_name || <span style={{ color: 'var(--text-muted)' }}>Unassigned</span>}</td>
                  <td style={{ maxWidth: 260, fontSize: 12 }}>
                    <div>{wo.inspection_notes || wo.description}</div>
                    {wo.photo_urls?.length > 0 ? (
                      <div style={{ marginTop: 4, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {wo.photo_urls.map((url, idx) => (
                          <button
                            key={url}
                            type="button"
                            onClick={() => openProtectedFile(url).catch((err) => onToast(err.message))}
                            className="badge badge-info"
                            style={{ border: 'none', cursor: 'pointer' }}
                          >
                            <Camera size={11} /> Photo {idx + 1}
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </td>
                  <td><StatusBadge value={wo.status} /></td>
                  <td>
                    {canUpdate ? (
                      <button className="btn btn-secondary btn-sm" onClick={() => openEditModal(wo)}>
                        <Wrench size={13} /> Manage
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {showCreate ? (
        <Modal title="Create Field Work Order" onClose={() => setShowCreate(false)}>
          {formErr ? <div className="alert alert-error">{formErr}</div> : null}
          <form onSubmit={handleCreate} className="form-grid">
            <div className="form-field full">
              <label>Customer *</label>
              <select
                required
                value={createForm.customer_id}
                onChange={(e) => setCreateForm({ ...createForm, customer_id: e.target.value })}
              >
                {customers.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.customer_code} — {c.full_name}
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field">
              <label>Job Type *</label>
              <select
                value={createForm.request_type}
                onChange={(e) => setCreateForm({ ...createForm, request_type: e.target.value })}
              >
                <option value="faulty_meter">Faulty Meter Inspection</option>
                <option value="meter_install">Meter Installation</option>
                <option value="meter_replace">Meter Replacement</option>
                <option value="disconnection">Disconnection</option>
                <option value="reconnection">Reconnection</option>
                <option value="anomaly_inspection">Anomaly Investigation</option>
                <option value="general_complaint">General Complaint</option>
              </select>
            </div>
            <div className="form-field">
              <label>Priority *</label>
              <select
                value={createForm.priority}
                onChange={(e) => setCreateForm({ ...createForm, priority: e.target.value })}
              >
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
                <option value="urgent">Urgent</option>
              </select>
            </div>
            <div className="form-field full">
              <label>Assign Technician</label>
              <select
                value={createForm.assigned_technician_id}
                onChange={(e) =>
                  setCreateForm({ ...createForm, assigned_technician_id: e.target.value })
                }
              >
                <option value="">Leave Unassigned</option>
                {technicians.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.full_name} ({t.email})
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field full">
              <label>Title *</label>
              <input
                required
                placeholder="e.g. Inspect meter seal and CT wiring"
                value={createForm.title}
                onChange={(e) => setCreateForm({ ...createForm, title: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label>Description *</label>
              <textarea
                rows={3}
                required
                value={createForm.description}
                onChange={(e) => setCreateForm({ ...createForm, description: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowCreate(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Creating...' : 'Create Work Order'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {editWo ? (
        <Modal title={`Work Order · ${editWo.work_order_number}`} onClose={() => setEditWo(null)}>
          {formErr ? <div className="alert alert-error">{formErr}</div> : null}
          <form onSubmit={handleUpdate} className="form-grid">
            <div className="form-field">
              <label>Assigned Technician</label>
              <select
                value={editForm.assigned_technician_id}
                onChange={(e) =>
                  setEditForm({ ...editForm, assigned_technician_id: e.target.value })
                }
              >
                <option value="">Unassigned</option>
                {technicians.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.full_name}
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field">
              <label>Status</label>
              <select
                value={editForm.status}
                onChange={(e) => setEditForm({ ...editForm, status: e.target.value })}
              >
                <option value="open">Open</option>
                <option value="assigned">Assigned</option>
                <option value="in_progress">In Progress</option>
                <option value="completed">Completed</option>
                <option value="cancelled">Cancelled</option>
              </select>
            </div>
            <div className="form-field full">
              <label>Field Inspection Notes</label>
              <textarea
                rows={3}
                placeholder="Document field findings, meter seal ID, voltage measurements..."
                value={editForm.inspection_notes}
                onChange={(e) => setEditForm({ ...editForm, inspection_notes: e.target.value })}
              />
            </div>
            {canUploadPhoto ? (
              <div className="form-field full">
                <label>Upload Inspection Photo / Evidence (PNG/JPG)</label>
                <input
                  type="file"
                  accept=".png,.jpg,.jpeg,.webp,.gif"
                  onChange={(e) => setPhotoFile(e.target.files?.[0] || null)}
                />
              </div>
            ) : null}
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setEditWo(null)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-emerald" disabled={saving}>
                <CheckCircle size={14} /> {saving ? 'Updating...' : 'Save Work Order'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
