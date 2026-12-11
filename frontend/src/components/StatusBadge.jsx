import { labelize } from '../utils';

const TONE_MAP = {
  active: 'badge-success',
  paid: 'badge-success',
  completed: 'badge-success',
  resolved: 'badge-success',
  false_positive: 'badge-neutral',
  residential: 'badge-info',
  commercial: 'badge-warning',
  industrial: 'badge-violet',
  smart_ami: 'badge-info',
  three_phase: 'badge-violet',
  single_phase: 'badge-neutral',
  time_of_use: 'badge-violet',
  demand_tiered: 'badge-warning',
  tiered: 'badge-info',
  seasonal: 'badge-warning',
  partially_paid: 'badge-warning',
  unpaid: 'badge-warning',
  pending: 'badge-warning',
  assigned: 'badge-info',
  in_progress: 'badge-violet',
  investigating: 'badge-warning',
  open: 'badge-warning',
  in_stock: 'badge-info',
  disconnected: 'badge-danger',
  overdue: 'badge-danger',
  faulty: 'badge-danger',
  suspended: 'badge-danger',
  reversed: 'badge-danger',
  refunded: 'badge-warning',
  critical: 'badge-danger',
  high: 'badge-danger',
  urgent: 'badge-danger',
  medium: 'badge-warning',
  low: 'badge-info',
  confirmed_issue: 'badge-danger',
  stale_telemetry: 'badge-warning',
  no_telemetry_ever: 'badge-danger',
  admin: 'badge-violet',
  billing_officer: 'badge-info',
  field_technician: 'badge-warning',
  cashier: 'badge-success',
  auditor: 'badge-neutral',
  customer: 'badge-info',
  closed: 'badge-neutral',
  retired: 'badge-neutral',
  void: 'badge-neutral',
  cancelled: 'badge-neutral',
};

// Categories and roles render as plain tags; every other value is a state and gets a
// leading status dot so states are distinguishable from labels at a glance.
const CATEGORY_VALUES = new Set([
  'residential',
  'commercial',
  'industrial',
  'smart_ami',
  'three_phase',
  'single_phase',
  'time_of_use',
  'demand_tiered',
  'tiered',
  'seasonal',
  'admin',
  'billing_officer',
  'field_technician',
  'cashier',
  'auditor',
  'customer',
]);

export function StatusBadge({ value }) {
  const tone = TONE_MAP[value] || 'badge-neutral';
  const dot = value && !CATEGORY_VALUES.has(value) ? ' badge-dot' : '';
  return <span className={`badge ${tone}${dot}`}>{labelize(value)}</span>;
}
