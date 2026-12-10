import { useEffect, useState } from 'react';
import { FileText, Receipt, CreditCard } from 'lucide-react';
import { api } from '../api';
import { formatCurrency, formatDateTime, formatKwh, labelize } from '../utils';
import { Modal } from './Modal';
import { StatusBadge } from './StatusBadge';

export function CustomerAccountModal({
  customerId,
  onClose,
  onUpdated,
  onOpenInvoice,
  onOpenReceipt,
  onQuickPay,
}) {
  const [account, setAccount] = useState(null);
  const [tab, setTab] = useState('overview');
  const [editMode, setEditMode] = useState(false);
  const [form, setForm] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const loadAccount = () => {
    api
      .getCustomerAccount(customerId)
      .then((res) => {
        setAccount(res);
        setForm({
          full_name: res.customer.full_name,
          email: res.customer.email,
          phone: res.customer.phone,
          address: res.customer.address,
          city: res.customer.city,
          postal_code: res.customer.postal_code,
          account_status: res.customer.account_status,
        });
      })
      .catch((err) => setError(err.message));
  };

  useEffect(() => {
    loadAccount();
  }, [customerId]);

  const handleSave = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError('');
    try {
      await api.updateCustomer(customerId, form);
      setEditMode(false);
      loadAccount();
      onUpdated();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const c = account?.customer;

  return (
    <Modal
      title={c ? `Customer Account · ${c.customer_code} (${c.full_name})` : 'Customer Account'}
      wide
      onClose={onClose}
      footer={
        <>
          {c && Number(c.outstanding_balance) > 0 ? (
            <button className="btn btn-emerald" onClick={() => onQuickPay(c)}>
              <CreditCard size={15} /> Pay Outstanding ({formatCurrency(c.outstanding_balance)})
            </button>
          ) : null}
          <button className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      {error ? <div className="alert alert-error">{error}</div> : null}
      {!account ? (
        <p>Loading customer 360° account...</p>
      ) : (
        <>
          <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(4, 1fr)', marginBottom: 16 }}>
            <div className="kpi-card">
              <div className="kpi-header">Outstanding Balance</div>
              <div className="kpi-value" style={{ fontSize: 19, color: Number(c.outstanding_balance) > 0 ? 'var(--rose)' : 'var(--emerald)' }}>
                {formatCurrency(c.outstanding_balance)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-header">Total Billed</div>
              <div className="kpi-value" style={{ fontSize: 19 }}>{formatCurrency(c.total_billed)}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-header">Total Paid</div>
              <div className="kpi-value" style={{ fontSize: 19 }}>{formatCurrency(c.total_paid)}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-header">Credit Balance</div>
              <div className="kpi-value" style={{ fontSize: 19, color: 'var(--accent)' }}>
                {formatCurrency(c.credit_balance)}
              </div>
            </div>
          </div>

          <div className="tabs">
            <button className={`tab-btn ${tab === 'overview' ? 'active' : ''}`} onClick={() => setTab('overview')}>
              Connections ({account.connections.length})
            </button>
            <button className={`tab-btn ${tab === 'bills' ? 'active' : ''}`} onClick={() => setTab('bills')}>
              Invoices ({account.bills.length})
            </button>
            <button className={`tab-btn ${tab === 'payments' ? 'active' : ''}`} onClick={() => setTab('payments')}>
              Payments ({account.payments.length})
            </button>
            <button className={`tab-btn ${tab === 'audit' ? 'active' : ''}`} onClick={() => setTab('audit')}>
              Audit Trail ({account.audit_logs?.length || 0})
            </button>
          </div>

          {tab === 'overview' ? (
            <>
              <div className="card" style={{ marginBottom: 16 }}>
                <div className="card-header">
                  <div><h4 className="card-title">Customer Profile</h4></div>
                  <button className="btn btn-secondary btn-sm" onClick={() => setEditMode(!editMode)}>
                    {editMode ? 'Cancel Edit' : 'Edit Account'}
                  </button>
                </div>
                <div className="card-body">
                  {editMode ? (
                    <form onSubmit={handleSave} className="form-grid">
                      <div className="form-field">
                        <label>Full Name</label>
                        <input
                          value={form.full_name}
                          onChange={(e) => setForm({ ...form, full_name: e.target.value })}
                          required
                        />
                      </div>
                      <div className="form-field">
                        <label>Account Status</label>
                        <select
                          value={form.account_status}
                          onChange={(e) => setForm({ ...form, account_status: e.target.value })}
                        >
                          <option value="active">Active</option>
                          <option value="suspended">Suspended</option>
                          <option value="closed">Closed</option>
                        </select>
                      </div>
                      <div className="form-field">
                        <label>Email</label>
                        <input
                          type="email"
                          value={form.email}
                          onChange={(e) => setForm({ ...form, email: e.target.value })}
                          required
                        />
                      </div>
                      <div className="form-field">
                        <label>Phone</label>
                        <input
                          value={form.phone}
                          onChange={(e) => setForm({ ...form, phone: e.target.value })}
                          required
                        />
                      </div>
                      <div className="form-field full">
                        <label>Address</label>
                        <input
                          value={form.address}
                          onChange={(e) => setForm({ ...form, address: e.target.value })}
                          required
                        />
                      </div>
                      <div className="form-field">
                        <label>City</label>
                        <input
                          value={form.city}
                          onChange={(e) => setForm({ ...form, city: e.target.value })}
                          required
                        />
                      </div>
                      <div className="form-field">
                        <label>Postal Code</label>
                        <input
                          value={form.postal_code}
                          onChange={(e) => setForm({ ...form, postal_code: e.target.value })}
                          required
                        />
                      </div>
                      <div className="form-field full" style={{ alignItems: 'flex-end' }}>
                        <button type="submit" className="btn btn-primary" disabled={saving}>
                          {saving ? 'Saving...' : 'Save Changes'}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <div className="form-grid">
                      <div><strong>Status:</strong> <StatusBadge value={c.account_status} /></div>
                      <div><strong>National / Tax ID:</strong> <span className="mono">{c.national_id || '—'}</span></div>
                      <div><strong>Email:</strong> {c.email}</div>
                      <div><strong>Phone:</strong> {c.phone}</div>
                      <div className="full"><strong>Address:</strong> {c.address}, {c.city} {c.postal_code}</div>
                    </div>
                  )}
                </div>
              </div>

              <div className="card">
                <div className="card-header"><h4 className="card-title">Electricity Connections</h4></div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Account #</th>
                        <th>Type</th>
                        <th>Tariff</th>
                        <th>Active Meter</th>
                        <th>Load</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {account.connections.map((conn) => (
                        <tr key={conn.id}>
                          <td className="mono">{conn.account_number}</td>
                          <td><StatusBadge value={conn.connection_type} /></td>
                          <td>{conn.tariff_code}</td>
                          <td className="mono">
                            {conn.active_meter_serial
                              ? `${conn.active_meter_serial} (${conn.active_meter_last_reading} kWh)`
                              : 'Unassigned'}
                          </td>
                          <td className="num">{conn.sanctioned_load_kw} kW</td>
                          <td><StatusBadge value={conn.status} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          ) : null}

          {tab === 'bills' ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Invoice #</th>
                    <th>Period</th>
                    <th>Consumption</th>
                    <th>Total</th>
                    <th>Balance Due</th>
                    <th>Status</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {account.bills.map((b) => (
                    <tr key={b.id}>
                      <td className="mono">{b.invoice_number}</td>
                      <td className="mono">{b.billing_period}</td>
                      <td className="num">{formatKwh(b.consumption_kwh)}</td>
                      <td className="num">{formatCurrency(b.total_amount)}</td>
                      <td className="num" style={{ fontWeight: 600 }}>{formatCurrency(b.balance_due)}</td>
                      <td><StatusBadge value={b.status} /></td>
                      <td>
                        <button className="btn btn-secondary btn-sm" onClick={() => onOpenInvoice(b.id)}>
                          <FileText size={13} /> Invoice
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          {tab === 'payments' ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Receipt #</th>
                    <th>Date</th>
                    <th>Method</th>
                    <th>Amount</th>
                    <th>Status</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {account.payments.map((p) => (
                    <tr key={p.id}>
                      <td className="mono">{p.receipt_number}</td>
                      <td>{formatDateTime(p.paid_at)}</td>
                      <td>{labelize(p.payment_method)}</td>
                      <td className="num" style={{ fontWeight: 600 }}>{formatCurrency(p.amount)}</td>
                      <td><StatusBadge value={p.status} /></td>
                      <td>
                        <button className="btn btn-secondary btn-sm" onClick={() => onOpenReceipt(p.id)}>
                          <Receipt size={13} /> Receipt
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          {tab === 'audit' ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Timestamp</th>
                    <th>Actor</th>
                    <th>Action</th>
                    <th>Summary</th>
                  </tr>
                </thead>
                <tbody>
                  {(account.audit_logs || []).map((log) => (
                    <tr key={log.id}>
                      <td style={{ fontSize: 12 }}>{formatDateTime(log.created_at)}</td>
                      <td>
                        <div style={{ fontSize: 12 }}>{log.actor_email}</div>
                        <StatusBadge value={log.actor_role} />
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>{log.action}</td>
                      <td style={{ fontSize: 12.5 }}>{log.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      )}
    </Modal>
  );
}
