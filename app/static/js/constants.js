/* Shared constants */

export const STATUS_CONFIG = {
  delivered:          { label: 'Delivered',        color: '#15803d', bg: '#dcfce7', icon: '✓' },
  shipped:            { label: 'Shipped',          color: '#1d4ed8', bg: '#dbeafe', icon: '🚚' },
  'out for delivery': { label: 'Out for Delivery', color: '#1d4ed8', bg: '#dbeafe', icon: '🚚' },
  cancelled:          { label: 'Cancelled',        color: '#dc2626', bg: '#fee2e2', icon: '✕' },
  'in transit':       { label: 'In Transit',       color: '#1d4ed8', bg: '#dbeafe', icon: '🚚' },
  processing:         { label: 'Processing',       color: '#92400e', bg: '#fef3c7', icon: '⏳' },
  pending:            { label: 'Pending',          color: '#6b7280', bg: '#f3f4f6', icon: '○' },
};

export const BOT_AVATAR_SVG = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>`;

export const COLD_START_TIMEOUT_MS = 8_000;
export const COLD_START_MSG = 'Waking up the server, hang tight (~20s)…';
export const BUSY_COUNTDOWN_DEFAULT_S = 60;
