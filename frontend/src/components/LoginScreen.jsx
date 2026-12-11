import { useState } from 'react';
import { ShieldCheck, Zap, UserCheck } from 'lucide-react';
import { api, setAuthToken } from '../api';

// The one-click personas and the shared demo password are only shown in local
// development (`npm run dev`) or when a build sets VITE_DEMO_MODE=true. A production
// build no longer advertises working credentials on its sign-in page.
const DEMO_MODE = import.meta.env.DEV || import.meta.env.VITE_DEMO_MODE === 'true';
const DEMO_PASSWORD = 'Veytrix2026!';

const DEMO_PERSONAS = [
  {
    label: 'System Admin',
    role: 'Complete access + Users/RBAC',
    email: 'admin@veytrix.local',
    badge: 'admin',
  },
  {
    label: 'Billing Officer',
    role: 'Tariffs, Async Cycles, Adjustments',
    email: 'billing@veytrix.local',
    badge: 'billing_officer',
  },
  {
    label: 'Field Technician',
    role: 'Meters, Smart Telemetry, Work Orders',
    email: 'tech@veytrix.local',
    badge: 'field_technician',
  },
  {
    label: 'Cashier',
    role: 'Payments, Receipts, Reconciliation',
    email: 'cashier@veytrix.local',
    badge: 'cashier',
  },
  {
    label: 'Internal Auditor',
    role: 'Read-only + Immutable Audit Trail',
    email: 'auditor@veytrix.local',
    badge: 'auditor',
  },
  {
    label: 'Customer Portal (Elena)',
    role: 'Self-Service Consumption, Bills & Pay',
    email: 'elena.rostova@example.com',
    badge: 'customer',
  },
];

export function LoginScreen({ onLoggedIn }) {
  const [email, setEmail] = useState(DEMO_MODE ? 'admin@veytrix.local' : '');
  const [password, setPassword] = useState(DEMO_MODE ? DEMO_PASSWORD : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const performLogin = async (loginEmail, loginPass) => {
    setBusy(true);
    setError('');
    try {
      const res = await api.login({ email: loginEmail, password: loginPass });
      setAuthToken(res.access_token);
      onLoggedIn(res.user);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    performLogin(email, password);
  };

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'grid',
        placeItems: 'center',
        background: 'linear-gradient(135deg, #0d1b2a 0%, #16324f 55%, #0f172a 100%)',
        padding: 20,
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: DEMO_MODE ? 920 : 460,
          background: '#ffffff',
          borderRadius: 16,
          boxShadow: '0 24px 60px rgba(0,0,0,0.32)',
          display: 'grid',
          gridTemplateColumns: DEMO_MODE ? 'repeat(auto-fit, minmax(320px, 1fr))' : '1fr',
          overflow: 'hidden',
        }}
      >
        <div style={{ padding: 32, borderRight: DEMO_MODE ? '1px solid var(--border)' : 'none' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 18 }}>
            <div className="brand-icon">
              <Zap size={20} />
            </div>
            <div>
              <div style={{ fontSize: 18, fontWeight: 700 }}>Veytrix ERP 2.0</div>
              <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                Intelligent Electricity Distribution Platform
              </div>
            </div>
          </div>

          <h2 style={{ margin: '0 0 6px', fontSize: 20 }}>Sign In</h2>
          <p style={{ margin: '0 0 18px', fontSize: 13, color: 'var(--text-secondary)' }}>
            Authenticate with your utility employee or customer self-service credentials.
          </p>

          {error ? <div className="alert alert-error">{error}</div> : null}

          <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 14 }}>
            <div className="form-field">
              <label>Email Address</label>
              <input
                type="email"
                required
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label>Password</label>
              <input
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <ShieldCheck size={16} /> {busy ? 'Authenticating...' : 'Sign In to Veytrix'}
            </button>
          </form>
        </div>

        {DEMO_MODE ? (
        <div style={{ padding: 28, background: 'var(--bg-subtle)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 700, marginBottom: 6 }}>
            <UserCheck size={17} color="var(--accent)" />
            Quick RBAC Role & Portal Switcher
          </div>
          <p style={{ margin: '0 0 14px', fontSize: 12.5, color: 'var(--text-secondary)' }}>
            1-click sign-in (demo password: <span className="mono">{DEMO_PASSWORD}</span>) to test
            role permissions and the customer self-service portal:
          </p>

          <div style={{ display: 'grid', gap: 8 }}>
            {DEMO_PERSONAS.map((p) => (
              <button
                key={p.email}
                type="button"
                disabled={busy}
                onClick={() => performLogin(p.email, DEMO_PASSWORD)}
                style={{
                  textAlign: 'left',
                  padding: '10px 12px',
                  borderRadius: 10,
                  border: '1px solid var(--border)',
                  background: '#ffffff',
                  cursor: 'pointer',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 10,
                }}
              >
                <div>
                  <div style={{ fontWeight: 700, fontSize: 13 }}>{p.label}</div>
                  <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{p.role}</div>
                </div>
                <span className="badge badge-info mono">{p.badge}</span>
              </button>
            ))}
          </div>
        </div>
        ) : null}
      </div>
    </div>
  );
}
