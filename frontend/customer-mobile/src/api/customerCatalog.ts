/**
 * Public Customer Service Catalog API helper.
 *
 * Calls GET /api/customer/shops/{tenant_slug}/services/ with a plain public
 * GET request — no cookies, credentials, CSRF headers or auth tokens are sent.
 */

// ─── Types ──────────────────────────────────────────────────────────────

export interface CatalogService {
  id: number;
  name: string;
  description: string;
  price: string;
  duration_minutes: number;
  currency: string;
  category_name: string | null;
}

export interface CatalogTenant {
  slug: string;
  name: string;
  timezone: string;
  currency: string;
}

export interface CatalogLocation {
  id: number;
  name: string;
  timezone: string;
}

export interface CatalogResponse {
  tenant: CatalogTenant;
  locations: CatalogLocation[];
  services: CatalogService[];
}

export type CatalogErrorKind =
  | 'MISSING_CONFIG'
  | 'NETWORK_OR_TIMEOUT'
  | 'PARSE_ERROR'
  | 'INVALID_RESPONSE'
  | 'HTTP_ERROR';

const REQUEST_TIMEOUT_MS = 10000;

export interface CatalogError {
  kind: CatalogErrorKind;
  message: string;
}

// ─── Helpers ─────────────────────────────────────────────────────────────

/**
 * Build a normalized API base URL from the environment variable.
 * Strips trailing slashes and ensures a protocol prefix.
 */
function buildApiOrigin(): string | null {
  const raw = process.env.EXPO_PUBLIC_API_ORIGIN;
  if (!raw || typeof raw !== 'string') return null;
  let url = raw.trim();
  // Remove trailing slashes
  while (url.endsWith('/')) url = url.slice(0, -1);
  if (!url.startsWith('http://') && !url.startsWith('https://')) {
    return null;
  }
  return url;
}

/**
 * Validate the shape of the API response without adding a dependency.
 * Returns null when the shape is valid, or an error string when it is not.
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
    typeof tenant.name !== 'string' ||
    typeof tenant.timezone !== 'string' ||
    typeof tenant.currency !== 'string' ||
    tenant.currency.trim() === ''
  ) {
    return 'INVALID_RESPONSE';
  }

  // locations must exist and be an array
  if (
    !obj.locations ||
    typeof obj.locations !== 'object' ||
    !Array.isArray(obj.locations)
  ) {
    return 'INVALID_RESPONSE';
  }

  // Each location must have required fields
  for (const loc of obj.locations) {
    if (!loc || typeof loc !== 'object' || Array.isArray(loc)) {
      return 'INVALID_RESPONSE';
    }

    const location = loc as Record<string, unknown>;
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
  }

  // services must be an array
  if (!Array.isArray(obj.services)) {
    return 'INVALID_RESPONSE';
  }

  // Each service must have required fields
  for (const svc of obj.services) {
    if (!svc || typeof svc !== 'object' || Array.isArray(svc)) {
      return 'INVALID_RESPONSE';
    }

    const service = svc as Record<string, unknown>;
    if (
      typeof service.id !== 'number' ||
      !Number.isFinite(service.id) ||
      typeof service.name !== 'string' ||
      service.name.trim() === '' ||
      typeof service.price !== 'string' ||
      service.price.trim() === '' ||
      !Number.isFinite(Number(service.price)) ||
      typeof service.duration_minutes !== 'number' ||
      !Number.isFinite(
        service.duration_minutes,
      ) ||
      typeof service.currency !== 'string' ||
      service.currency.trim() === ''
    ) {
      return 'INVALID_RESPONSE';
    }
  }

  return null; // valid
}

// ─── Public API ────────────────────────────────────────────────────────

/**
 * Fetch the public service catalog for a given tenant slug.
 *
 * Uses AbortSignal so callers can cancel in-flight requests on unmount.
 * Returns { data } on success or { error } on failure.
 */
export async function fetchCatalog(
  signal: AbortSignal,
): Promise<{ data: CatalogResponse } | { error: CatalogError }> {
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
  const url = `${apiOrigin}/api/customer/shops/${encodedSlug}/services/`;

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
      // Explicitly no credentials — this is a public endpoint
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
          message: `Catalog request failed with status ${response.status}.`,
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

    const shapeError = validateResponseShape(parsed);
    if (shapeError) {
      return {
        error: {
          kind: 'INVALID_RESPONSE',
          message: `Catalog response has an unexpected shape.`,
        },
      };
    }

    return { data: parsed as CatalogResponse };
  } catch (err) {
    // AbortError from unmount/cancellation is not a user-facing error.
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
            ? 'The catalog request timed out. Check the API origin and try again.'
            : 'Unable to reach the catalog service. Check your network connection and API origin.',
      },
    };
  } finally {
    clearTimeout(timeoutId);
    signal.removeEventListener('abort', abortRequest);
  }
}
