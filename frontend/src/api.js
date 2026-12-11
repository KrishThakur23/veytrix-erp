const BASE_URL = import.meta.env.VITE_API_BASE_URL || '';
const TOKEN_KEY = 'veytrix_erp_token';

let onUnauthorizedCallback = null;

export function setUnauthorizedHandler(cb) {
  onUnauthorizedCallback = cb;
}

export function getAuthToken() {
  return localStorage.getItem(TOKEN_KEY) || '';
}

export function setAuthToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export function getEventStreamUrl() {
  const token = getAuthToken();
  return `${BASE_URL}/api/v1/events/stream?token=${encodeURIComponent(token)}`;
}

function buildQuery(params = {}) {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      qs.set(key, String(value));
    }
  });
  const str = qs.toString();
  return str ? `?${str}` : '';
}

async function request(path, options = {}) {
  const token = getAuthToken();
  const isFormData = options.body instanceof FormData;
  const headers = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };

  const res = await fetch(`${BASE_URL}${path}`, {
    ...options,
    headers,
  });

  if (res.status === 401 && !path.includes('/auth/login')) {
    setAuthToken('');
    if (onUnauthorizedCallback) onUnauthorizedCallback();
  }

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === 'string') {
        message = body.detail;
      } else if (Array.isArray(body?.detail)) {
        message = body.detail
          .map((d) => `${d.loc?.slice(1).join('.') || 'field'}: ${d.msg}`)
          .join('; ');
      }
    } catch {
      // ignore
    }
    throw new Error(message);
  }

  return res.json();
}

// Inspection photos need the bearer token, which a plain <a href> can't send. Fetch the
// file with the token and open it from a temporary blob URL instead.
export async function openProtectedFile(path) {
  if (!path || !path.startsWith('/api/')) throw new Error('Invalid file link.');
  const token = getAuthToken();
  const res = await fetch(`${BASE_URL}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (res.status === 401) {
    setAuthToken('');
    if (onUnauthorizedCallback) onUnauthorizedCallback();
  }
  if (!res.ok) throw new Error(`Could not open file (${res.status})`);
  const blobUrl = URL.createObjectURL(await res.blob());
  window.open(blobUrl, '_blank', 'noopener');
  setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
}

export const api = {
  health: () => request('/health'),

  // Auth & RBAC
  login: (data) => request('/api/v1/auth/login', { method: 'POST', body: JSON.stringify(data) }),
  me: () => request('/api/v1/auth/me'),
  listUsers: (params) => request(`/api/v1/users${buildQuery(params)}`),
  createUser: (data) => request('/api/v1/users', { method: 'POST', body: JSON.stringify(data) }),
  updateUser: (id, data) =>
    request(`/api/v1/users/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),

  // Audit
  listAuditLogs: (params) => request(`/api/v1/audit-logs${buildQuery(params)}`),

  // Dashboard
  dashboardSummary: (params) => request(`/api/v1/dashboard/summary${buildQuery(params)}`),

  // Customers
  listCustomers: (params) => request(`/api/v1/customers${buildQuery(params)}`),
  getCustomerAccount: (id) => request(`/api/v1/customers/${id}`),
  createCustomer: (data) =>
    request('/api/v1/customers', { method: 'POST', body: JSON.stringify(data) }),
  updateCustomer: (id, data) =>
    request(`/api/v1/customers/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),

  // Connections
  listConnections: (params) => request(`/api/v1/connections${buildQuery(params)}`),
  getConnection: (id) => request(`/api/v1/connections/${id}`),
  createConnection: (data) =>
    request('/api/v1/connections', { method: 'POST', body: JSON.stringify(data) }),
  disconnectConnection: (id, data) =>
    request(`/api/v1/connections/${id}/disconnect`, { method: 'POST', body: JSON.stringify(data) }),
  reconnectConnection: (id, data) =>
    request(`/api/v1/connections/${id}/reconnect`, { method: 'POST', body: JSON.stringify(data) }),
  closeConnection: (id, data) =>
    request(`/api/v1/connections/${id}/close`, { method: 'POST', body: JSON.stringify(data) }),
  changeConnectionTariff: (id, data) =>
    request(`/api/v1/connections/${id}/tariff`, { method: 'PATCH', body: JSON.stringify(data) }),

  // Meters & Readings
  listMeters: (params) => request(`/api/v1/meters${buildQuery(params)}`),
  createMeter: (data) =>
    request('/api/v1/meters', { method: 'POST', body: JSON.stringify(data) }),
  assignMeter: (id, data) =>
    request(`/api/v1/meters/${id}/assign`, { method: 'POST', body: JSON.stringify(data) }),
  unassignMeter: (id, markFaulty = false) =>
    request(`/api/v1/meters/${id}/unassign?mark_faulty=${markFaulty}`, { method: 'POST' }),
  listReadings: (params) => request(`/api/v1/meters/readings${buildQuery(params)}`),
  recordReading: (data) =>
    request('/api/v1/meters/readings', { method: 'POST', body: JSON.stringify(data) }),

  // Smart Meters & Telemetry
  listTelemetry: (params) => request(`/api/v1/smart-meters/telemetry${buildQuery(params)}`),
  ingestTelemetry: (data) =>
    request('/api/v1/smart-meters/ingest', { method: 'POST', body: JSON.stringify(data) }),
  simulateTelemetry: (data) =>
    request('/api/v1/smart-meters/simulate', { method: 'POST', body: JSON.stringify(data) }),
  rollupTelemetry: (data) =>
    request('/api/v1/smart-meters/rollup-monthly', { method: 'POST', body: JSON.stringify(data) }),
  consumptionSeries: (params) =>
    request(`/api/v1/smart-meters/consumption-series${buildQuery(params)}`),
  missingReadings: (params) =>
    request(`/api/v1/smart-meters/missing-readings${buildQuery(params)}`),

  // Anomalies
  listAnomalies: (params) => request(`/api/v1/anomalies${buildQuery(params)}`),
  scanAnomalies: () => request('/api/v1/anomalies/scan', { method: 'POST' }),
  updateAnomaly: (id, data) =>
    request(`/api/v1/anomalies/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  createWorkOrderFromAnomaly: (id, technicianId = null) =>
    request(
      `/api/v1/anomalies/${id}/create-work-order${buildQuery({ technician_id: technicianId })}`,
      { method: 'POST' }
    ),

  // Field Work Orders
  listWorkOrders: (params) => request(`/api/v1/field-ops/work-orders${buildQuery(params)}`),
  createWorkOrder: (data) =>
    request('/api/v1/field-ops/work-orders', { method: 'POST', body: JSON.stringify(data) }),
  updateWorkOrder: (id, data) =>
    request(`/api/v1/field-ops/work-orders/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  uploadWorkOrderPhoto: (id, file) => {
    const fd = new FormData();
    fd.append('file', file);
    return request(`/api/v1/field-ops/work-orders/${id}/photos`, { method: 'POST', body: fd });
  },

  // Billing & Tariffs
  listTariffs: (params) => request(`/api/v1/billing/tariffs${buildQuery(params)}`),
  createTariff: (data) =>
    request('/api/v1/billing/tariffs', { method: 'POST', body: JSON.stringify(data) }),
  createTariffVersion: (id, data) =>
    request(`/api/v1/billing/tariffs/${id}/new-version`, { method: 'POST', body: JSON.stringify(data) }),
  updateTariff: (id, data) =>
    request(`/api/v1/billing/tariffs/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  listBills: (params) => request(`/api/v1/billing/bills${buildQuery(params)}`),
  generateBill: (data) =>
    request('/api/v1/billing/generate', { method: 'POST', body: JSON.stringify(data) }),
  generateBillingCycle: (data) =>
    request('/api/v1/billing/generate-cycle', { method: 'POST', body: JSON.stringify(data) }),
  generateEstimatedBills: (data) =>
    request('/api/v1/billing/generate-estimated', { method: 'POST', body: JSON.stringify(data) }),
  markOverdue: () => request('/api/v1/billing/mark-overdue', { method: 'POST' }),
  getInvoice: (id) => request(`/api/v1/billing/bills/${id}/invoice`),
  adjustBill: (id, data) =>
    request(`/api/v1/billing/bills/${id}/adjust`, { method: 'POST', body: JSON.stringify(data) }),
  voidBill: (id) => request(`/api/v1/billing/bills/${id}/void`, { method: 'POST' }),

  // Async Jobs
  listJobs: () => request('/api/v1/jobs'),
  getJob: (id) => request(`/api/v1/jobs/${id}`),
  startAsyncBillingJob: (data) =>
    request('/api/v1/jobs/billing-cycle', { method: 'POST', body: JSON.stringify(data) }),
  retryBillingJob: (id) => request(`/api/v1/jobs/${id}/retry-failed`, { method: 'POST' }),

  // Payments & Reconciliation
  listPayments: (params) => request(`/api/v1/payments${buildQuery(params)}`),
  recordPayment: (data, idempotencyKey = null) =>
    request('/api/v1/payments', {
      method: 'POST',
      headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {},
      body: JSON.stringify(data),
    }),
  reversePayment: (id, data) =>
    request(`/api/v1/payments/${id}/reverse`, { method: 'POST', body: JSON.stringify(data) }),
  getReceipt: (id) => request(`/api/v1/payments/${id}/receipt`),
  getReconciliation: (params) => request(`/api/v1/payments/reconciliation${buildQuery(params)}`),
  createReconciliationBatch: (data) =>
    request('/api/v1/payments/reconciliation/batches', { method: 'POST', body: JSON.stringify(data) }),

  // System administration (database)
  getDatabaseInfo: () => request('/api/v1/system/database'),
  // Credentials are only tested server-side; they are never stored.
  testDatabaseConnection: (data) =>
    request('/api/v1/system/database/test', { method: 'POST', body: JSON.stringify(data) }),
};

// SAP IS-U integration & IS-U style processes
export const sapIsuApi = {
  status: (params) => request(`/api/v1/sap-isu/status${buildQuery(params)}`),
  listLinks: (params) => request(`/api/v1/sap-isu/links${buildQuery(params)}`),
  listSyncJobs: (params) => request(`/api/v1/sap-isu/sync-jobs${buildQuery(params)}`),
  requestSync: (entityType, entityId, processNow = false) =>
    request(
      `/api/v1/sap-isu/sync/${encodeURIComponent(entityType)}/${entityId}${buildQuery({ process_now: processNow })}`,
      { method: 'POST' }
    ),
  processQueue: (limit = 50) =>
    request(`/api/v1/sap-isu/sync-jobs/process${buildQuery({ limit })}`, { method: 'POST' }),
  retryJob: (id) => request(`/api/v1/sap-isu/sync-jobs/${id}/retry`, { method: 'POST' }),
  runDunning: (data = {}) =>
    request('/api/v1/sap-isu/dunning/run', { method: 'POST', body: JSON.stringify(data) }),
  listDunningNotices: (params) => request(`/api/v1/sap-isu/dunning/notices${buildQuery(params)}`),
  listImplausibleReadings: (params) =>
    request(`/api/v1/sap-isu/plausibility/implausible${buildQuery(params)}`),
  resolvePlausibility: (readingId, data) =>
    request(`/api/v1/sap-isu/plausibility/${readingId}/resolve`, {
      method: 'POST',
      body: JSON.stringify(data),
    }),
  moveIn: (data) => request('/api/v1/sap-isu/move-in', { method: 'POST', body: JSON.stringify(data) }),
  moveOut: (data) => request('/api/v1/sap-isu/move-out', { method: 'POST', body: JSON.stringify(data) }),
};
