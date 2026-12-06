/**
 * Public Customer Staff Listing API helper.
 *
 * Calls GET /api/customer/shops/{tenant_slug}/staff/?service_id={id}&location_id={id}
 */

// ─── Types ──────────────────────────────────────────────────────

export interface CatalogStaff {
  id: number;
  display_name: string;
  bio: string;
  avatar_url: string;
}

export interface CatalogServiceRef {
  id: number;
  name: string;
}

export interface CatalogLocationRef {
  id: number;
  name: string;
}

export interface StaffResponse {
  service: CatalogServiceRef;
  location: CatalogLocationRef;
  staff: CatalogStaff[];
}

export type StaffErrorKind =
  | 'MISSING_CONFIG'
  | 'NETWORK_OR_TIMEOUT'
  | 'PARSE_ERROR'
  | 'INVALID_RESPONSE'
  | 'HTTP_ERROR';

const REQUEST_TIMEOUT_MS = 10000;

export interface StaffError {
  kind: StaffErrorKind;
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
 * Validate the shape of the staff API response.
 * Returns null when valid, or an error string when not.
 */
function validateResponseShape(data: unknown): string | null {
  if (data == null || typeof data !== 'object' || Array.isArray(data)) {
    return 'INVALID_RESPONSE';
  }

  const obj = data as Record<string, unknown>;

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
    service.name.trim() === ''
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
    location.name.trim() === ''
  ) {
    return 'INVALID_RESPONSE';
  }

  // staff must be an array
  if (!obj.staff || !Array.isArray(obj.staff)) {
    return 'INVALID_RESPONSE';
  }

  // Each staff entry must have required fields
  for (const member of obj.staff) {
    if (!member || typeof member !== 'object' || Array.isArray(member)) {
      return 'INVALID_RESPONSE';
    }

    const staffMember = member as Record<string, unknown>;
    if (
      typeof staffMember.id !== 'number' ||
      !Number.isFinite(staffMember.id) ||
      typeof staffMember.display_name !== 'string' ||
      staffMember.display_name.trim() === '' ||
      typeof staffMember.bio !== 'string' ||
      typeof staffMember.avatar_url !== 'string'
    ) {
      return 'INVALID_RESPONSE';
    }
  }

  return null; // valid
}

// ─── Public API ────────────────────────────────────────

export async function fetchStaff(
  signal: AbortSignal,
  serviceId: number,
  locationId: number,
): Promise<{ data: StaffResponse } | { error: StaffError }> {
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
  const url = `${apiOrigin}/api/customer/shops/${encodedSlug}/staff/?service_id=${serviceId}&location_id=${locationId}`;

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
          message: `Staff request failed with status ${response.status}.`,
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
          message: 'Staff response has an unexpected shape.',
        },
      };
    }

    return { data: parsed as StaffResponse };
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
            ? 'The staff request timed out.'
            : 'Unable to reach the staff service. Check your network connection.',
      },
    };
  } finally {
    clearTimeout(timeoutId);
    signal.removeEventListener('abort', abortRequest);
  }
}
