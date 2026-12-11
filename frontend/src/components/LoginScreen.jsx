import { useState } from 'react';
import { Activity, BrainCircuit, Gauge, ShieldCheck, UserCheck, Zap } from 'lucide-react';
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
    <div className="login-shell">
      <section className="login-hero" aria-label="About Veytrix">
        <div className="login-brand">
          <div className="brand-icon" aria-hidden="true">
            <Zap size={18} />
          </div>
          <div>
            <div className="brand-title">Veytrix ERP 2.0</div>
            <div className="brand-sub">Intelligent Electricity Distribution Platform</div>
          </div>
        </div>

        <div className="login-hero-copy">
          <h2>Run the grid, billing and field work from one place.</h2>
          <p>
            Metering, tariffs, collections and field operations for electricity distribution
            utilities, with a full audit trail behind every change.
          </p>
          <ul className="login-features">
            <li>
              <Gauge size={16} aria-hidden="true" /> Smart-meter telemetry and monthly readings
            </li>
            <li>
              <Activity size={16} aria-hidden="true" /> Async billing cycles with live progress
            </li>
            <li>
              <BrainCircuit size={16} aria-hidden="true" /> ML anomaly detection on consumption
            </li>
            <li>
              <ShieldCheck size={16} aria-hidden="true" /> Role-based access and immutable audit log
            </li>
          </ul>
        </div>

        <div className="login-foot">Veytrix Utility Operations Suite</div>
      </section>

      <main className="login-main">
        <div className={`login-panel ${DEMO_MODE ? 'with-demo' : ''}`}>
          <div className="login-card">
            <h1>Sign in</h1>
            <p>Authenticate with your utility employee or customer self-service credentials.</p>

            {error ? (
              <div className="alert alert-error" role="alert">
                {error}
              </div>
            ) : null}

            <form onSubmit={handleSubmit} className="login-form">
              <div className="form-field">
                <label htmlFor="login-email">Email address</label>
                <input
                  id="login-email"
                  type="email"
                  required
                  autoComplete="username"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label htmlFor="login-password">Password</label>
                <input
                  id="login-password"
                  type="password"
                  required
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
              <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
                <ShieldCheck size={16} aria-hidden="true" /> {busy ? 'Authenticating...' : 'Sign In to Veytrix'}
              </button>
            </form>
          </div>

          {DEMO_MODE ? (
            <section className="demo-panel" aria-label="Demo accounts">
              <div className="demo-panel-title">
                <UserCheck size={17} aria-hidden="true" />
                Quick RBAC Role & Portal Switcher
              </div>
              <p>
                1-click sign-in (demo password: <span className="mono">{DEMO_PASSWORD}</span>) to test
                role permissions and the customer self-service portal:
              </p>

              <div className="persona-list">
                {DEMO_PERSONAS.map((p) => (
                  <button
                    key={p.email}
                    type="button"
                    className="persona-btn"
                    disabled={busy}
                    onClick={() => performLogin(p.email, DEMO_PASSWORD)}
                  >
                    <span className="persona-name">{p.label}</span>
                    <span className="persona-role">{p.role}</span>
                    <span className="badge badge-info mono">{p.badge}</span>
                  </button>
                ))}
              </div>
            </section>
          ) : null}
        </div>
      </main>
    </div>
  );
}
