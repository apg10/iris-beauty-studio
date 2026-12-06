/** Customer magic-link and opaque-session API helpers for the local web demo. */

export interface CustomerSessionResponse {
  authenticated: true;
  session_token: string;
  expires_at: string;
}

export interface CustomerSessionProbeResponse {
  authenticated: true;
  expires_at: string;
}

export type CustomerAuthError = {
  kind: 'CONFIG' | 'HTTP' | 'NETWORK';
  message: string;
  status?: number;
};

function origin(): string | null {
  const raw = process.env.EXPO_PUBLIC_API_ORIGIN?.trim();
  if (!raw || (!raw.startsWith('http://') && !raw.startsWith('https://'))) return null;
  return raw.replace(/\/+$/, '');
}

function slug(): string | null {
  const value = process.env.EXPO_PUBLIC_TENANT_SLUG?.trim();
  return value ? encodeURIComponent(value) : null;
}

async function requestJson<T>(
  url: string,
  init: RequestInit,
): Promise<{ data: T } | { error: CustomerAuthError }> {
  try {
    const response = await fetch(url, { ...init, credentials: 'omit' });
    if (!response.ok) {
      return {
        error: {
          kind: 'HTTP',
          status: response.status,
          message: response.status === 401
            ? 'La sesión no es válida o ya expiró.'
            : `La solicitud de acceso falló (${response.status}).`,
        },
      };
    }
    return { data: (await response.json()) as T };
  } catch {
    return {
      error: {
        kind: 'NETWORK',
        message: 'No se pudo conectar con el servicio de acceso.',
      },
    };
  }
}

function validExpiry(value: unknown): value is string {
  return typeof value === 'string' && Number.isFinite(Date.parse(value)) && Date.parse(value) > Date.now();
}

function validateMagicLinkResponse(value: unknown): { status: 'accepted' } | null {
  if (
    value &&
    typeof value === 'object' &&
    (value as { status?: unknown }).status === 'accepted'
  ) {
    return { status: 'accepted' };
  }
  return null;
}

function validateSessionResponse(value: unknown): CustomerSessionResponse | null {
  if (!value || typeof value !== 'object') return null;
  const candidate = value as Partial<CustomerSessionResponse>;
  if (
    candidate.authenticated !== true ||
    typeof candidate.session_token !== 'string' ||
    candidate.session_token.trim() === '' ||
    !validExpiry(candidate.expires_at)
  ) {
    return null;
  }
  return {
    authenticated: true,
    session_token: candidate.session_token,
    expires_at: candidate.expires_at,
  };
}

function validateProbeResponse(value: unknown): CustomerSessionProbeResponse | null {
  if (!value || typeof value !== 'object') return null;
  const candidate = value as Partial<CustomerSessionProbeResponse>;
  if (candidate.authenticated !== true || !validExpiry(candidate.expires_at)) return null;
  return { authenticated: true, expires_at: candidate.expires_at };
}

function invalidResponse(): { error: CustomerAuthError } {
  return {
    error: {
      kind: 'HTTP',
      message: 'El servicio de acceso devolvió una respuesta inválida.',
    },
  };
}

function configError(): { error: CustomerAuthError } {
  return {
    error: {
      kind: 'CONFIG',
      message: 'Configura la API y el tenant antes de iniciar sesión.',
    },
  };
}

export async function requestCustomerMagicLink(
  email: string,
): Promise<{ data: { status: 'accepted' } } | { error: CustomerAuthError }> {
  const apiOrigin = origin();
  const tenantSlug = slug();
  if (!apiOrigin || !tenantSlug) return configError();
  const result = await requestJson<unknown>(
    `${apiOrigin}/api/customer/shops/${tenantSlug}/auth/magic-link/`,
    {
      method: 'POST',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify({ email }),
    },
  );
  if ('error' in result) return result;
  const data = validateMagicLinkResponse(result.data);
  return data ? { data } : invalidResponse();
}

export async function consumeCustomerMagicLink(
  code: string,
): Promise<{ data: CustomerSessionResponse } | { error: CustomerAuthError }> {
  const apiOrigin = origin();
  const tenantSlug = slug();
  if (!apiOrigin || !tenantSlug) return configError();
  const result = await requestJson<unknown>(
    `${apiOrigin}/api/customer/shops/${tenantSlug}/auth/magic-link/consume/`,
    {
      method: 'POST',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }),
    },
  );
  if ('error' in result) return result;
  const data = validateSessionResponse(result.data);
  return data ? { data } : invalidResponse();
}

export async function probeCustomerSession(
  sessionToken: string,
): Promise<{ data: CustomerSessionProbeResponse } | { error: CustomerAuthError }> {
  const apiOrigin = origin();
  const tenantSlug = slug();
  if (!apiOrigin || !tenantSlug) return configError();
  const result = await requestJson<unknown>(
    `${apiOrigin}/api/customer/shops/${tenantSlug}/auth/session/`,
    {
      method: 'GET',
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${sessionToken}`,
      },
    },
  );
  if ('error' in result) return result;
  const data = validateProbeResponse(result.data);
  return data ? { data } : invalidResponse();
}
