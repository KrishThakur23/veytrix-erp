import { useEffect, useState } from 'react';
import { Bolt, CreditCard, FileText, Plus, Receipt, Wrench } from 'lucide-react';
import { api } from '../api';
import { ConsumptionChart } from '../components/ConsumptionChart';
import { Modal } from '../components/Modal';
import { StatusBadge } from '../components/StatusBadge';
import { formatCurrency, formatDate, formatDateTime, formatKwh, labelize } from '../utils';

export function CustomerPortalPage({
  currentUser,
  onToast,
  onOpenInvoice,
  onOpenReceipt,
}) {
  const [account, setAccount] = useState(null);
  const [granularity, setGranularity] = useState('hourly');
  const [series, setSeries] = useState([]);

  const [payBill, setPayBill] = useState(null);
  const [payAmount, setPayAmount] = useState('');
  const [payMethod, setPayMethod] = useState('online_upi');
  const [paying, setPaying] = useState(false);
  // One idempotency key per opened payment form, reused if the customer retries after a
  // timeout, so a retry can't record the same payment twice.
  const [payIdemKey, setPayIdemKey] = useState('');

  const [showComplaint, setShowComplaint] = useState(false);
  const [reqForm, setReqForm] = useState({
    connection_id: '',
    request_type: 'faulty_meter',
    priority: 'medium',
    title: '',
    description: '',
  });
  const [submittingReq, setSubmittingReq] = useState(false);

  const loadPortal = () => {
    if (!currentUser?.customer_id) return;
    api
      .getCustomerAccount(currentUser.customer_id)
      .then((res) => {
        setAccount(res);
        if (!reqForm.connection_id && res.connections?.length) {
          setReqForm((prev) => ({ ...prev, connection_id: String(res.connections[0].id) }));
        }
      })
      .catch((err) => onToast(err.message));

    api
      .consumptionSeries({ granularity, customer_id: currentUser.customer_id })
      .then((res) => setSeries(res))
      .catch(() => {});
  };

  useEffect(() => {
    loadPortal();
  }, [currentUser, granularity]);

  const handlePaySubmit = async (e) => {
    e.preventDefault();
    if (!payBill || !account) return;
    setPaying(true);
    try {
      const idemKey = payIdemKey || `portal-${account.customer.id}-${payBill.id}-${Date.now()}`;
      const payment = await api.recordPayment(
        {
          customer_id: account.customer.id,
          bill_id: payBill.id,
          amount: payAmount,
          payment_method: payMethod,
          reference_number: `PORTAL-${Math.floor(Math.random() * 900000 + 100000)}`,
          notes: 'Customer Self-Service Online Payment',
        },
        idemKey
      );
      setPayBill(null);
      onToast(`Payment confirmed! Receipt ${payment.receipt_number} issued.`);
      loadPortal();
      onOpenReceipt(payment.id);
    } catch (err) {
      onToast(err.message);
    } finally {
      setPaying(false);
    }
  };

  const handleSubmitRequest = async (e) => {
    e.preventDefault();
    setSubmittingReq(true);
    try {
      const wo = await api.createWorkOrder({
        customer_id: account.customer.id,
        connection_id: reqForm.connection_id ? Number(reqForm.connection_id) : null,
        request_type: reqForm.request_type,
        priority: reqForm.priority,
        title: reqForm.title,
        description: reqForm.description,
      });
      setShowComplaint(false);
      setReqForm({ ...reqForm, title: '', description: '' });
      onToast(`Service request ${wo.work_order_number} submitted!`);
      loadPortal();
    } catch (err) {
      onToast(err.message);
    } finally {
      setSubmittingReq(false);
    }
  };

  if (!account) {
    return <p>Loading your electricity self-service portal...</p>;
  }

  const c = account.customer;

  return (
    <>
      <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
        <div className="kpi-card">
          <div className="kpi-header">Outstanding Balance</div>
          <div
            className="kpi-value"
            style={{ color: Number(c.outstanding_balance) > 0 ? 'var(--rose)' : 'var(--emerald)' }}
          >
            {formatCurrency(c.outstanding_balance)}
          </div>
          <div className="kpi-sub">Customer ID: {c.customer_code}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-header">Account Credit</div>
          <div className="kpi-value" style={{ color: 'var(--accent)' }}>
            {formatCurrency(c.credit_balance)}
          </div>
          <div className="kpi-sub">Auto-applied to next bill</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-header">Active Connections</div>
          <div className="kpi-value">{c.active_connections_count}</div>
          <div className="kpi-sub">{account.connections[0]?.service_address || c.address}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-header">Open Service Requests</div>
          <div className="kpi-value">
            {account.work_orders.filter((w) => !['completed', 'cancelled'].includes(w.status)).length}
          </div>
          <div className="kpi-sub">
            <button
              className="btn btn-primary btn-sm"
              style={{ marginTop: 4 }}
              onClick={() => setShowComplaint(true)}
            >
              <Plus size={13} /> Request Inspection / Support
            </button>
          </div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 20 }}>
        <div className="card-header">
          <div>
            <h3 className="card-title">My Electricity Consumption</h3>
            <p className="card-subtitle">Track hourly, daily, and monthly usage from your smart meter</p>
          </div>
          <div className="tabs" style={{ marginBottom: 0 }}>
            {['hourly', 'daily', 'monthly'].map((g) => (
              <button
                key={g}
                className={`tab-btn ${granularity === g ? 'active' : ''}`}
                onClick={() => setGranularity(g)}
              >
                {g.charAt(0).toUpperCase() + g.slice(1)}
              </button>
            ))}
          </div>
        </div>
        <div className="card-body">
          <ConsumptionChart data={series} title={`My Usage (${granularity.toUpperCase()})`} />
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">My Monthly Bills</h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Invoice</th>
                  <th>Period</th>
                  <th>Usage</th>
                  <th>Balance Due</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {account.bills.map((b) => (
                  <tr key={b.id}>
                    <td className="mono" style={{ fontWeight: 700 }}>{b.invoice_number}</td>
                    <td className="mono">{b.billing_period}</td>
                    <td className="num">{formatKwh(b.consumption_kwh)}</td>
                    <td className="num" style={{ fontWeight: 700 }}>{formatCurrency(b.balance_due)}</td>
                    <td><StatusBadge value={b.status} /></td>
                    <td>
                      <div className="row-actions">
                        <button className="btn btn-secondary btn-sm" onClick={() => onOpenInvoice(b.id)}>
                          <FileText size={13} /> Bill
                        </button>
                        {Number(b.balance_due) > 0 && b.status !== 'void' ? (
                          <button
                            className="btn btn-emerald btn-sm"
                            onClick={() => {
                              setPayBill(b);
                              setPayAmount(String(b.balance_due));
                              setPayIdemKey(
                                `portal-${account.customer.id}-${b.id}-${Date.now()}-${Math.random()
                                  .toString(36)
                                  .slice(2, 8)}`
                              );
                            }}
                          >
                            <CreditCard size={13} /> Pay
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <h3 className="card-title">My Payments & Service Requests</h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Type / Ref</th>
                  <th>Details</th>
                  <th>Status / Amount</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {account.payments.map((p) => (
                  <tr key={`pay-${p.id}`}>
                    <td className="mono" style={{ fontWeight: 700 }}>{p.receipt_number}</td>
                    <td>
                      {labelize(p.payment_method)} · {formatDateTime(p.paid_at)}
                    </td>
                    <td className="num" style={{ fontWeight: 700, color: 'var(--emerald)' }}>
                      {formatCurrency(p.amount)} <StatusBadge value={p.status} />
                    </td>
                    <td>
                      <button className="btn btn-secondary btn-sm" onClick={() => onOpenReceipt(p.id)}>
                        <Receipt size={13} /> Receipt
                      </button>
                    </td>
                  </tr>
                ))}
                {account.work_orders.map((w) => (
                  <tr key={`wo-${w.id}`}>
                    <td className="mono" style={{ fontWeight: 700 }}>{w.work_order_number}</td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{w.title}</div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        {labelize(w.request_type)} · {formatDate(w.created_at)}
                      </div>
                    </td>
                    <td><StatusBadge value={w.status} /></td>
                    <td>
                      <Wrench size={14} color="var(--text-muted)" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {payBill ? (
        <Modal title={`Pay Invoice ${payBill.invoice_number}`} onClose={() => setPayBill(null)}>
          <form onSubmit={handlePaySubmit} className="form-grid">
            <div className="alert alert-info full" style={{ marginBottom: 0 }}>
              Billing Period: <strong>{payBill.billing_period}</strong> · Current Balance Due:{' '}
              <strong>{formatCurrency(payBill.balance_due)}</strong>
            </div>
            <div className="form-field">
              <label>Amount ($) *</label>
              <input
                type="number"
                step="0.01"
                min="0.01"
                required
                value={payAmount}
                onChange={(e) => setPayAmount(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label>Payment Method *</label>
              <select value={payMethod} onChange={(e) => setPayMethod(e.target.value)}>
                <option value="online_upi">Online / UPI</option>
                <option value="card">Debit / Credit Card</option>
                <option value="bank_transfer">Bank Transfer</option>
              </select>
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setPayBill(null)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-emerald" disabled={paying}>
                {paying ? 'Processing...' : 'Confirm Online Payment'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {showComplaint ? (
        <Modal title="Submit Service Request / Meter Inspection" onClose={() => setShowComplaint(false)}>
          <form onSubmit={handleSubmitRequest} className="form-grid">
            <div className="form-field">
              <label>Connection</label>
              <select
                value={reqForm.connection_id}
                onChange={(e) => setReqForm({ ...reqForm, connection_id: e.target.value })}
              >
                {account.connections.map((cn) => (
                  <option key={cn.id} value={cn.id}>
                    {cn.account_number} — {cn.service_address}
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field">
              <label>Request Type</label>
              <select
                value={reqForm.request_type}
                onChange={(e) => setReqForm({ ...reqForm, request_type: e.target.value })}
              >
                <option value="faulty_meter">Request Meter Inspection</option>
                <option value="general_complaint">Billing / Voltage Complaint</option>
                <option value="reconnection">Reconnection Request</option>
              </select>
            </div>
            <div className="form-field full">
              <label>Subject *</label>
              <input
                required
                placeholder="e.g. Meter screen unreadable / voltage drop"
                value={reqForm.title}
                onChange={(e) => setReqForm({ ...reqForm, title: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label>Details *</label>
              <textarea
                rows={3}
                required
                value={reqForm.description}
                onChange={(e) => setReqForm({ ...reqForm, description: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowComplaint(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={submittingReq}>
                {submittingReq ? 'Submitting...' : 'Submit Request'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
