/**
 * Public Customer Availability API helper.
 *
 * Calls GET /api/customer/shops/{tenant_slug}/availability/?service_id={id}&location_id={id}&date={YYYY-MM-DD}
 */

import { isValidIanaTimeZone } from '../utils/bookingDateTime';

// ─── Types ──────────────────────────────────────────────────────

export interface CatalogServiceRef {
  id: number;
  name: string;
  duration_minutes: number;
  price: string;
  currency: string;
}

export interface CatalogLocationRef {
  id: number;
  name: string;
  timezone: string;
}

export interface AvailabilitySlot {
  start_at: string; // ISO datetime
  end_at: string;   // ISO datetime
  staff_member_id: number;
}

export interface AvailabilityResponse {
  tenant: { slug: string; name: string };
  location: CatalogLocationRef;
  service: CatalogServiceRef;
  date: string; // YYYY-MM-DD
  slots: AvailabilitySlot[];
}

export interface CurrentBookingSelection {
  serviceId: number | null;
  locationId: number | null;
  locationTimezone: string | null | undefined;
  date: string | null;
  staffId: number | null;
  slotStart: string | null;
  slotEnd: string | null;
}

/**
 * Confirm that a selected slot still belongs to the exact availability
 * response for the current service, location, timezone, date, and nail technician.
 * This is a client-side stale-selection guard only; the backend remains the
 * authority when the hold is created.
 */
export function matchesCurrentAvailabilitySelection(
  availability: AvailabilityResponse | null,
  selection: CurrentBookingSelection,
): boolean {
  if (
    availability == null ||
    selection.serviceId == null ||
    selection.locationId == null ||
    selection.locationTimezone == null ||
    !isValidIanaTimeZone(selection.locationTimezone) ||
    selection.date == null ||
    selection.staffId == null ||
    selection.slotStart == null ||
    selection.slotEnd == null
  ) {
    return false;
  }

  if (
    availability.service.id !== selection.serviceId ||
    availability.location.id !== selection.locationId ||
    availability.location.timezone !== selection.locationTimezone ||
    availability.date !== selection.date
  ) {
    return false;
  }

  return availability.slots.some(
    (slot) =>
      slot.start_at === selection.slotStart &&
      slot.end_at === selection.slotEnd &&
      slot.staff_member_id === selection.staffId,
  );
}

export type AvailabilityErrorKind =
  | 'MISSING_CONFIG'
  | 'NETWORK_OR_TIMEOUT'
  | 'PARSE_ERROR'
  | 'INVALID_RESPONSE'
  | 'HTTP_ERROR';

const REQUEST_TIMEOUT_MS = 10000;

export interface AvailabilityError {
  kind: AvailabilityErrorKind;
  message: string;
}

// ─── Helpers ────────────────────────────────────────────────

function buildApiOrigin(): string | null {
  const raw = process.env.EXPO_PUBLIC_API_ORIGIN;
  if (!raw || typeof raw !== 'string') return null;
  let url = raw.trim();
  while (url.endsWith('/')) url = url.slice(0, -1);
  if (!url.startsWith('http://') && !url.startsWith('https://')) {
    return null;
  }
  return url;
}

/**
 * Validate the shape of the availability API response.
 * Returns null when valid, or an error string when not.
 */
function validateResponseShape(data: unknown): string | null {
  if (data == null || typeof data !== 'object' || Array.isArray(data)) {
    return 'INVALID_RESPONSE';
  }

  const obj = data as Record<string, unknown>;

  // tenant must be an object with required fields
  if (
    !obj.tenant ||
    typeof obj.tenant !== 'object' ||
    Array.isArray(obj.tenant)
  ) {
    return 'INVALID_RESPONSE';
  }

  const tenant = obj.tenant as Record<string, unknown>;
  if (
    typeof tenant.slug !== 'string' ||
    tenant.slug.trim() === '' ||
    typeof tenant.name !== 'string' ||
    tenant.name.trim() === ''
  ) {
    return 'INVALID_RESPONSE';
  }

  // location must be an object with required fields
  if (
    !obj.location ||
    typeof obj.location !== 'object' ||
    Array.isArray(obj.location)
  ) {
    return 'INVALID_RESPONSE';
  }

  const location = obj.location as Record<string, unknown>;
  if (
    typeof location.id !== 'number' ||
    !Number.isFinite(location.id) ||
    typeof location.name !== 'string' ||
    location.name.trim() === '' ||
    typeof location.timezone !== 'string' ||
    location.timezone.trim() === ''
  ) {
    return 'INVALID_RESPONSE';
  }

  // service must be an object with required fields
  if (
    !obj.service ||
    typeof obj.service !== 'object' ||
    Array.isArray(obj.service)
  ) {
    return 'INVALID_RESPONSE';
  }

  const service = obj.service as Record<string, unknown>;
  if (
    typeof service.id !== 'number' ||
    !Number.isFinite(service.id) ||
    typeof service.name !== 'string' ||
    service.name.trim() === '' ||
    typeof service.duration_minutes !== 'number' ||
    !Number.isFinite(service.duration_minutes) ||
    typeof service.price !== 'string' ||
    service.price.trim() === '' ||
    typeof service.currency !== 'string' ||
    service.currency.trim() === ''
  ) {
    return 'INVALID_RESPONSE';
  }

  // date must be a non-empty string
  if (typeof obj.date !== 'string' || obj.date.trim() === '') {
    return 'INVALID_RESPONSE';
  }

  // slots must be an array
  if (!obj.slots || !Array.isArray(obj.slots)) {
    return 'INVALID_RESPONSE';
  }

  // Each slot must have required fields
  for (const slot of obj.slots) {
    if (!slot || typeof slot !== 'object' || Array.isArray(slot)) {
      return 'INVALID_RESPONSE';
    }

    const s = slot as Record<string, unknown>;
    if (
      typeof s.start_at !== 'string' ||
      s.start_at.trim() === '' ||
      typeof s.end_at !== 'string' ||
      s.end_at.trim() === '' ||
      typeof s.staff_member_id !== 'number' ||
      !Number.isFinite(s.staff_member_id)
    ) {
      return 'INVALID_RESPONSE';
    }
  }

  return null; // valid
}

// ─── Public API ────────────────────────────────────────

export async function fetchAvailability(
  signal: AbortSignal,
  serviceId: number,
  locationId: number,
  dateStr: string,
  staffId?: number,
): Promise<{ data: AvailabilityResponse } | { error: AvailabilityError }> {
  const apiOrigin = buildApiOrigin();
  if (!apiOrigin) {
    return {
      error: {
        kind: 'MISSING_CONFIG',
        message:
          'API origin is not configured. Set EXPO_PUBLIC_API_ORIGIN in your local environment file.',
      },
    };
  }

  const tenantSlug = process.env.EXPO_PUBLIC_TENANT_SLUG?.trim();
  if (!tenantSlug) {
    return {
      error: {
        kind: 'MISSING_CONFIG',
        message:
          'Tenant slug is not configured. Set EXPO_PUBLIC_TENANT_SLUG in your local environment file.',
      },
    };
  }

  const encodedSlug = encodeURIComponent(tenantSlug);
  const urlParams = new URLSearchParams({
    service_id: String(serviceId),
    location_id: String(locationId),
    date: dateStr,
  });

  if (staffId != null) {
    urlParams.append('staff_id', String(staffId));
  }

  const url = `${apiOrigin}/api/customer/shops/${encodedSlug}/availability/?${urlParams.toString()}`;

  const requestController = new AbortController();
  let timedOut = false;
  const abortRequest = () => requestController.abort();
  if (signal.aborted) {
    requestController.abort();
  } else {
    signal.addEventListener('abort', abortRequest, { once: true });
  }
  const timeoutId = setTimeout(() => {
    timedOut = true;
    requestController.abort();
  }, REQUEST_TIMEOUT_MS);

  try {
    const response = await fetch(url, {
      method: 'GET',
      credentials: 'omit',
      headers: {
        Accept: 'application/json',
      },
      signal: requestController.signal,
    });

    if (!response.ok) {
      return {
        error: {
          kind: 'HTTP_ERROR',
          message: `Availability request failed with status ${response.status}.`,
        },
      };
    }

    let parsed: unknown;
    try {
      parsed = await response.json();
    } catch {
      return {
        error: {
          kind: 'PARSE_ERROR',
          message: 'Received a response that could not be parsed as JSON.',
        },
      };
    }

    // Validate shape
    const shapeError = validateResponseShape(parsed);
    if (shapeError) {
      return {
        error: {
          kind: 'INVALID_RESPONSE',
          message: 'Availability response has an unexpected shape.',
        },
      };
    }

    return { data: parsed as AvailabilityResponse };
  } catch (err) {
    if (!timedOut && signal.aborted) {
      return {
        error: {
          kind: 'NETWORK_OR_TIMEOUT',
          message: 'Request was cancelled.',
        },
      };
    }

    return {
      error: {
        kind: 'NETWORK_OR_TIMEOUT',
        message:
          timedOut
            ? 'The availability request timed out.'
            : 'Unable to reach the availability service. Check your network connection.',
      },
    };
  } finally {
    clearTimeout(timeoutId);
    signal.removeEventListener('abort', abortRequest);
  }
}
