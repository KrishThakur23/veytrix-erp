import { formatKwh } from '../utils';

export function ConsumptionChart({ data, title = 'Consumption Profile' }) {
  if (!data || data.length === 0) {
    return (
      <div className="empty-state">
        No consumption interval data recorded for the selected granularity yet.
      </div>
    );
  }

  const maxKwh = Math.max(0.5, ...data.map((d) => Number(d.kwh || 0)));
  const totalKwh = data.reduce((acc, d) => acc + Number(d.kwh || 0), 0);
  const peakDemand = Math.max(0, ...data.map((d) => Number(d.peak_demand_kw || 0)));
  const dense = data.length > 24;

  return (
    <div>
      <div className="chart-head">
        <div className="fw-700">{title}</div>
        <div className="text-sm text-secondary">
          Window Total: <strong>{formatKwh(totalKwh)}</strong> · Peak Demand:{' '}
          <strong className="num">{peakDemand.toFixed(2)} kW</strong>
        </div>
      </div>

      <div
        className={`bar-chart ${dense ? 'dense' : ''}`}
        role="img"
        aria-label={`${title}: ${data.length} intervals, total ${formatKwh(totalKwh)}, peak demand ${peakDemand.toFixed(2)} kW`}
      >
        {data.map((pt) => {
          const val = Number(pt.kwh || 0);
          const hPct = Math.max(4, Math.round((val / maxKwh) * 100));
          return (
            <div
              key={pt.bucket}
              className="bar-chart-col"
              title={`${pt.bucket}: ${val.toFixed(2)} kWh (Peak ${Number(pt.peak_demand_kw || 0).toFixed(2)} kW)`}
            >
              <div className="bar-chart-bar" style={{ height: `${hPct}%` }} />
            </div>
          );
        })}
      </div>

      <div className="chart-axis">
        <span className="mono">{data[0]?.bucket}</span>
        <span>{data.length} intervals</span>
        <span className="mono">{data[data.length - 1]?.bucket}</span>
      </div>
    </div>
  );
}
