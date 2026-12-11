import { useEffect, useState } from 'react';
import { CheckCircle, CreditCard, Receipt, RotateCcw, Search } from 'lucide-react';
import { api } from '../api';
import { Modal } from '../components/Modal';
import { Pagination } from '../components/Pagination';
import { StatusBadge } from '../components/StatusBadge';
import { formatCurrency, formatDate, formatDateTime, labelize, todayISO } from '../utils';

export function PaymentsPage({
  currentUser,
  prefillPayment,
  onClearPrefill,
  onRefreshDashboard,
  onToast,
  onOpenReceipt,
}) {
  const canRecord = ['admin', 'cashier', 'billing_officer'].includes(currentUser.role);
  const canReverse = ['admin', 'billing_officer'].includes(currentUser.role);
  const canReconcile = ['admin', 'cashier', 'billing_officer', 'auditor'].includes(currentUser.role);

  const [tab, setTab] = useState('payments');
  const [data, setData] = useState({ items: [], total: 0, page: 1, page_size: 15, total_pages: 1 });
  const [q, setQ] = useState('');
  const [methodFilter, setMethodFilter] = useState('');
  const [page, setPage] = useState(1);

  const [customers, setCustomers] = useState([]);
  const [showPayModal, setShowPayModal] = useState(false);
  const [custAccount, setCustAccount] = useState(null);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);

  const [reverseTarget, setReverseTarget] = useState(null);
  const [reverseReason, setReverseReason] = useState('Bank reversal / returned item');
  const [isRefund, setIsRefund] = useState(false);

  const [recReport, setRecReport] = useState(null);
  // First day of the current month in local time. (toISOString() converts to UTC, which
  // gives the previous month's last day in time zones ahead of UTC, e.g. India before 05:30.)
  const [recStart, setRecStart] = useState(() => `${todayISO().slice(0, 8)}01`);
  const [recEnd, setRecEnd] = useState(todayISO());

  const [payForm, setPayForm] = useState({
    customer_id: '',
    bill_id: '',
    amount: '',
    payment_method: 'bank_transfer',
    reference_number: '',
    notes: '',
    idempotency_key: '',
  });

  const loadPayments = (targetPage = page) => {
    api
      .listPayments({
        q,
        payment_method: methodFilter,
        page: targetPage,
        page_size: 15,
      })
      .then((res) => setData(res))
      .catch((err) => onToast(err.message));
  };

  const loadReconciliation = () => {
    if (!canReconcile) return;
    api
      .getReconciliation({ period_start: recStart, period_end: recEnd })
      .then((res) => setRecReport(res))
      .catch((err) => onToast(err.message));
  };

  useEffect(() => {
    api.listCustomers({ page: 1, page_size: 200 }).then((res) => setCustomers(res.items || [])).catch(() => {});
  }, []);

  useEffect(() => {
    const t = setTimeout(() => loadPayments(1), 200);
    setPage(1);
    return () => clearTimeout(t);
  }, [q, methodFilter]);

  useEffect(() => {
    if (tab === 'reconciliation') loadReconciliation();
  }, [tab, recStart, recEnd]);

  const loadSelectedCustomerAccount = (custId, prefillAmount = null, prefillBillId = '') => {
    if (!custId) {
      setCustAccount(null);
      return;
    }
    api
      .getCustomerAccount(custId)
      .then((res) => {
        setCustAccount(res);
        setPayForm((prev) => ({
          ...prev,
          customer_id: String(custId),
          bill_id: prefillBillId ? String(prefillBillId) : '',
          amount:
            prefillAmount !== null
              ? String(prefillAmount)
              : String(res.customer.outstanding_balance || ''),
          idempotency_key: prev.idempotency_key || `pay-${custId}-${Date.now()}`,
        }));
      })
      .catch(() => {});
  };

  useEffect(() => {
    if (prefillPayment) {
      setFormError('');
      setShowPayModal(true);
      loadSelectedCustomerAccount(
        prefillPayment.customerId,
        prefillPayment.amount,
        prefillPayment.billId || ''
      );
      onClearPrefill();
    }
  }, [prefillPayment]);

  const openPayModal = () => {
    setFormError('');
    const withBalance = customers.find((c) => Number(c.outstanding_balance) > 0) || customers[0];
    setPayForm({
      customer_id: withBalance ? String(withBalance.id) : '',
      bill_id: '',
      amount: withBalance ? String(withBalance.outstanding_balance) : '',
      payment_method: 'bank_transfer',
      reference_number: '',
      notes: '',
      idempotency_key: `pay-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
    });
    setShowPayModal(true);
    if (withBalance) {
      loadSelectedCustomerAccount(withBalance.id, withBalance.outstanding_balance, '');
    }
  };

  const handleSubmitPayment = async (e) => {
    e.preventDefault();
    setFormError('');
    setSaving(true);
    try {
      const created = await api.recordPayment(
        {
          customer_id: Number(payForm.customer_id),
          bill_id: payForm.bill_id ? Number(payForm.bill_id) : null,
          amount: payForm.amount,
          payment_method: payForm.payment_method,
          reference_number: payForm.reference_number || null,
          notes: payForm.notes || null,
          recorded_by: currentUser.full_name?.slice(0, 100) || 'Billing Desk',
        },
        payForm.idempotency_key || undefined
      );
      setShowPayModal(false);
      onToast(`Receipt ${created.receipt_number} recorded (${formatCurrency(created.amount)})`);
      loadPayments(1);
      api.listCustomers({ page: 1, page_size: 200 }).then((res) => setCustomers(res.items || [])).catch(() => {});
      onRefreshDashboard();
      onOpenReceipt(created.id);
    } catch (err) {
      setFormError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleReverseSubmit = async (e) => {
    e.preventDefault();
    if (!reverseTarget) return;
    setSaving(true);
    try {
      const rev = await api.reversePayment(reverseTarget.id, {
        reason: reverseReason,
        refund: isRefund,
      });
      setReverseTarget(null);
      onToast(`Payment ${rev.receipt_number} marked ${rev.status}`);
      loadPayments(page);
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleCloseBatch = async () => {
    try {
      const batch = await api.createReconciliationBatch({
        period_start: recStart,
        period_end: recEnd,
        notes: `Closed by ${currentUser.email}`,
      });
      onToast(`Closed reconciliation batch ${batch.batch_code} (Net ${formatCurrency(batch.net_settled)})`);
      loadReconciliation();
    } catch (err) {
      onToast(err.message);
    }
  };

  const openBills = (custAccount?.bills || []).filter(
    (b) => Number(b.balance_due) > 0 && b.status !== 'void'
  );

  return (
    <>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14, flexWrap: 'wrap', gap: 12 }}>
        <div className="tabs" style={{ marginBottom: 0 }}>
          <button className={`tab-btn ${tab === 'payments' ? 'active' : ''}`} onClick={() => setTab('payments')}>
            Payment History ({data.total})
          </button>
          {canReconcile ? (
            <button className={`tab-btn ${tab === 'reconciliation' ? 'active' : ''}`} onClick={() => setTab('reconciliation')}>
              Daily Reconciliation
            </button>
          ) : null}
        </div>

        {canRecord ? (
          <button className="btn btn-emerald" onClick={openPayModal}>
            <CreditCard size={15} /> Record Payment
          </button>
        ) : null}
      </div>

      {tab === 'payments' ? (
        <>
          <div className="toolbar">
            <div className="toolbar-left">
              <div className="search-box">
                <Search size={15} />
                <input
                  placeholder="Search receipt #, reference #, customer..."
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                />
              </div>
              <select value={methodFilter} onChange={(e) => setMethodFilter(e.target.value)}>
                <option value="">All Payment Methods</option>
                <option value="bank_transfer">Bank Transfer</option>
                <option value="online_upi">Online / UPI</option>
                <option value="card">Card</option>
                <option value="cash">Cash</option>
                <option value="check">Check</option>
              </select>
            </div>
          </div>

          <div className="card">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Receipt #</th>
                    <th>Customer</th>
                    <th>Paid At</th>
                    <th>Method & Ref</th>
                    <th>Invoices Settled</th>
                    <th style={{ textAlign: 'right' }}>Amount Paid</th>
                    <th>Status</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((p) => (
                    <tr key={p.id}>
                      <td className="mono" style={{ fontWeight: 700 }}>{p.receipt_number}</td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{p.customer_name}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {p.customer_code}
                        </div>
                      </td>
                      <td>{formatDateTime(p.paid_at)}</td>
                      <td>
                        <div>{labelize(p.payment_method)}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {p.reference_number || '—'}
                        </div>
                      </td>
                      <td>
                        {p.allocations.length === 0 ? (
                          <span className="badge badge-info">Account Credit</span>
                        ) : (
                          p.allocations.map((a) => (
                            <div key={a.id} className="mono" style={{ fontSize: 12 }}>
                              {a.invoice_number} ({formatCurrency(a.allocated_amount)})
                            </div>
                          ))
                        )}
                      </td>
                      <td className="num" style={{ textAlign: 'right', fontWeight: 700, color: p.status === 'completed' ? 'var(--emerald)' : 'var(--rose)' }}>
                        {formatCurrency(p.amount)}
                      </td>
                      <td><StatusBadge value={p.status} /></td>
                      <td style={{ textAlign: 'right' }}>
                        <div className="row-actions">
                          <button className="btn btn-secondary btn-sm" onClick={() => onOpenReceipt(p.id)}>
                            <Receipt size={13} /> Receipt
                          </button>
                          {canReverse && p.status === 'completed' ? (
                            <button
                              className="btn btn-danger btn-sm"
                              onClick={() => {
                                setReverseTarget(p);
                                setReverseReason('Returned payment / customer dispute');
                                setIsRefund(false);
                              }}
                              title="Reverse or Refund Payment"
                            >
                              <RotateCcw size={13} />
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
              page={data.page}
              totalPages={data.total_pages}
              total={data.total}
              pageSize={data.page_size}
              onPageChange={(p) => {
                setPage(p);
                loadPayments(p);
              }}
            />
          </div>
        </>
      ) : (
        <>
          <div className="toolbar">
            <div className="toolbar-left">
              <input type="date" value={recStart} onChange={(e) => setRecStart(e.target.value)} />
              <span>to</span>
              <input type="date" value={recEnd} onChange={(e) => setRecEnd(e.target.value)} />
            </div>
            {canRecord ? (
              <button className="btn btn-primary" onClick={handleCloseBatch}>
                <CheckCircle size={14} /> Close Reconciliation Batch
              </button>
            ) : null}
          </div>

          {recReport ? (
            <>
              <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
                <div className="kpi-card">
                  <div className="kpi-header">Gross Collected</div>
                  <div className="kpi-value">{formatCurrency(recReport.total_collected)}</div>
                  <div className="kpi-sub">{recReport.completed_count} completed receipts</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-header">Reversed / Refunded</div>
                  <div className="kpi-value" style={{ color: 'var(--rose)' }}>
                    {formatCurrency(recReport.total_reversed)}
                  </div>
                  <div className="kpi-sub">{recReport.reversed_count} reversed transactions</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-header">Net Settled</div>
                  <div className="kpi-value" style={{ color: 'var(--emerald)' }}>
                    {formatCurrency(recReport.net_settled)}
                  </div>
                  <div className="kpi-sub">
                    {formatDate(recReport.period_start)} – {formatDate(recReport.period_end)}
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-header">Closed Batches</div>
                  <div className="kpi-value">{recReport.recent_batches.length}</div>
                  <div className="kpi-sub">Signed cash & bank logs</div>
                </div>
              </div>

              <div className="grid-2">
                <div className="card">
                  <div className="card-header">
                    <h3 className="card-title">Breakdown by Payment Method</h3>
                  </div>
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Method</th>
                          <th style={{ textAlign: 'right' }}>Count</th>
                          <th style={{ textAlign: 'right' }}>Gross</th>
                          <th style={{ textAlign: 'right' }}>Reversed</th>
                          <th style={{ textAlign: 'right' }}>Net Settled</th>
                        </tr>
                      </thead>
                      <tbody>
                        {recReport.by_method.map((m) => (
                          <tr key={m.payment_method}>
                            <td><strong>{labelize(m.payment_method)}</strong></td>
                            <td className="num" style={{ textAlign: 'right' }}>{m.payment_count}</td>
                            <td className="num" style={{ textAlign: 'right' }}>{formatCurrency(m.gross_collected)}</td>
                            <td className="num" style={{ textAlign: 'right', color: 'var(--rose)' }}>
                              {formatCurrency(m.reversed_amount)}
                            </td>
                            <td className="num" style={{ textAlign: 'right', fontWeight: 700, color: 'var(--emerald)' }}>
                              {formatCurrency(m.net_amount)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <h3 className="card-title">Closed Reconciliation Batches</h3>
                  </div>
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Batch Code</th>
                          <th>Window</th>
                          <th style={{ textAlign: 'right' }}>Net Settled</th>
                          <th>Closed At</th>
                        </tr>
                      </thead>
                      <tbody>
                        {recReport.recent_batches.length === 0 ? (
                          <tr>
                            <td colSpan={4} style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
                              No reconciliation batches closed yet.
                            </td>
                          </tr>
                        ) : (
                          recReport.recent_batches.map((b) => (
                            <tr key={b.id}>
                              <td className="mono" style={{ fontWeight: 700 }}>{b.batch_code}</td>
                              <td style={{ fontSize: 12 }}>
                                {formatDate(b.period_start)} – {formatDate(b.period_end)}
                              </td>
                              <td className="num" style={{ textAlign: 'right', fontWeight: 700 }}>
                                {formatCurrency(b.net_settled)}
                              </td>
                              <td style={{ fontSize: 12 }}>{formatDateTime(b.created_at)}</td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </>
          ) : null}
        </>
      )}

      {showPayModal ? (
        <Modal title="Record Customer Payment (Idempotent)" onClose={() => setShowPayModal(false)}>
          {formError ? <div className="alert alert-error">{formError}</div> : null}
          <form onSubmit={handleSubmitPayment} className="form-grid">
            <div className="form-field full">
              <label>Customer Account *</label>
              <select
                required
                value={payForm.customer_id}
                onChange={(e) => loadSelectedCustomerAccount(e.target.value)}
              >
                <option value="">Select customer...</option>
                {customers.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.customer_code} — {c.full_name} (Due: {formatCurrency(c.outstanding_balance)})
                  </option>
                ))}
              </select>
            </div>

            {custAccount ? (
              <div className="alert alert-info full" style={{ marginBottom: 0 }}>
                Account Outstanding: <strong>{formatCurrency(custAccount.customer.outstanding_balance)}</strong> ·{' '}
                Open Invoices: <strong>{openBills.length}</strong> · Existing Credit:{' '}
                <strong>{formatCurrency(custAccount.customer.credit_balance)}</strong>
              </div>
            ) : null}

            <div className="form-field full">
              <label>Invoice Allocation Mode</label>
              <select
                value={payForm.bill_id}
                onChange={(e) => {
                  const bId = e.target.value;
                  const foundBill = openBills.find((b) => String(b.id) === bId);
                  setPayForm({
                    ...payForm,
                    bill_id: bId,
                    amount: foundBill
                      ? String(foundBill.balance_due)
                      : String(custAccount?.customer?.outstanding_balance || payForm.amount),
                  });
                }}
              >
                <option value="">Auto-Allocate FIFO (Oldest Due Invoices First)</option>
                {openBills.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.invoice_number} ({b.billing_period}) — Due {formatCurrency(b.balance_due)} [{b.status}]
                  </option>
                ))}
              </select>
            </div>

            <div className="form-field">
              <label>Payment Amount ($) *</label>
              <input
                type="number"
                step="0.01"
                min="0.01"
                required
                value={payForm.amount}
                onChange={(e) => setPayForm({ ...payForm, amount: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Payment Method *</label>
              <select
                value={payForm.payment_method}
                onChange={(e) => setPayForm({ ...payForm, payment_method: e.target.value })}
              >
                <option value="bank_transfer">Bank Transfer</option>
                <option value="online_upi">Online / UPI</option>
                <option value="card">Card</option>
                <option value="cash">Cash</option>
                <option value="check">Check</option>
              </select>
            </div>
            <div className="form-field">
              <label>Transaction / Reference Number</label>
              <input
                placeholder="e.g. TXN-884021"
                value={payForm.reference_number}
                onChange={(e) => setPayForm({ ...payForm, reference_number: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Idempotency Key (Retry Guard)</label>
              <input
                className="mono"
                value={payForm.idempotency_key}
                onChange={(e) => setPayForm({ ...payForm, idempotency_key: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowPayModal(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-emerald" disabled={saving}>
                {saving ? 'Recording...' : 'Record Payment & Issue Receipt'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      {reverseTarget ? (
        <Modal title={`Reverse Payment ${reverseTarget.receipt_number}`} onClose={() => setReverseTarget(null)}>
          <form onSubmit={handleReverseSubmit} className="form-grid">
            <div className="alert alert-warning full" style={{ marginBottom: 0 }}>
              Reversing <strong>{formatCurrency(reverseTarget.amount)}</strong> will reopen its
              allocated invoice balances and record an audit trail entry.
            </div>
            <div className="form-field full">
              <label>Reversal / Refund Reason *</label>
              <input
                required
                value={reverseReason}
                onChange={(e) => setReverseReason(e.target.value)}
              />
            </div>
            <div className="form-field full">
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <input
                  type="checkbox"
                  checked={isRefund}
                  onChange={(e) => setIsRefund(e.target.checked)}
                  style={{ width: 'auto' }}
                />
                Mark as customer refund (instead of bank/ACH reversal)
              </label>
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setReverseTarget(null)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-danger" disabled={saving}>
                {saving ? 'Reversing...' : 'Confirm Reversal'}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
