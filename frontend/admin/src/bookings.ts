/** Tenant-scoped read-only bookings API helpers for the Admin Today view. */

import { getCsrfToken } from "./auth";

export interface BookingServiceSnapshot {
  service_id: number;
  service_name_snapshot: string;
  price_snapshot: string;
  duration_minutes_snapshot: number;
  buffer_before_minutes_snapshot: number;
  buffer_after_minutes_snapshot: number;
}

export interface BookingPaymentSummary {
  paid_amount: string;
  remaining_amount: string;
  currency: string;
  payment_status_summary: "UNPAID" | "PARTIALLY_PAID" | "PAID";
}

export interface BookingItem {
  id: number;
  start_at: string;
  end_at: string;
  customer_display_name: string;
  staff_display_name: string;
  services: BookingServiceSnapshot[];
  status: string;
  payment_summary: BookingPaymentSummary;
}

export interface BookingDetail extends BookingItem {
  tenant_id: number;
  location_id: number;
  customer_id: number;
  staff_member_id: number;
  total_duration_minutes: number;
  subtotal_amount: string;
  deposit_required_amount: string;
  deposit_paid_amount: string;
  remaining_amount: string;
  currency: string;
  booking_policy_snapshot: Record<string, unknown>;
  created_by_type: string;
  created_by_user_id: number | null;
  created_at: string;
  updated_at: string;
}

export class AccessDeniedError extends Error {
  readonly status = 403;

  constructor(message: string) {
    super(message);
    this.name = "AccessDeniedError";
  }
}

export class TenantContextRequiredError extends Error {
  readonly status = 409;

  constructor(message: string) {
    super(message);
    this.name = "TenantContextRequiredError";
  }
}

export class NetworkOrServerError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "NetworkOrServerError";
    this.status = status;
  }
}

function readResponseBody(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type");
  if (contentType?.includes("application/json")) return response.json();
  return response.text().then((text) => ({ detail: text }));
}

function errorMessage(data: unknown, fallback: string): string {
  if (typeof data !== "object" || data === null) return fallback;
  if ("message" in data && typeof data.message === "string") return data.message;
  if ("detail" in data && typeof data.detail === "string") return data.detail;
  if ("error" in data && typeof data.error === "string") return data.error;
  return fallback;
}

/** Return the calendar date in the supplied IANA timezone. Invalid zones use UTC. */
export function formatTenantDate(timezone: string | null | undefined, now = new Date()): string {
  let parts: Intl.DateTimeFormatPart[];
  try {
    parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: timezone || "UTC",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
  } catch {
    parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "UTC",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
  }

  const values = Object.fromEntries(
    parts.filter((part) => part.type !== "literal").map((part) => [part.type, part.value]),
  );
  return `${values.year}-${values.month}-${values.day}`;
}

/** Fetch today's bookings as the backend's plain JSON array. */
export async function fetchTodayBookings(tenantTimezone?: string | null): Promise<BookingItem[]> {
  const date = formatTenantDate(tenantTimezone);
  const response = await fetch(`/api/admin/bookings/?date=${encodeURIComponent(date)}`, {
    method: "GET",
    credentials: "same-origin",
  });

  if (response.status === 403) {
    throw new AccessDeniedError(
      errorMessage(await readResponseBody(response), "Access denied. Check your session."),
    );
  }

  if (response.status === 409) {
    throw new TenantContextRequiredError(
      errorMessage(
        await readResponseBody(response),
        "Multiple tenant selection required. Select a tenant context before viewing bookings.",
      ),
    );
  }

  if (!response.ok) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), `Bookings request failed with status ${response.status}`),
      response.status,
    );
  }

  const body: unknown = await response.json();
  if (!Array.isArray(body)) {
    throw new NetworkOrServerError("Bookings response must be a JSON array.", response.status);
  }
  return body as BookingItem[];
}


/** Fetch bookings for a specific YYYY-MM-DD date. Supports AbortSignal to cancel obsolete requests. */
export async function fetchBookingsForDate(date: string, signal?: AbortSignal): Promise<BookingItem[]> {
  const requestInit: RequestInit = {
    method: "GET",
    credentials: "same-origin",
  };
  if (signal) requestInit.signal = signal;
  const response = await fetch(`/api/admin/bookings/?date=${encodeURIComponent(date)}`, requestInit);

  if (response.status === 403) {
    throw new AccessDeniedError(
      errorMessage(await readResponseBody(response), "Access denied. Check your session."),
    );
  }

  if (response.status === 409) {
    throw new TenantContextRequiredError(
      errorMessage(
        await readResponseBody(response),
        "Multiple tenant selection required. Select a tenant context before viewing bookings.",
      ),
    );
  }

  if (!response.ok) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), `Bookings request failed with status ${response.status}`),
      response.status,
    );
  }

  const body: unknown = await response.json();
  if (!Array.isArray(body)) {
    throw new NetworkOrServerError("Bookings response must be a JSON array.", response.status);
  }
  return body as BookingItem[];
}

function shiftCalendarDay(date: string, days: number): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!match) return date;

  const shifted = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + days));
  return [
    String(shifted.getUTCFullYear()).padStart(4, "0"),
    String(shifted.getUTCMonth() + 1).padStart(2, "0"),
    String(shifted.getUTCDate()).padStart(2, "0"),
  ].join("-");
}

/** Navigate to a previous calendar day without applying timezone offsets. */
export function navigatePreviousDay(date: string, _parentTz: string | null | undefined): string {
  return shiftCalendarDay(date, -1);
}

/** Navigate to a next calendar day without applying timezone offsets. */
export function navigateNextDay(date: string, _parentTz: string | null | undefined): string {
  return shiftCalendarDay(date, 1);
}

/** Reset to the tenant-local current date. */
export function navigateToday(parentTz?: string | null): string {
  return formatTenantDate(parentTz);
}

/** Format a YYYY-MM-DD date for display in the tenant timezone. Falls back to UTC. */
export function displayDateLabel(dateStr: string, _tenantTimezone: string | null | undefined): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr);
  if (!match) return dateStr;
  const parsed = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "UTC",
    month: "long",
    day: "numeric",
    year: "numeric",
  }).format(parsed);
}

/** POST /api/admin/bookings/{id}/check-in/ — mark a confirmed booking as checked in. */
export async function checkInBooking(bookingId: number, signal?: AbortSignal): Promise<BookingDetail> {
  const csrfTokenValue = getCsrfToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (csrfTokenValue) {
    headers["X-CSRFToken"] = csrfTokenValue;
  }

  const requestInit: RequestInit = {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({}),
    signal,
  };

  const response = await fetch(`/api/admin/bookings/${bookingId}/check-in/`, requestInit);

  if (response.status === 403) {
    throw new AccessDeniedError(
      errorMessage(await readResponseBody(response), "Access denied. Check your session."),
    );
  }

  if (response.status === 404) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), "Booking not found."),
      response.status,
    );
  }

  if (response.status === 409) {
    throw new TenantContextRequiredError(
      errorMessage(
        await readResponseBody(response),
        "Multiple tenant selection required. Select a tenant context before checking in.",
      ),
    );
  }

  if (!response.ok) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), `Check-in failed with status ${response.status}`),
      response.status,
    );
  }

  const body: unknown = await response.json();
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new NetworkOrServerError("Check-in response must be a JSON object.", response.status);
  }
  return body as BookingDetail;
}

/** POST /api/admin/bookings/{id}/start-service/ — mark a checked-in booking as in service. */
export async function startServiceBooking(bookingId: number, signal?: AbortSignal): Promise<BookingDetail> {
  const csrfTokenValue = getCsrfToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (csrfTokenValue) {
    headers["X-CSRFToken"] = csrfTokenValue;
  }

  const requestInit: RequestInit = {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({}),
    signal,
  };

  const response = await fetch(`/api/admin/bookings/${bookingId}/start-service/`, requestInit);

  if (response.status === 403) {
    throw new AccessDeniedError(
      errorMessage(await readResponseBody(response), "Access denied. Check your session."),
    );
  }

  if (response.status === 404) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), "Booking not found."),
      response.status,
    );
  }

  if (response.status === 409) {
    throw new TenantContextRequiredError(
      errorMessage(
        await readResponseBody(response),
        "Multiple tenant selection required. Select a tenant context before starting service.",
      ),
    );
  }

  if (!response.ok) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), `Start service failed with status ${response.status}`),
      response.status,
    );
  }

  const body: unknown = await response.json();
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new NetworkOrServerError("Start service response must be a JSON object.", response.status);
  }
  return body as BookingDetail;
}

/** POST /api/admin/bookings/{id}/complete/ — mark an in-service booking as completed. */
export async function completeBooking(bookingId: number, signal?: AbortSignal): Promise<BookingDetail> {
  const csrfTokenValue = getCsrfToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (csrfTokenValue) {
    headers["X-CSRFToken"] = csrfTokenValue;
  }

  const requestInit: RequestInit = {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({}),
    signal,
  };

  const response = await fetch(`/api/admin/bookings/${bookingId}/complete/`, requestInit);

  if (response.status === 403) {
    throw new AccessDeniedError(
      errorMessage(await readResponseBody(response), "Access denied. Check your session."),
    );
  }

  if (response.status === 404) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), "Booking not found."),
      response.status,
    );
  }

  if (response.status === 409) {
    throw new TenantContextRequiredError(
      errorMessage(
        await readResponseBody(response),
        "Multiple tenant selection required. Select a tenant context before completing.",
      ),
    );
  }

  if (!response.ok) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), `Complete failed with status ${response.status}`),
      response.status,
    );
  }

  const body: unknown = await response.json();
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new NetworkOrServerError("Complete response must be a JSON object.", response.status);
  }
  return body as BookingDetail;
}

/** POST /api/admin/bookings/{id}/mark-no-show/ — mark a confirmed or checked-in booking as no-show. */
export async function markNoShowBooking(bookingId: number, signal?: AbortSignal): Promise<BookingDetail> {
  const csrfTokenValue = getCsrfToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (csrfTokenValue) {
    headers["X-CSRFToken"] = csrfTokenValue;
  }

  const requestInit: RequestInit = {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({}),
    signal,
  };

  const response = await fetch(`/api/admin/bookings/${bookingId}/mark-no-show/`, requestInit);

  if (response.status === 403) {
    throw new AccessDeniedError(
      errorMessage(await readResponseBody(response), "Access denied. Check your session."),
    );
  }

  if (response.status === 404) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), "Booking not found."),
      response.status,
    );
  }

  if (response.status === 409) {
    // 409 may be a business conflict (too early, invalid transition) — do NOT map to TenantContextRequiredError
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), "No-show request conflicted with booking state."),
      response.status,
    );
  }

  if (!response.ok) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), `Mark no-show failed with status ${response.status}`),
      response.status,
    );
  }

  const body: unknown = await response.json();
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new NetworkOrServerError("Mark no-show response must be a JSON object.", response.status);
  }
  return body as BookingDetail;
}

/** Fetch a single booking detail by id. Returns the backend's plain object. */
export async function fetchBookingDetail(bookingId: number, signal?: AbortSignal): Promise<BookingDetail> {
  const response = await fetch(`/api/admin/bookings/${bookingId}/`, {
    method: "GET",
    credentials: "same-origin",
    signal,
  });

  if (response.status === 403) {
    throw new AccessDeniedError(
      errorMessage(await readResponseBody(response), "Access denied. Check your session."),
    );
  }

  if (response.status === 409) {
    throw new TenantContextRequiredError(
      errorMessage(
        await readResponseBody(response),
        "Multiple tenant selection required. Select a tenant context before viewing booking details.",
      ),
    );
  }

  if (!response.ok) {
    throw new NetworkOrServerError(
      errorMessage(await readResponseBody(response), `Booking request failed with status ${response.status}`),
      response.status,
    );
  }

  const body: unknown = await response.json();
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new NetworkOrServerError("Booking detail must be a JSON object.", response.status);
  }
  return body as BookingDetail;
}
