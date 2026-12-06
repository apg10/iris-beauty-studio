/** Anonymous customer hold, Checkout Session, and status API helpers. */

export interface BookingSelection {
  serviceId: number;
  locationId: number;
  staffMemberId: number;
  startAt: string;
  customer: { first_name?: string; last_name?: string; email?: string; phone?: string };
}

export interface BookingHoldResponse {
  hold_id: number;
  guest_token?: string;
  status: string;
  expires_at: string;
  service_id: number;
  location_id: number;
  staff_member_id: number;
  currency: string;
  subtotal_amount: string;
  due_now_amount: string;
  remaining_amount: string;
  booking_policy_snapshot: Record<string, unknown>;
}

export interface CheckoutResponse {
  hold_id: number;
  payment_id: number;
  checkout_session_id: string;
  checkout_url: string;
  amount: string;
  currency: string;
  status: string;
}

export interface BookingStatusResponse {
  hold_id: number;
  status: 'ACTIVE' | 'CONFIRMED' | 'EXPIRED' | 'RELEASED' | string;
  expires_at: string;
  payment_status: string | null;
  booking_id: number | null;
  currency: string;
  subtotal_amount: string;
  due_now_amount: string;
  remaining_amount: string;
  reconciliation?: {
    case_id: number;
    status: string;
    decision: string;
  } | null;
}

export type BookingApiError = {
  kind: 'CONFIG' | 'HTTP' | 'NETWORK';
  message: string;
  status?: number;
};

export type BookingAuthorization =
  | { kind: 'guest'; token: string }
  | { kind: 'session'; token: string };

function origin(): string | null {
  const raw = process.env.EXPO_PUBLIC_API_ORIGIN?.trim();
  if (!raw || (!raw.startsWith('http://') && !raw.startsWith('https://'))) return null;
  return raw.replace(/\/+$/, '');
}

function slug(): string | null {
  const value = process.env.EXPO_PUBLIC_TENANT_SLUG?.trim();
  return value ? encodeURIComponent(value) : null;
}

function randomKey(prefix: string): string {
  const cryptoApi = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  return `${prefix}-${cryptoApi?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`}`;
}

export function createBookingAttemptKey(): string {
  return randomKey('hold');
}

async function requestJson<T>(url: string, init: RequestInit): Promise<{ data: T } | { error: BookingApiError }> {
  try {
    const response = await fetch(url, { ...init, credentials: 'omit' });
    if (!response.ok) {
      return {
        error: {
          kind: 'HTTP',
          status: response.status,
          message: `Booking request failed with status ${response.status}.`,
        },
      };
    }
    return { data: (await response.json()) as T };
  } catch {
    return { error: { kind: 'NETWORK', message: 'Unable to reach the booking service.' } };
  }
}

export async function createGuestBookingHold(
  selection: BookingSelection,
  signal?: AbortSignal,
  idempotencyKey?: string,
): Promise<{ data: BookingHoldResponse } | { error: BookingApiError }> {
  const apiOrigin = origin();
  const tenantSlug = slug();
  if (!apiOrigin || !tenantSlug) return { error: { kind: 'CONFIG', message: 'Booking API configuration is missing.' } };
  return requestJson<BookingHoldResponse>(`${apiOrigin}/api/customer/shops/${tenantSlug}/bookings/hold/`, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      'Idempotency-Key': idempotencyKey ?? createBookingAttemptKey(),
    },
    body: JSON.stringify({
      service_id: selection.serviceId,
      location_id: selection.locationId,
      staff_member_id: selection.staffMemberId,
      start_at: selection.startAt,
      customer: selection.customer,
    }),
    signal,
  });
}

export async function createAuthenticatedBookingHold(
  selection: Omit<BookingSelection, 'customer'>,
  sessionToken: string,
  signal?: AbortSignal,
): Promise<{ data: BookingHoldResponse } | { error: BookingApiError }> {
  const apiOrigin = origin();
  const tenantSlug = slug();
  if (!apiOrigin || !tenantSlug) return { error: { kind: 'CONFIG', message: 'Booking API configuration is missing.' } };
  return requestJson<BookingHoldResponse>(`${apiOrigin}/api/customer/shops/${tenantSlug}/booking-holds/`, {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      Authorization: `Bearer ${sessionToken}`,
    },
    body: JSON.stringify({
      service_id: selection.serviceId,
      location_id: selection.locationId,
      staff_member_id: selection.staffMemberId,
      start_at: selection.startAt,
    }),
    signal,
  });
}

async function createCheckoutWithAuthorization(
  holdId: number,
  authorization: BookingAuthorization,
  signal?: AbortSignal,
): Promise<{ data: CheckoutResponse } | { error: BookingApiError }> {
  const apiOrigin = origin();
  const tenantSlug = slug();
  if (!apiOrigin || !tenantSlug) return { error: { kind: 'CONFIG', message: 'Booking API configuration is missing.' } };
  const headers: Record<string, string> = {
    Accept: 'application/json',
    'Content-Type': 'application/json',
    'Idempotency-Key': `checkout-${holdId}`,
  };
  if (authorization.kind === 'session') headers.Authorization = `Bearer ${authorization.token}`;
  else headers['X-Booking-Capability'] = authorization.token;
  return requestJson<CheckoutResponse>(`${apiOrigin}/api/customer/shops/${tenantSlug}/bookings/hold/${holdId}/pay/`, {
    method: 'POST',
    headers,
    body: JSON.stringify({}),
    signal,
  });
}

export async function createBookingCheckout(
  holdId: number,
  capability: string,
  signal?: AbortSignal,
): Promise<{ data: CheckoutResponse } | { error: BookingApiError }> {
  return createCheckoutWithAuthorization(holdId, { kind: 'guest', token: capability }, signal);
}

export async function createAuthenticatedBookingCheckout(
  holdId: number,
  sessionToken: string,
  signal?: AbortSignal,
): Promise<{ data: CheckoutResponse } | { error: BookingApiError }> {
  return createCheckoutWithAuthorization(holdId, { kind: 'session', token: sessionToken }, signal);
}

async function fetchStatusWithAuthorization(
  holdId: number,
  authorization: BookingAuthorization,
  signal?: AbortSignal,
): Promise<{ data: BookingStatusResponse } | { error: BookingApiError }> {
  const apiOrigin = origin();
  const tenantSlug = slug();
  if (!apiOrigin || !tenantSlug) return { error: { kind: 'CONFIG', message: 'Booking API configuration is missing.' } };
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (authorization.kind === 'session') headers.Authorization = `Bearer ${authorization.token}`;
  else headers['X-Booking-Capability'] = authorization.token;
  return requestJson<BookingStatusResponse>(`${apiOrigin}/api/customer/shops/${tenantSlug}/bookings/hold/${holdId}/status/`, {
    method: 'GET',
    headers,
    signal,
  });
}

export async function fetchBookingStatus(
  holdId: number,
  capability: string,
  signal?: AbortSignal,
): Promise<{ data: BookingStatusResponse } | { error: BookingApiError }> {
  return fetchStatusWithAuthorization(holdId, { kind: 'guest', token: capability }, signal);
}

export async function fetchAuthenticatedBookingStatus(
  holdId: number,
  sessionToken: string,
  signal?: AbortSignal,
): Promise<{ data: BookingStatusResponse } | { error: BookingApiError }> {
  return fetchStatusWithAuthorization(holdId, { kind: 'session', token: sessionToken }, signal);
}
