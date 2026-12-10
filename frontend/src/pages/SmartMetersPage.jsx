import { useEffect, useState } from 'react';
import { Activity, AlertTriangle, Play, Radio, RefreshCw } from 'lucide-react';
import { api } from '../api';
import { ConsumptionChart } from '../components/ConsumptionChart';
import { Modal } from '../components/Modal';
import { StatusBadge } from '../components/StatusBadge';
import { currentBillingPeriod, formatDateTime, formatKwh } from '../utils';

export function SmartMetersPage({ currentUser, onToast, onRefreshDashboard }) {
  const canMutate = ['admin', 'field_technician', 'billing_officer'].includes(currentUser.role);
  const canSimulate = ['admin', 'field_technician'].includes(currentUser.role);

  const [smartMeters, setSmartMeters] = useState([]);
  const [selectedMeterId, setSelectedMeterId] = useState('');
  const [granularity, setGranularity] = useState('hourly');
  const [series, setSeries] = useState([]);
  const [telemetry, setTelemetry] = useState([]);
  const [missing, setMissing] = useState([]);

  const [simHours, setSimHours] = useState('24');
  const [injectAnomaly, setInjectAnomaly] = useState(false);
  const [busySim, setBusySim] = useState(false);

  const [showIngest, setShowIngest] = useState(false);
  const [ingestForm, setIngestForm] = useState({
    meter_serial: '',
    register_kwh: '',
    demand_kw: '4.50',
    voltage_v: '230.50',
  });
  const [ingestErr, setIngestErr] = useState('');

  const loadData = () => {
    api
      .listMeters({ status: 'active', meter_type: 'smart_ami', page: 1, page_size: 100 })
      .then((res) => {
        setSmartMeters(res.items || []);
        if (!selectedMeterId && res.items?.length) {
          setIngestForm((prev) => ({
            ...prev,
            meter_serial: res.items[0].meter_serial,
            register_kwh: String(Number(res.items[0].last_reading_kwh) + 3.5),
          }));
        }
      })
      .catch(() => {});

    api
      .consumptionSeries({
        granularity,
        meter_id: selectedMeterId || undefined,
      })
      .then((res) => setSeries(res))
      .catch(() => {});

    api
      .listTelemetry({ meter_id: selectedMeterId || undefined, limit: 30 })
      .then((res) => setTelemetry(res))
      .catch(() => {});

    api
      .missingReadings({ stale_hours: 6 })
      .then((res) => setMissing(res))
      .catch(() => {});
  };

  useEffect(() => {
    loadData();
  }, [granularity, selectedMeterId]);

  const handleSimulate = async () => {
    setBusySim(true);
    try {
      const res = await api.simulateTelemetry({
        hours: Number(simHours),
        meter_id: selectedMeterId ? Number(selectedMeterId) : null,
        inject_drop_anomaly: injectAnomaly,
      });
      onToast(
        `Simulated ${res.inserted_count} smart meter intervals (${res.gaps_detected} gap alerts)`
      );
      loadData();
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    } finally {
      setBusySim(false);
    }
  };

  const handleRollup = async () => {
    try {
      const period = currentBillingPeriod();
      const res = await api.rollupTelemetry({
        billing_period: period,
        meter_id: selectedMeterId ? Number(selectedMeterId) : null,
      });
      onToast(`Rolled up ${res.length} monthly smart meter reading(s) for ${period}`);
      onRefreshDashboard();
    } catch (err) {
      onToast(err.message);
    }
  };

  const handleIngest = async (e) => {
    e.preventDefault();
    setIngestErr('');
    try {
      await api.ingestTelemetry({
        meter_serial: ingestForm.meter_serial,
        recorded_at: new Date().toISOString(),
        register_kwh: ingestForm.register_kwh,
        demand_kw: ingestForm.demand_kw,
        voltage_v: ingestForm.voltage_v,
        source: 'iot_push',
      });
      setShowIngest(false);
      onToast(`Telemetry ingested for ${ingestForm.meter_serial}`);
      loadData();
      onRefreshDashboard();
    } catch (err) {
      setIngestErr(err.message);
    }
  };

  return (
    <>
      <div className="toolbar">
        <div className="toolbar-left">
          <select value={selectedMeterId} onChange={(e) => setSelectedMeterId(e.target.value)}>
            <option value="">All Smart AMI Meters</option>
            {smartMeters.map((m) => (
              <option key={m.id} value={m.id}>
                {m.meter_serial} · {m.connection_account_number} ({m.customer_name})
              </option>
            ))}
          </select>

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

        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {canMutate ? (
            <>
              <button className="btn btn-secondary" onClick={handleRollup}>
                <RefreshCw size={14} /> Rollup {currentBillingPeriod()} Billing Read
              </button>
              <button
                className="btn btn-secondary"
                onClick={() => {
                  setIngestErr('');
                  setShowIngest(true);
                }}
              >
                <Radio size={14} /> Push IoT Reading
              </button>
            </>
          ) : null}
        </div>
      </div>

      {canSimulate ? (
        <div className="card" style={{ marginBottom: 18 }}>
          <div className="card-header">
            <div>
              <h3 className="card-title">Smart Meter IoT Simulator</h3>
              <p className="card-subtitle">
                Generate realistic diurnal consumption telemetry (hourly peak/off-peak + kW demand)
              </p>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <select value={simHours} onChange={(e) => setSimHours(e.target.value)}>
                <option value="12">12 Hours</option>
                <option value="24">24 Hours</option>
                <option value="48">48 Hours</option>
                <option value="168">7 Days</option>
              </select>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5 }}>
                <input
                  type="checkbox"
                  checked={injectAnomaly}
                  onChange={(e) => setInjectAnomaly(e.target.checked)}
                  style={{ width: 'auto' }}
                />
                Inject 80% drop anomaly
              </label>
              <button className="btn btn-primary" disabled={busySim} onClick={handleSimulate}>
                <Play size={14} /> {busySim ? 'Simulating...' : 'Run Simulator'}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <div className="card" style={{ marginBottom: 18 }}>
        <div className="card-body">
          <ConsumptionChart
            data={series}
            title={`Smart Meter Consumption (${granularity.toUpperCase()})`}
          />
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Recent IoT Telemetry Intervals</h3>
              <p className="card-subtitle">Timestamped AMI register pushes with peak-hour flags</p>
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Meter</th>
                  <th>Timestamp</th>
                  <th style={{ textAlign: 'right' }}>Interval</th>
                  <th style={{ textAlign: 'right' }}>Demand</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {telemetry.map((t) => (
                  <tr key={t.id}>
                    <td className="mono" style={{ fontWeight: 700 }}>{t.meter_serial}</td>
                    <td style={{ fontSize: 12 }}>{formatDateTime(t.recorded_at)}</td>
                    <td className="num" style={{ textAlign: 'right', fontWeight: 600 }}>
                      {Number(t.interval_kwh).toFixed(2)} kWh
                    </td>
                    <td className="num" style={{ textAlign: 'right' }}>
                      {Number(t.demand_kw).toFixed(2)} kW
                    </td>
                    <td>
                      {t.is_peak_hour ? (
                        <span className="badge badge-warning">Peak</span>
                      ) : (
                        <span className="badge badge-info">Off-Peak</span>
                      )}
                      {t.gap_detected ? (
                        <span className="badge badge-danger" style={{ marginLeft: 4 }}>Gap</span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Missing Telemetry Monitor</h3>
              <p className="card-subtitle">Active smart meters silent for &gt; 6 hours</p>
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Meter & Account</th>
                  <th>Customer</th>
                  <th>Last Heard</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
                {missing.length === 0 ? (
                  <tr>
                    <td colSpan={4} style={{ textAlign: 'center', color: 'var(--emerald)' }}>
                      <Activity size={14} style={{ verticalAlign: 'middle', marginRight: 6 }} />
                      All active Smart AMI meters are reporting normally!
                    </td>
                  </tr>
                ) : (
                  missing.map((m) => (
                    <tr key={m.meter_id}>
                      <td>
                        <div className="mono" style={{ fontWeight: 700 }}>{m.meter_serial}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                          {m.connection_account_number}
                        </div>
                      </td>
                      <td>{m.customer_name}</td>
                      <td style={{ fontSize: 12 }}>
                        {m.last_telemetry_at ? `${m.hours_since_last}h ago` : 'Never'}
                      </td>
                      <td><StatusBadge value={m.status} /></td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {showIngest ? (
        <Modal title="Push Smart Meter Telemetry Reading" onClose={() => setShowIngest(false)}>
          {ingestErr ? <div className="alert alert-error">{ingestErr}</div> : null}
          <form onSubmit={handleIngest} className="form-grid">
            <div className="form-field full">
              <label>Smart Meter Serial *</label>
              <select
                required
                value={ingestForm.meter_serial}
                onChange={(e) => {
                  const m = smartMeters.find((x) => x.meter_serial === e.target.value);
                  setIngestForm({
                    ...ingestForm,
                    meter_serial: e.target.value,
                    register_kwh: m ? String(Number(m.last_reading_kwh) + 3.5) : ingestForm.register_kwh,
                  });
                }}
              >
                {smartMeters.map((m) => (
                  <option key={m.id} value={m.meter_serial}>
                    {m.meter_serial} (Last: {m.last_reading_kwh} kWh)
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field">
              <label>Register Reading (kWh) *</label>
              <input
                type="number"
                step="0.01"
                required
                value={ingestForm.register_kwh}
                onChange={(e) => setIngestForm({ ...ingestForm, register_kwh: e.target.value })}
              />
            </div>
            <div className="form-field">
              <label>Instantaneous Demand (kW)</label>
              <input
                type="number"
                step="0.01"
                value={ingestForm.demand_kw}
                onChange={(e) => setIngestForm({ ...ingestForm, demand_kw: e.target.value })}
              />
            </div>
            <div className="form-field full">
              <label>Line Voltage (V)</label>
              <input
                type="number"
                step="0.1"
                value={ingestForm.voltage_v}
                onChange={(e) => setIngestForm({ ...ingestForm, voltage_v: e.target.value })}
              />
            </div>
            <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setShowIngest(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary">
                Ingest Interval
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
