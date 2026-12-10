import { useState } from 'react';
import { CheckCircle2, ArrowRight } from 'lucide-react';
import { api } from '../api';
import { currentBillingPeriod, formatCurrency, formatKwh, todayISO } from '../utils';
import { Modal } from './Modal';
import { StatusBadge } from './StatusBadge';

const STEPS = [
  '1. Customer',
  '2. Connection',
  '3. Meter',
  '4. Reading',
  '5. Bill',
  '6. Payment',
];

export function WorkflowWizardModal({ tariffs, onClose, onCompleted, onOpenInvoice, onOpenReceipt }) {
  const [step, setStep] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  // Created entities across steps
  const [customer, setCustomer] = useState(null);
  const [connection, setConnection] = useState(null);
  const [meter, setMeter] = useState(null);
  const [reading, setReading] = useState(null);
  const [bill, setBill] = useState(null);
  const [payment, setPayment] = useState(null);

  // Form states
  const [custForm, setCustForm] = useState({
    full_name: 'Maya Lin',
    email: `maya.lin.${Math.floor(Math.random() * 9000 + 1000)}@example.com`,
    phone: '+1-555-712-4890',
    national_id: `NID-${Math.floor(Math.random() * 90000 + 10000)}`,
    address: '418 Harbor View Rd',
    city: 'Northville',
    postal_code: '10104',
  });

  const [connForm, setConnForm] = useState({
    connection_type: 'residential',
    tariff_plan_id: '',
    service_address: '418 Harbor View Rd, Northville',
    feeder_zone: 'North Substation - Feeder 02',
    sanctioned_load_kw: '5.00',
  });

  const [meterForm, setMeterForm] = useState({
    meter_type: 'smart_ami',
    manufacturer: 'Landis+Gyr',
    model_number: 'E360 LTE',
    multiplier: '1.00',
    initial_reading_kwh: '1000.00',
  });

  const [readForm, setReadForm] = useState({
    billing_period: currentBillingPeriod(),
    reading_date: todayISO(),
    current_reading_kwh: '1320.00',
    reading_source: 'smart_ami',
  });

  const [payForm, setPayForm] = useState({
    amount: '',
    payment_method: 'online_upi',
    reference_number: `UPI-${Math.floor(Math.random() * 900000 + 100000)}`,
  });

  const availableTariffs = tariffs.filter((t) => t.connection_type === connForm.connection_type && t.is_active);

  const handleStepSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      if (step === 1) {
        const res = await api.createCustomer(custForm);
        setCustomer(res);
        setConnForm((prev) => ({
          ...prev,
          service_address: `${res.address}, ${res.city}`,
        }));
        setStep(2);
      } else if (step === 2) {
        const res = await api.createConnection({
          customer_id: customer.id,
          connection_type: connForm.connection_type,
          tariff_plan_id: connForm.tariff_plan_id ? Number(connForm.tariff_plan_id) : null,
          service_address: connForm.service_address,
          feeder_zone: connForm.feeder_zone,
          sanctioned_load_kw: connForm.sanctioned_load_kw,
        });
        setConnection(res);
        setStep(3);
      } else if (step === 3) {
        const res = await api.createMeter({
          connection_id: connection.id,
          meter_type: meterForm.meter_type,
          manufacturer: meterForm.manufacturer,
          model_number: meterForm.model_number,
          multiplier: meterForm.multiplier,
          initial_reading_kwh: meterForm.initial_reading_kwh,
        });
        setMeter(res);
        setReadForm((prev) => ({
          ...prev,
          current_reading_kwh: String(Number(res.last_reading_kwh) + 320),
        }));
        setStep(4);
      } else if (step === 4) {
        const res = await api.recordReading({
          meter_id: meter.id,
          billing_period: readForm.billing_period,
          reading_date: readForm.reading_date,
          current_reading_kwh: readForm.current_reading_kwh,
          reading_source: readForm.reading_source,
        });
        setReading(res);
        setStep(5);
      } else if (step === 5) {
        const res = await api.generateBill({
          meter_reading_id: reading.id,
          issue_date: todayISO(),
          due_days: 15,
        });
        setBill(res);
        setPayForm((prev) => ({ ...prev, amount: String(res.balance_due) }));
        setStep(6);
      } else if (step === 6) {
        const res = await api.recordPayment({
          customer_id: customer.id,
          bill_id: bill.id,
          amount: payForm.amount,
          payment_method: payForm.payment_method,
          reference_number: payForm.reference_number,
        });
        setPayment(res);
        setStep(7);
        onCompleted();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const liveConsumptionPreview =
    meter && Number(readForm.current_reading_kwh) >= Number(meter.last_reading_kwh)
      ? (Number(readForm.current_reading_kwh) - Number(meter.last_reading_kwh)) *
        Number(meter.multiplier)
      : 0;

  return (
    <Modal title="End-to-End Utility Billing Workflow" wide onClose={onClose}>
      <div className="stepper-bar">
        {STEPS.map((label, idx) => {
          const num = idx + 1;
          const cls = step > num ? 'done' : step === num ? 'active' : '';
          return (
            <div key={label} className={`step-chip ${cls}`}>
              {label}
            </div>
          );
        })}
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      {step <= 6 ? (
        <form onSubmit={handleStepSubmit}>
          {step === 1 ? (
            <div className="form-grid">
              <div className="form-field">
                <label>Customer Full Name *</label>
                <input
                  required
                  value={custForm.full_name}
                  onChange={(e) => setCustForm({ ...custForm, full_name: e.target.value })}
                />
              </div>
              <div className="form-field">
                <label>Email *</label>
                <input
                  type="email"
                  required
                  value={custForm.email}
                  onChange={(e) => setCustForm({ ...custForm, email: e.target.value })}
                />
              </div>
              <div className="form-field">
                <label>Phone *</label>
                <input
                  required
                  value={custForm.phone}
                  onChange={(e) => setCustForm({ ...custForm, phone: e.target.value })}
                />
              </div>
              <div className="form-field">
                <label>National / Tax ID</label>
                <input
                  value={custForm.national_id}
                  onChange={(e) => setCustForm({ ...custForm, national_id: e.target.value })}
                />
              </div>
              <div className="form-field full">
                <label>Street Address *</label>
                <input
                  required
                  value={custForm.address}
                  onChange={(e) => setCustForm({ ...custForm, address: e.target.value })}
                />
              </div>
              <div className="form-field">
                <label>City *</label>
                <input
                  required
                  value={custForm.city}
                  onChange={(e) => setCustForm({ ...custForm, city: e.target.value })}
                />
              </div>
              <div className="form-field">
                <label>Postal Code *</label>
                <input
                  required
                  value={custForm.postal_code}
                  onChange={(e) => setCustForm({ ...custForm, postal_code: e.target.value })}
                />
              </div>
            </div>
          ) : null}

          {step === 2 ? (
            <>
              <div className="alert alert-info">
                Customer registered: <strong>{customer.full_name}</strong> ({customer.customer_code})
              </div>
              <div className="form-grid">
                <div className="form-field">
                  <label>Connection Type *</label>
                  <select
                    value={connForm.connection_type}
                    onChange={(e) =>
                      setConnForm({ ...connForm, connection_type: e.target.value, tariff_plan_id: '' })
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
                    value={connForm.tariff_plan_id}
                    onChange={(e) => setConnForm({ ...connForm, tariff_plan_id: e.target.value })}
                  >
                    <option value="">Default Active Tariff</option>
                    {availableTariffs.map((t) => (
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
                    value={connForm.service_address}
                    onChange={(e) => setConnForm({ ...connForm, service_address: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label>Substation / Feeder Zone *</label>
                  <input
                    required
                    value={connForm.feeder_zone}
                    onChange={(e) => setConnForm({ ...connForm, feeder_zone: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label>Sanctioned Load (kW) *</label>
                  <input
                    type="number"
                    step="0.5"
                    min="1"
                    required
                    value={connForm.sanctioned_load_kw}
                    onChange={(e) => setConnForm({ ...connForm, sanctioned_load_kw: e.target.value })}
                  />
                </div>
              </div>
            </>
          ) : null}

          {step === 3 ? (
            <>
              <div className="alert alert-info">
                Connection provisioned: <strong className="mono">{connection.account_number}</strong> (
                {connection.tariff_code})
              </div>
              <div className="form-grid">
                <div className="form-field">
                  <label>Meter Type *</label>
                  <select
                    value={meterForm.meter_type}
                    onChange={(e) => setMeterForm({ ...meterForm, meter_type: e.target.value })}
                  >
                    <option value="smart_ami">Smart AMI Meter</option>
                    <option value="single_phase">Single Phase</option>
                    <option value="three_phase">Three Phase</option>
                  </select>
                </div>
                <div className="form-field">
                  <label>CT Multiplier *</label>
                  <input
                    type="number"
                    step="0.5"
                    min="1"
                    required
                    value={meterForm.multiplier}
                    onChange={(e) => setMeterForm({ ...meterForm, multiplier: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label>Manufacturer</label>
                  <input
                    value={meterForm.manufacturer}
                    onChange={(e) => setMeterForm({ ...meterForm, manufacturer: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label>Initial Meter Register (kWh) *</label>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    required
                    value={meterForm.initial_reading_kwh}
                    onChange={(e) =>
                      setMeterForm({ ...meterForm, initial_reading_kwh: e.target.value })
                    }
                  />
                </div>
              </div>
            </>
          ) : null}

          {step === 4 ? (
            <>
              <div className="alert alert-info">
                Meter installed: <strong className="mono">{meter.meter_serial}</strong> · Previous register:{' '}
                <strong className="mono">{meter.last_reading_kwh} kWh</strong> (Multiplier:{' '}
                {meter.multiplier}x)
              </div>
              <div className="form-grid">
                <div className="form-field">
                  <label>Billing Period (YYYY-MM) *</label>
                  <input
                    required
                    pattern="\d{4}-(0[1-9]|1[0-2])"
                    value={readForm.billing_period}
                    onChange={(e) => setReadForm({ ...readForm, billing_period: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label>Reading Date *</label>
                  <input
                    type="date"
                    required
                    value={readForm.reading_date}
                    onChange={(e) => setReadForm({ ...readForm, reading_date: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label>Current Meter Register (kWh) *</label>
                  <input
                    type="number"
                    step="0.01"
                    required
                    value={readForm.current_reading_kwh}
                    onChange={(e) =>
                      setReadForm({ ...readForm, current_reading_kwh: e.target.value })
                    }
                  />
                </div>
                <div className="form-field">
                  <label>Calculated Consumption</label>
                  <div
                    style={{
                      padding: '8px 12px',
                      borderRadius: 6,
                      background: 'var(--emerald-soft)',
                      color: '#065f46',
                      fontWeight: 700,
                    }}
                  >
                    {formatKwh(liveConsumptionPreview)}
                  </div>
                </div>
              </div>
            </>
          ) : null}

          {step === 5 ? (
            <div className="card" style={{ marginBottom: 14 }}>
              <div className="card-body">
                <h4 style={{ margin: '0 0 10px' }}>Ready to Generate Monthly Invoice</h4>
                <div style={{ display: 'grid', gap: 6, fontSize: 13.5 }}>
                  <div>
                    Customer: <strong>{customer.full_name}</strong> ({customer.customer_code})
                  </div>
                  <div>
                    Connection: <strong className="mono">{connection.account_number}</strong> · Tariff:{' '}
                    <strong>{connection.tariff_name}</strong>
                  </div>
                  <div>
                    Meter Reading: <span className="mono">{reading.previous_reading_kwh}</span> →{' '}
                    <span className="mono">{reading.current_reading_kwh}</span> ={' '}
                    <strong>{formatKwh(reading.consumption_kwh)}</strong>
                  </div>
                </div>
              </div>
            </div>
          ) : null}

          {step === 6 ? (
            <>
              <div className="alert alert-success">
                Invoice <strong className="mono">{bill.invoice_number}</strong> generated for{' '}
                <strong>{formatCurrency(bill.total_amount)}</strong> (Energy:{' '}
                {formatCurrency(bill.energy_charge)} + Fixed: {formatCurrency(bill.fixed_charge)} +
                Fuel: {formatCurrency(bill.fuel_adjustment_charge)} + Tax:{' '}
                {formatCurrency(bill.tax_amount)})
              </div>
              <div className="form-grid">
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
                    <option value="online_upi">Online / UPI</option>
                    <option value="bank_transfer">Bank Transfer</option>
                    <option value="card">Card</option>
                    <option value="cash">Cash</option>
                    <option value="check">Check</option>
                  </select>
                </div>
                <div className="form-field full">
                  <label>Transaction Reference</label>
                  <input
                    value={payForm.reference_number}
                    onChange={(e) => setPayForm({ ...payForm, reference_number: e.target.value })}
                  />
                </div>
              </div>
            </>
          ) : null}

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 18 }}>
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy
                ? 'Processing...'
                : step === 1
                ? 'Register Customer'
                : step === 2
                ? 'Provision Connection'
                : step === 3
                ? 'Install Meter'
                : step === 4
                ? 'Record Reading & Consumption'
                : step === 5
                ? 'Generate Monthly Bill'
                : 'Record Payment & Update Account'}{' '}
              <ArrowRight size={15} />
            </button>
          </div>
        </form>
      ) : (
        <div style={{ textAlign: 'center', padding: '12px 6px' }}>
          <CheckCircle2 size={44} color="#059669" style={{ marginBottom: 8 }} />
          <h3 style={{ margin: '0 0 6px' }}>Workflow Complete — Account Updated!</h3>
          <p style={{ color: 'var(--text-secondary)', margin: '0 0 18px' }}>
            Receipt <strong className="mono">{payment.receipt_number}</strong> recorded for{' '}
            <strong>{formatCurrency(payment.amount)}</strong> against invoice{' '}
            <strong className="mono">{bill.invoice_number}</strong>.
          </p>
          <div style={{ display: 'flex', justifyContent: 'center', gap: 10, flexWrap: 'wrap' }}>
            <StatusBadge value="paid" />
            <button className="btn btn-secondary" onClick={() => onOpenInvoice(bill.id)}>
              View Printable Invoice
            </button>
            <button className="btn btn-primary" onClick={() => onOpenReceipt(payment.id)}>
              View Printable Receipt
            </button>
            <button className="btn btn-emerald" onClick={onClose}>
              Done
            </button>
          </div>
        </div>
      )}
    </Modal>
  );
}
