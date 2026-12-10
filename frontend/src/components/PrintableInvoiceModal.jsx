import { useEffect, useState } from 'react';
import { CreditCard, Printer } from 'lucide-react';
import { api } from '../api';
import { formatCurrency, formatDate, formatKwh, labelize } from '../utils';
import { Modal } from './Modal';
import { StatusBadge } from './StatusBadge';

export function PrintableInvoiceModal({ billId, onClose, onRecordPayment }) {
  const [doc, setDoc] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    setError('');
    api
      .getInvoice(billId)
      .then((res) => {
        if (active) setDoc(res);
      })
      .catch((err) => {
        if (active) setError(err.message);
      });
    return () => {
      active = false;
    };
  }, [billId]);

  const bill = doc?.bill;
  const customer = doc?.customer;
  const connection = doc?.connection;

  return (
    <Modal
      title={bill ? `Electricity Invoice ${bill.invoice_number}` : 'Electricity Invoice'}
      wide
      onClose={onClose}
      footer={
        <>
          {bill && Number(bill.balance_due) > 0 && bill.status !== 'void' && onRecordPayment ? (
            <button
              className="btn btn-emerald"
              onClick={() => onRecordPayment(bill)}
            >
              <CreditCard size={15} /> Record Payment
            </button>
          ) : null}
          <button className="btn btn-primary" onClick={() => window.print()} disabled={!doc}>
            <Printer size={15} /> Print / Save PDF
          </button>
          <button className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      {error ? <div className="alert alert-error">{error}</div> : null}
      {!doc && !error ? <p>Loading invoice document...</p> : null}
      {doc && bill && customer && connection ? (
        <div className="doc-sheet">
          <div className="doc-top">
            <div>
              <h2 style={{ margin: 0, fontSize: 20 }}>{doc.utility_name}</h2>
              <div style={{ color: 'var(--text-secondary)', fontSize: 12.5, marginTop: 4 }}>
                {doc.utility_address}
                <br />
                Utility Tax ID: <span className="mono">{doc.utility_tax_id}</span>
              </div>
            </div>
            <div style={{ textAlign: 'right' }}>
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', color: 'var(--text-muted)' }}>
                Monthly Electricity Tax Invoice
              </div>
              <div className="mono" style={{ fontSize: 18, fontWeight: 700, marginTop: 2 }}>
                {bill.invoice_number}
              </div>
              <div style={{ marginTop: 6 }}>
                <StatusBadge value={bill.status} />
              </div>
            </div>
          </div>

          <div className="doc-meta-grid">
            <div>
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', color: 'var(--text-muted)' }}>
                Billed Customer
              </div>
              <div style={{ fontWeight: 700, marginTop: 4 }}>{customer.full_name}</div>
              <div className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                {customer.customer_code}
              </div>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 2 }}>
                {connection.service_address}
                <br />
                {customer.email} · {customer.phone}
              </div>
            </div>

            <div>
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', color: 'var(--text-muted)' }}>
                Connection & Metering Summary
              </div>
              <div style={{ fontSize: 12.5, marginTop: 4, display: 'grid', gap: 3 }}>
                <div>
                  Account: <strong className="mono">{connection.account_number}</strong> ({labelize(connection.connection_type)})
                </div>
                <div>
                  Tariff: <strong>{bill.tariff_name}</strong> | Meter:{' '}
                  <span className="mono">{bill.meter_serial || '—'}</span>
                </div>
                <div>
                  Period: <strong className="mono">{bill.billing_period}</strong> | Issue: {formatDate(bill.issue_date)} | Due: {formatDate(bill.due_date)}
                </div>
                <div>
                  Register: <span className="mono">{bill.previous_reading_kwh}</span> →{' '}
                  <span className="mono">{bill.current_reading_kwh}</span> ({' '}
                  <strong>{formatKwh(bill.consumption_kwh)}</strong>)
                </div>
              </div>
            </div>
          </div>

          <table>
            <thead>
              <tr>
                <th>Charge Component</th>
                <th>Description</th>
                <th style={{ textAlign: 'right' }}>Qty / Units</th>
                <th style={{ textAlign: 'right' }}>Rate</th>
                <th style={{ textAlign: 'right' }}>Amount</th>
              </tr>
            </thead>
            <tbody>
              {bill.line_items.map((item) => (
                <tr key={item.id}>
                  <td>{labelize(item.line_type)}</td>
                  <td>{item.description}</td>
                  <td className="num" style={{ textAlign: 'right' }}>
                    {Number(item.quantity).toFixed(2)}
                  </td>
                  <td className="num" style={{ textAlign: 'right' }}>
                    ${Number(item.unit_rate).toFixed(4)}
                  </td>
                  <td className="num" style={{ textAlign: 'right', fontWeight: 600 }}>
                    {formatCurrency(item.amount)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="doc-totals">
            <div className="doc-totals-row">
              <span>Subtotal (Before Tax)</span>
              <span className="num">{formatCurrency(bill.subtotal)}</span>
            </div>
            <div className="doc-totals-row">
              <span>Utility Tax ({Number(bill.tax_rate_percent).toFixed(2)}%)</span>
              <span className="num">{formatCurrency(bill.tax_amount)}</span>
            </div>
            <div className="doc-totals-row">
              <span>Total Billed Amount</span>
              <span className="num" style={{ fontWeight: 700 }}>{formatCurrency(bill.total_amount)}</span>
            </div>
            <div className="doc-totals-row" style={{ color: 'var(--emerald)' }}>
              <span>Credit & Payments Applied</span>
              <span className="num">−{formatCurrency(bill.amount_paid)}</span>
            </div>
            <div className="doc-totals-row grand">
              <span>Balance Due</span>
              <span className="num">{formatCurrency(bill.balance_due)}</span>
            </div>
          </div>
        </div>
      ) : null}
    </Modal>
  );
}
