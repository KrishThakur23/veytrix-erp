import { useEffect, useState } from 'react';
import { Database, RefreshCw, Server, ShieldCheck } from 'lucide-react';
import { api } from '../api';

const MODE_LABELS = {
  online: { label: 'Online database', tone: 'badge-success' },
  local: { label: 'Local database', tone: 'badge-info' },
  'local-sqlite-fallback': { label: 'Local SQLite fallback', tone: 'badge-warning' },
};

const SSL_MODES = ['require', 'verify-full', 'verify-ca', 'prefer', 'disable'];

const EMPTY_FORM = {
  url: '',
  engine: 'postgresql',
  host: '',
  port: '',
  name: '',
  user: '',
  password: '',
  sslmode: 'require',
};

function ModeBadge({ mode }) {
  const info = MODE_LABELS[mode] || { label: mode || 'Unknown', tone: 'badge-neutral' };
  return <span className={`badge ${info.tone}`}>{info.label}</span>;
}

export function SystemSettingsPage({ currentUser, onToast }) {
  const isAdmin = currentUser?.role === 'admin';
  const [info, setInfo] = useState(null);
  const [loading, setLoading] = useState(true);
  const [inputMode, setInputMode] = useState('url');
  const [form, setForm] = useState(EMPTY_FORM);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState(null);
  const [formErr, setFormErr] = useState('');

  const loadInfo = () => {
    setLoading(true);
    api
      .getDatabaseInfo()
      .then((res) => setInfo(res))
      .catch((err) => onToast(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadInfo();
  }, []);

  const handleTest = async (e) => {
    e.preventDefault();
    setFormErr('');
    setResult(null);
    setTesting(true);
    const payload =
      inputMode === 'url'
        ? { url: form.url.trim(), sslmode: form.sslmode }
        : {
            engine: form.engine,
            host: form.host.trim(),
            port: form.port ? Number(form.port) : null,
            name: form.name.trim(),
            user: form.user.trim(),
            password: form.password,
            sslmode: form.sslmode,
          };
    try {
      const res = await api.testDatabaseConnection(payload);
      setResult(res);
      onToast(res.ok ? 'Connection succeeded' : 'Connection failed');
    } catch (err) {
      setFormErr(err.message);
    } finally {
      setTesting(false);
      // Don't keep secrets in the page longer than the test needs.
      setForm((f) => ({ ...f, url: '', password: '' }));
    }
  };

  const migrations = info?.migrations;

  return (
    <>
      <div className="toolbar">
        <div className="toolbar-left">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
            <Database size={17} color="var(--accent)" />
            System Settings · Database
          </div>
        </div>
        <button className="btn btn-secondary" onClick={loadInfo} disabled={loading}>
          <RefreshCw size={15} /> Refresh
        </button>
      </div>

      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">Active Database</h3>
            <p className="card-subtitle">What this API server is connected to right now</p>
          </div>
          {info ? <ModeBadge mode={info.mode} /> : null}
        </div>
        <div className="card-body">
          {loading && !info ? <div>Loading...</div> : null}
          {info ? (
            <>
              {info.mode === 'local-sqlite-fallback' ? (
                <div className="alert alert-warning">
                  <strong>Running on the local SQLite fallback.</strong> The configured local
                  database could not be reached at startup, so data is being written to a local file.
                  {info.fallback_reason ? <div className="mono">{info.fallback_reason}</div> : null}
                </div>
              ) : null}
              <div className="table-wrap">
                <table>
                  <tbody>
                    <tr>
                      <th>Mode</th>
                      <td>
                        <ModeBadge mode={info.mode} />
                      </td>
                    </tr>
                    <tr>
                      <th>Configured via</th>
                      <td className="mono">{info.source}</td>
                    </tr>
                    <tr>
                      <th>Backend</th>
                      <td className="mono">
                        {info.backend} ({info.driver})
                      </td>
                    </tr>
                    <tr>
                      <th>Connection URL</th>
                      <td className="mono">{info.display_url}</td>
                    </tr>
                    <tr>
                      <th>Server version</th>
                      <td className="mono">{info.server_version || '—'}</td>
                    </tr>
                    {info.mode === 'online' ? (
                      <tr>
                        <th>SSL mode</th>
                        <td className="mono">{info.sslmode || 'set in URL / driver default'}</td>
                      </tr>
                    ) : null}
                    <tr>
                      <th>Migrations</th>
                      <td>
                        {migrations ? (
                          <>
                            <span className={`badge ${migrations.at_head ? 'badge-success' : 'badge-warning'}`}>
                              {migrations.at_head ? 'At head' : 'Not at head'}
                            </span>{' '}
                            <span className="mono">
                              {migrations.current_revision || 'none'} → {migrations.head_revision || '—'}
                            </span>
                            {migrations.note ? <div style={{ fontSize: 12 }}>{migrations.note}</div> : null}
                          </>
                        ) : (
                          '—'
                        )}
                      </td>
                    </tr>
                    {info.pool ? (
                      <tr>
                        <th>Connection pool</th>
                        <td className="mono">
                          {Object.entries(info.pool)
                            .map(([k, v]) => `${k}: ${v}`)
                            .join(' · ')}
                        </td>
                      </tr>
                    ) : null}
                    <tr>
                      <th>Local SQLite fallback</th>
                      <td>{info.local_fallback_enabled ? 'Enabled (development)' : 'Disabled'}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </>
          ) : null}
        </div>
      </div>

      {isAdmin ? (
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Test an online database connection</h3>
              <p className="card-subtitle">Supabase, Neon, Amazon RDS, Azure and other hosted PostgreSQL</p>
            </div>
            <Server size={18} color="var(--accent)" />
          </div>
          <div className="card-body">
            <div className="alert alert-info" style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
              <ShieldCheck size={18} />
              <div>
                <strong>Credentials are only tested, never saved.</strong> The server opens one
                connection, runs <span className="mono">SELECT 1</span> and closes it; the running app
                keeps using its current database. To switch, set{' '}
                <span className="mono">ONLINE_DATABASE_URL</span> (or{' '}
                <span className="mono">DB_HOST</span>, <span className="mono">DB_PORT</span>,{' '}
                <span className="mono">DB_NAME</span>, <span className="mono">DB_USER</span>,{' '}
                <span className="mono">DB_PASSWORD</span>) in the server&apos;s <span className="mono">.env</span>,
                run <span className="mono">alembic upgrade head</span>, and restart the API.
              </div>
            </div>

            <div className="tabs">
              <button
                type="button"
                className={`tab-btn ${inputMode === 'url' ? 'active' : ''}`}
                onClick={() => setInputMode('url')}
              >
                Connection URL
              </button>
              <button
                type="button"
                className={`tab-btn ${inputMode === 'fields' ? 'active' : ''}`}
                onClick={() => setInputMode('fields')}
              >
                Host &amp; credentials
              </button>
            </div>

            {formErr ? <div className="alert alert-error">{formErr}</div> : null}

            <form onSubmit={handleTest} className="form-grid" autoComplete="off">
              {inputMode === 'url' ? (
                <div className="form-field full">
                  <label>Connection URL *</label>
                  <input
                    type="password"
                    required
                    autoComplete="off"
                    placeholder="postgresql://user:password@host:5432/dbname"
                    value={form.url}
                    onChange={(e) => setForm({ ...form, url: e.target.value })}
                  />
                </div>
              ) : (
                <>
                  <div className="form-field">
                    <label>Database type</label>
                    <select value={form.engine} onChange={(e) => setForm({ ...form, engine: e.target.value })}>
                      <option value="postgresql">PostgreSQL</option>
                      <option value="mysql">MySQL (needs PyMySQL on the server)</option>
                    </select>
                  </div>
                  <div className="form-field">
                    <label>Host *</label>
                    <input
                      required
                      placeholder="db.example.com"
                      value={form.host}
                      onChange={(e) => setForm({ ...form, host: e.target.value })}
                    />
                  </div>
                  <div className="form-field">
                    <label>Port</label>
                    <input
                      type="number"
                      min={1}
                      max={65535}
                      placeholder={form.engine === 'mysql' ? '3306' : '5432'}
                      value={form.port}
                      onChange={(e) => setForm({ ...form, port: e.target.value })}
                    />
                  </div>
                  <div className="form-field">
                    <label>Database name *</label>
                    <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  </div>
                  <div className="form-field">
                    <label>User *</label>
                    <input
                      required
                      autoComplete="off"
                      value={form.user}
                      onChange={(e) => setForm({ ...form, user: e.target.value })}
                    />
                  </div>
                  <div className="form-field">
                    <label>Password</label>
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={form.password}
                      onChange={(e) => setForm({ ...form, password: e.target.value })}
                    />
                  </div>
                </>
              )}
              <div className="form-field">
                <label>SSL mode</label>
                <select value={form.sslmode} onChange={(e) => setForm({ ...form, sslmode: e.target.value })}>
                  {SSL_MODES.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-field full" style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10 }}>
                <button type="submit" className="btn btn-primary" disabled={testing}>
                  {testing ? 'Testing...' : 'Test Connection'}
                </button>
              </div>
            </form>

            {result ? (
              <div className={`alert ${result.ok ? 'alert-success' : 'alert-error'}`} style={{ marginTop: 14 }}>
                <strong>{result.ok ? 'Connection succeeded' : 'Connection failed'}</strong>
                {result.display_url ? <div className="mono">{result.display_url}</div> : null}
                {result.ok ? (
                  <div>
                    Server version: <span className="mono">{result.server_version || '—'}</span> · Latency:{' '}
                    <span className="mono">{result.latency_ms ?? '—'} ms</span>
                  </div>
                ) : null}
                {result.error ? <div className="mono">{result.error}</div> : null}
                <div style={{ marginTop: 6, fontSize: 12 }}>{result.message}</div>
              </div>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="alert alert-info">Only administrators can test database connections.</div>
      )}
    </>
  );
}
