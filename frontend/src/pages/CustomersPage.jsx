import { useEffect, useState } from 'react';
import { Plus, Search, UserCheck } from 'lucide-react';
import { api } from '../api';
import { formatCurrency } from '../utils';
import { Modal } from '../components/Modal';
import { Pagination } from '../components/Pagination';
import { StatusBadge } from '../components/StatusBadge';
import { CustomerAccountModal } from '../components/CustomerAccountModal';

export function CustomersPage({ onRefreshDashboard, onToast, onOpenInvoice, onOpenReceipt, onQuickPay }) {
  const [data, setData] = useState({ items: [], total: 0, page: 1, page_size: 15, total_pages: 1 });
  const [q, setQ] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const [showCreate, setShowCreate] = useState(false);
  const [selectedCustomerId, setSelectedCustomerId] = useState(null);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState({
    full_name: '',
    email: '',
    phone: '',
    national_id: '',
    address: '',
    city: '',
    postal_code: '',
    notes: '',
  });

  const loadCustomers = (targetPage = page) => {
    setLoading(true);
    api
      .listCustomers({
        q,
        account_status: statusFilter,
        page: targetPage,
        page_size: 15,
      })
      .then((res) => setData(res))
      .catch((err) => onToast(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    const timer = setTimeout(() => loadCustomers(1), 200);
    setPage(1);
    return () => clearTimeout(timer);
  }, [q, statusFilter]);

  const handlePageChange = (newPage) => {
    setPage(newPage);
    loadCustomers(newPage);
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setFormError('');
    setSaving(true);
    try {
      const created = await api.createCustomer({
        ...form,
        national_id: form.national_id || null,
        notes: form.notes || null,
      });
      setShowCreate(false);
      setForm({
        full_name: '',
        email: '',
        phone: '',
        national_id: '',
        address: '',
        city: '',
        postal_code: '',
        notes: '',
      });
      onToast(`Customer ${created.customer_code} (${created.full_name}) registered`);
      loadCustomers(1);
      onRefreshDashboard();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="toolbar">
        <div className="toolbar-left">
          <div className="search-box">
            <Search size={15} />
            <input
              placeholder="Search customer code, name, email, phone, city..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All Account Statuses</option>
            <option value="active">Active</option>
            <option value="suspended">Suspended</option>
            <option value="closed">Closed</option>
          </select>
        </div>
        <button className="btn btn-primary" onClick={() => { setFormError(''); setShowCreate(true); }}>
          <Plus size={15} /> Register Customer
        </button>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Customer ID</th>
                <th>Name & Contact</th>
                <th>Service Location</th>
                <th>Connections</th>
                <th style={{ textAlign: 'right' }}>Outstanding</th>
                <th style={{ textAlign: 'right' }}>Credit</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={8} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                    Loading customers...
                  </td>
                </tr>
              ) : data.items.length === 0 ? (
                <tr>
                  <td colSpan={8} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                    No customers match the current filter.
                  </td>
                </tr>
              ) : (
                data.items.map((c) => (
                  <tr key={c.id}>
                    <td className="mono" style={{ fontWeight: 700 }}>{c.customer_code}</td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{c.full_name}</div>
                      <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                        {c.email} · {c.phone}
                      </div>
                    </td>
                    <td>
                      <div>{c.address}</div>
                      <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                        {c.city} {c.postal_code}
                      </div>
                    </td>
                    <td className="num">
                      {c.active_connections_count} active / {c.connections_count} total
                    </td>
                    <td
                      className="num"
                      style={{
                        textAlign: 'right',
                        fontWeight: 700,
                        color: Number(c.outstanding_balance) > 0 ? 'var(--rose)' : 'var(--emerald)',
                      }}
                    >
                      {formatCurrency(c.outstanding_balance)}
                    </td>
                    <td className="num" style={{ textAlign: 'right', color: 'var(--accent)' }}>
                      {formatCurrency(c.credit_balance)}
                    </td>
                    <td><StatusBadge value={c.account_status} /></td>
                    <td style={{ textAlign: 'right' }}>
                      <button
                        className="btn btn-secondary btn-sm"
                        onClick={() => setSelectedCustomerId(c.id)}
                      >
                        <UserCheck size={14} /> Manage Account
                      </button>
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
        <Modal title="Register New Electricity Customer" onClose={() => setShowCreate(false)}>
          {formError ? <div className="alert alert-error">{formError}</div> : null}
          <form onSubmit={handleCreate} className="form-grid">
            <div className="form-field">
              <label>Full Name / Company Name *</label>
              <input
                required
                placeholder="e.g. Elena Rostova"
                value={form.full_name}
                onChange={(e) => setForm({ ...form, full_name: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Email Address *</label>
              <input
                type="email"
                required
                placeholder="customer@example.com"
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Phone Number *</label>
              <input
                required
                placeholder="+1-555-019-2834"
                value={form.phone}
                onChange={(e) => setForm({ ...form, phone: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>National ID / Business Tax ID</label>
              <input
                placeholder="NID-12345"
                value={form.national_id}
                onChange={(e) => setForm({ ...form, national_id: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label>Primary Address *</label>
              <input
                required
                placeholder="123 Main Street, Apt 4B"
                value={form.address}
                onChange={(e) => setForm({ ...form, address: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>City / District *</label>
              <input
                required
                placeholder="Northville"
                value={form.city}
                onChange={(e) => setForm({ ...form, city: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Postal Code *</label>
              <input
                required
                placeholder="10101"
                value={form.postal_code}
                onChange={(e) => setForm({ ...form, postal_code: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label>Notes</label>
              <textarea
                rows={2}
                value={form.notes}
                onChange={(e) => setForm({ ...form, notes: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowCreate(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Registering...' : 'Register Customer'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {selectedCustomerId ? (
        <CustomerAccountModal
          customerId={selectedCustomerId}
          onClose={() => setSelectedCustomerId(null)}
          onUpdated={() => {
            loadCustomers(page);
            onRefreshDashboard();
          }}
          onOpenInvoice={onOpenInvoice}
          onOpenReceipt={onOpenReceipt}
          onQuickPay={(cust) => {
            setSelectedCustomerId(null);
            onQuickPay(cust);
          }}
        />
      ) : null}
    </>
  );
}
