import { useEffect, useState } from 'react';
import { Plus, ShieldCheck } from 'lucide-react';
import { api } from '../api';
import { Modal } from '../components/Modal';
import { StatusBadge } from '../components/StatusBadge';
import { formatDateTime } from '../utils';

export function UsersRbacPage({ onToast }) {
  const [users, setUsers] = useState([]);
  const [customers, setCustomers] = useState([]);
  const [showCreate, setShowCreate] = useState(false);
  const [formErr, setFormErr] = useState('');
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState({
    full_name: '',
    email: '',
    password: 'Veytrix2026!',
    role: 'cashier',
    customer_id: '',
  });

  const loadUsers = () => {
    api
      .listUsers()
      .then((res) => setUsers(res))
      .catch((err) => onToast(err.message));
  };

  useEffect(() => {
    loadUsers();
    api.listCustomers({ page: 1, page_size: 100 }).then((res) => setCustomers(res.items || [])).catch(() => {});
  }, []);

  const handleCreate = async (e) => {
    e.preventDefault();
    setFormErr('');
    setSaving(true);
    try {
      const created = await api.createUser({
        ...form,
        customer_id: form.role === 'customer' && form.customer_id ? Number(form.customer_id) : null,
      });
      setShowCreate(false);
      onToast(`Created ${created.role} account for ${created.email}`);
      loadUsers();
    } catch (err) {
      setFormErr(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleToggleActive = async (user) => {
    try {
      await api.updateUser(user.id, { is_active: !user.is_active });
      onToast(`${user.email} is now ${!user.is_active ? 'active' : 'disabled'}`);
      loadUsers();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleRoleChange = async (user, role) => {
    try {
      await api.updateUser(user.id, { role });
      onToast(`Updated role for ${user.email} to ${role}`);
      loadUsers();
    } catch (err) {
      onToast(err.message);
    }
  };

  return (
    <>
      <div className="toolbar">
        <div className="toolbar-left">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
            <ShieldCheck size={17} color="var(--accent)" />
            RBAC Roles: Admin · Billing Officer · Field Technician · Cashier · Auditor · Customer
          </div>
        </div>
        <button
          className="btn btn-primary"
          onClick={() => {
            setFormErr('');
            setShowCreate(true);
          }}
        >
          <Plus size={15} /> Add User Account
        </button>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>User</th>
                <th>Email</th>
                <th>Role</th>
                <th>Linked Customer</th>
                <th>Last Login</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id}>
                  <td style={{ fontWeight: 600 }}>{u.full_name}</td>
                  <td className="mono">{u.email}</td>
                  <td>
                    <select
                      value={u.role}
                      disabled={u.role === 'customer'}
                      onChange={(e) => handleRoleChange(u, e.target.value)}
                      style={{ fontSize: 12, padding: '4px 8px' }}
                    >
                      <option value="admin">Admin</option>
                      <option value="billing_officer">Billing Officer</option>
                      <option value="field_technician">Field Technician</option>
                      <option value="cashier">Cashier</option>
                      <option value="auditor">Auditor</option>
                      <option value="customer">Customer</option>
                    </select>
                  </td>
                  <td className="mono">{u.customer_id ? `Customer #${u.customer_id}` : 'Employee'}</td>
                  <td style={{ fontSize: 12 }}>{formatDateTime(u.last_login_at)}</td>
                  <td>
                    <StatusBadge value={u.is_active ? 'active' : 'suspended'} />
                  </td>
                  <td>
                    <button className="btn btn-secondary btn-sm" onClick={() => handleToggleActive(u)}>
                      {u.is_active ? 'Disable' : 'Enable'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {showCreate ? (
        <Modal title="Create RBAC User Account" onClose={() => setShowCreate(false)}>
          {formErr ? <div className="alert alert-error">{formErr}</div> : null}
          <form onSubmit={handleCreate} className="form-grid">
            <div className="form-field">
              <label>Full Name *</label>
              <input
                required
                value={form.full_name}
                onChange={(e) => setForm({ ...form, full_name: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Email *</label>
              <input
                type="email"
                required
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Role *</label>
              <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                <option value="admin">Admin</option>
                <option value="billing_officer">Billing Officer</option>
                <option value="field_technician">Field Technician</option>
                <option value="cashier">Cashier</option>
                <option value="auditor">Auditor (Read-Only)</option>
                <option value="customer">Customer Portal</option>
              </select>
            </div>
            <div className="form-field">
              <label>Initial Password *</label>
              <input
                type="password"
                minLength={6}
                required
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
              />
            </div>
            {form.role === 'customer' ? (
              <div className="form-field full">
                <label>Link to Customer Account *</label>
                <select
                  required
                  value={form.customer_id}
                  onChange={(e) => setForm({ ...form, customer_id: e.target.value })}
                >
                  <option value="">Select customer...</option>
                  {customers.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.customer_code} — {c.full_name}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowCreate(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Creating...' : 'Create User'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
