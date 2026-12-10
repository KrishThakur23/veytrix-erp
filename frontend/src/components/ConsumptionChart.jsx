import { formatKwh } from '../utils';

export function ConsumptionChart({ data, title = 'Consumption Profile' }) {
  if (!data || data.length === 0) {
    return (
      <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-muted)' }}>
        No consumption interval data recorded for the selected granularity yet.
      </div>
    );
  }

  const maxKwh = Math.max(0.5, ...data.map((d) => Number(d.kwh || 0)));
  const totalKwh = data.reduce((acc, d) => acc + Number(d.kwh || 0), 0);
  const peakDemand = Math.max(0, ...data.map((d) => Number(d.peak_demand_kw || 0)));

  return (
    <div>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          marginBottom: 12,
          flexWrap: 'wrap',
          gap: 8,
        }}
      >
        <div style={{ fontWeight: 700, fontSize: 13.5 }}>{title}</div>
        <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
          Window Total: <strong>{formatKwh(totalKwh)}</strong> · Peak Demand:{' '}
          <strong className="num">{peakDemand.toFixed(2)} kW</strong>
        </div>
      </div>

      <div
        style={{
          display: 'flex',
          alignItems: 'flex-end',
          gap: data.length > 24 ? 3 : 6,
          height: 180,
          padding: '12px 10px 6px',
          background: 'var(--bg-subtle)',
          border: '1px solid var(--border)',
          borderRadius: 10,
          overflowX: 'auto',
        }}
      >
        {data.map((pt) => {
          const val = Number(pt.kwh || 0);
          const hPct = Math.max(4, Math.round((val / maxKwh) * 100));
          return (
            <div
              key={pt.bucket}
              title={`${pt.bucket}: ${val.toFixed(2)} kWh (Peak ${Number(pt.peak_demand_kw || 0).toFixed(2)} kW)`}
              style={{
                flex: '1 1 0',
                minWidth: data.length > 24 ? 10 : 22,
                height: '100%',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'flex-end',
                alignItems: 'center',
                gap: 4,
              }}
            >
              <div
                style={{
                  width: '100%',
                  maxWidth: 34,
                  height: `${hPct}%`,
                  borderRadius: '5px 5px 2px 2px',
                  background: 'linear-gradient(180deg, #0284c7 0%, #38bdf8 100%)',
                  transition: 'height 0.2s ease',
                }}
              />
            </div>
          );
        })}
      </div>

      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          fontSize: 11,
          color: 'var(--text-muted)',
          marginTop: 6,
        }}
      >
        <span className="mono">{data[0]?.bucket}</span>
        <span>{data.length} intervals</span>
        <span className="mono">{data[data.length - 1]?.bucket}</span>
      </div>
    </div>
  );
}
