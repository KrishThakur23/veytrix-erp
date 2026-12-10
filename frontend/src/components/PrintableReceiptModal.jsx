import { useEffect, useState } from 'react';
import { Printer } from 'lucide-react';
import { api } from '../api';
import { formatCurrency, formatDateTime, labelize } from '../utils';
import { Modal } from './Modal';

export function PrintableReceiptModal({ paymentId, onClose }) {
  const [doc, setDoc] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    api
      .getReceipt(paymentId)
      .then((res) => {
        if (active) setDoc(res);
      })
      .catch((err) => {
        if (active) setError(err.message);
      });
    return () => {
      active = false;
    };
  }, [paymentId]);

  const payment = doc?.payment;
  const customer = doc?.customer;

  return (
    <Modal
      title={payment ? `Payment Receipt ${payment.receipt_number}` : 'Payment Receipt'}
      onClose={onClose}
      footer={
        <>
          <button className="btn btn-primary" onClick={() => window.print()} disabled={!doc}>
            <Printer size={15} /> Print / Save Receipt
          </button>
          <button className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      {error ? <div className="alert alert-error">{error}</div> : null}
      {!doc && !error ? <p>Loading payment receipt...</p> : null}
      {doc && payment && customer ? (
        <div className="doc-sheet">
          <div className="doc-top">
            <div>
              <h2 style={{ margin: 0, fontSize: 19 }}>{doc.utility_name}</h2>
              <div style={{ color: 'var(--text-secondary)', fontSize: 12, marginTop: 4 }}>
                {doc.utility_address}
                <br />
                Tax ID: <span className="mono">{doc.utility_tax_id}</span>
              </div>
            </div>
            <div style={{ textAlign: 'right' }}>
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', color: 'var(--emerald)' }}>
                Official Payment Receipt
              </div>
              <div className="mono" style={{ fontSize: 17, fontWeight: 700, marginTop: 2 }}>
                {payment.receipt_number}
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                {formatDateTime(payment.paid_at)}
              </div>
            </div>
          </div>

          <div className="doc-meta-grid">
            <div>
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', color: 'var(--text-muted)' }}>
                Received From
              </div>
              <div style={{ fontWeight: 700, marginTop: 4 }}>{customer.full_name}</div>
              <div className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                {customer.customer_code}
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                {customer.address}, {customer.city}
              </div>
            </div>
            <div>
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', color: 'var(--text-muted)' }}>
                Payment Details
              </div>
              <div style={{ fontSize: 12.5, marginTop: 4, display: 'grid', gap: 3 }}>
                <div>
                  Method: <strong>{labelize(payment.payment_method)}</strong>
                </div>
                <div>
                  Reference: <span className="mono">{payment.reference_number || 'N/A'}</span>
                </div>
                <div>
                  Cashier / Source: <strong>{payment.recorded_by}</strong>
                </div>
              </div>
            </div>
          </div>

          <table>
            <thead>
              <tr>
                <th>Invoice Number</th>
                <th>Billing Period</th>
                <th style={{ textAlign: 'right' }}>Allocated Amount</th>
              </tr>
            </thead>
            <tbody>
              {payment.allocations.length === 0 ? (
                <tr>
                  <td colSpan={3} style={{ color: 'var(--text-muted)', textAlign: 'center' }}>
                    Full amount added to customer account credit balance (no open invoices).
                  </td>
                </tr>
              ) : (
                payment.allocations.map((a) => (
                  <tr key={a.id}>
                    <td className="mono">{a.invoice_number}</td>
                    <td className="mono">{a.billing_period}</td>
                    <td className="num" style={{ textAlign: 'right', fontWeight: 600 }}>
                      {formatCurrency(a.allocated_amount)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>

          <div className="doc-totals">
            <div className="doc-totals-row">
              <span>Amount Received</span>
              <span className="num" style={{ fontWeight: 700 }}>{formatCurrency(payment.amount)}</span>
            </div>
            <div className="doc-totals-row">
              <span>Applied to Invoices</span>
              <span className="num">{formatCurrency(payment.allocated_amount)}</span>
            </div>
            <div className="doc-totals-row">
              <span>Added to Account Credit</span>
              <span className="num">{formatCurrency(payment.unapplied_credit)}</span>
            </div>
            <div className="doc-totals-row grand">
              <span>Remaining Account Balance</span>
              <span className="num">{formatCurrency(doc.remaining_outstanding_balance)}</span>
            </div>
          </div>
        </div>
      ) : null}
    </Modal>
  );
}
