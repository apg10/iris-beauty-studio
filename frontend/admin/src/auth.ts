/**
 * Session-based authentication helpers for Iris Beauty Studio Admin.
 *
 * Uses Django session cookies (HttpOnly, same-origin). All data is kept in memory;
 * nothing is persisted to localStorage or sessionStorage.
 */

// Types ---------------------------------------------------------------------------

export interface AuthUser {
  user_id: string;
  email: string;
  phone: string | null;
  first_name: string;
  last_name: string;
  is_active: boolean;
  is_staff: boolean;
  memberships: TenantMembership[];
}

export interface TenantMembership {
  tenant_id: string;
  tenant_name: string;
  role: string;
  status: string;
}

export interface ActiveTenantSettings {
  id: number | null;
  name?: string;
  address?: string;
  currency?: string;
  timezone?: string;
  [key: string]: unknown;
}

export class AuthRequestError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly code: string,
  ) {
    super(message);
    this.name = "AuthRequestError";
  }
}

// State (in-memory only) ----------------------------------------------------------

let csrfToken: string | null = null;

export function getCsrfToken(): string | null {
  return csrfToken;
}

function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

// Helpers --------------------------------------------------------------------------

async function readResponseBody(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type");
  if (contentType?.includes("application/json")) {
    return response.json();
  }
  return { detail: await response.text() };
}

function responseDetail(data: unknown, fallback: string): string {
  if (typeof data !== "object" || data === null) return fallback;
  if ("detail" in data && typeof data.detail === "string") return data.detail;
  if ("email" in data && Array.isArray(data.email) && typeof data.email[0] === "string") {
    return data.email[0];
  }
  return fallback;
}

function responseCode(data: unknown): string | null {
  if (typeof data === "object" && data !== null && "error" in data && typeof data.error === "string") {
    return data.error;
  }
  return null;
}

function isMemberActive(status: string): boolean {
  return status === "ACTIVE";
}

/** Determine whether the user has exactly one active membership. */
export function hasSingleActiveMembership(user: AuthUser | null): boolean {
  if (!user) return false;
  const active = user.memberships.filter((m) => isMemberActive(m.status));
  return active.length === 1;
}

/** Returns active memberships only. */
export function getActiveMemberships(user: AuthUser | null): TenantMembership[] {
  if (!user) return [];
  return user.memberships.filter((m) => isMemberActive(m.status));
}

// Core API functions ---------------------------------------------------------------

/**
 * Bootstrap CSRF token via GET /api/auth/csrf/.
 *
 * The response should also set the session cookie for same-origin fetches.
 */
export async function bootstrapCsrf(): Promise<string> {
  const resp = await fetch("/api/auth/csrf/", {
    method: "GET",
    credentials: "same-origin",
  });

  if (!resp.ok) {
    throw new Error(`CSRF bootstrap failed with status ${resp.status}`);
  }

  const body = (await resp.json()) as { csrf_token: string };
  setCsrfToken(body.csrf_token);
  return body.csrf_token;
}

/**
 * POST /api/auth/login/ — authenticate user and start a session.
 *
 * Returns AuthUser data on success after login succeeds via the session backend.
 */
export async function login(email: string, password: string): Promise<AuthUser> {
  const csrfTokenValue = getCsrfToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  if (csrfTokenValue) {
    headers["X-CSRFToken"] = csrfTokenValue;
  }

  const resp = await fetch("/api/auth/login/", {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({ email, password }),
  });

  const data = await readResponseBody(resp);

  if (!resp.ok) {
    if (resp.status === 401) {
      throw new AuthRequestError(
        responseDetail(data, "Invalid credentials."),
        resp.status,
        "invalid_credentials",
      );
    }

    throw new AuthRequestError(
      responseDetail(data, `Login failed with status ${resp.status}`),
      resp.status,
      resp.status === 403 ? "login_forbidden" : "login_failed",
    );
  }

  // After successful login, fetch the CSRF token again to refresh it for session change.
  await bootstrapCsrf();

  // Fetch /me to get full user data + memberships
  const meData = await fetchMeOrThrow();
  return meData;
}

/**
 * GET /api/auth/me/ — retrieve current authenticated user info.
 */
async function fetchMeOrThrow(): Promise<AuthUser> {
  const resp = await fetch("/api/auth/me/", {
    method: "GET",
    credentials: "same-origin",
  });

  const data = await readResponseBody(resp);

  if (!resp.ok) {
    if (resp.status === 401 || resp.status === 403) {
      throw new AuthRequestError("Unauthenticated", resp.status, "unauthenticated");
    }
    throw new AuthRequestError(
      responseDetail(data, `Auth check failed with status ${resp.status}`),
      resp.status,
      "auth_check_failed",
    );
  }

  return data as AuthUser;
}

/**
 * GET /api/auth/me/ — non-throwing wrapper for periodic refresh.
 */
export async function getMe(): Promise<AuthUser | null> {
  try {
    return await fetchMeOrThrow();
  } catch (error) {
    if (error instanceof AuthRequestError && error.code === "unauthenticated") {
      return null;
    }
    throw error;
  }
}

/**
 * POST /api/preferences/tenant/ — select a tenant for the current session.
 */
export async function selectTenant(tenantId: string): Promise<void> {
  const csrfTokenValue = getCsrfToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  if (csrfTokenValue) {
    headers["X-CSRFToken"] = csrfTokenValue;
  }

  const resp = await fetch("/api/preferences/tenant/", {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({ tenant_id: tenantId }),
  });

  if (resp.status === 409) {
    const data = await readResponseBody(resp);
    const code = responseCode(data);
    if (code === "multiple_tenant_selection_required") {
      throw new AuthRequestError(code, resp.status, code);
    }
    throw new AuthRequestError(
      responseDetail(data, `Tenant selection failed with status ${resp.status}`),
      resp.status,
      "tenant_selection_failed",
    );
  }

  if (resp.status === 404) {
    throw new AuthRequestError("tenant_not_found", resp.status, "tenant_not_found");
  }

  if (!resp.ok) {
    const data = await readResponseBody(resp);
    throw new AuthRequestError(
      responseDetail(data, `Tenant selection failed with status ${resp.status}`),
      resp.status,
      "tenant_selection_failed",
    );
  }
}

/**
 * GET /api/tenant/settings/ — verify active tenant context.
 */
export async function getTenantSettings(): Promise<ActiveTenantSettings> {
  const resp = await fetch("/api/tenant/settings/", {
    method: "GET",
    credentials: "same-origin",
  });
  const data = await readResponseBody(resp);

  if (!resp.ok) {
    const code = responseCode(data);
    if (resp.status === 409 && code === "multiple_tenant_selection_required") {
      throw new AuthRequestError(code, resp.status, code);
    }
    throw new AuthRequestError(
      responseDetail(data, `Settings request failed with status ${resp.status}`),
      resp.status,
      code ?? "tenant_settings_failed",
    );
  }

  return data as ActiveTenantSettings;
}

/**
 * POST /api/auth/logout/ — destroy the current session.
 */
export async function logout(): Promise<void> {
  const csrfTokenValue = getCsrfToken();
  const headers: Record<string, string> = {};

  if (csrfTokenValue) {
    headers["X-CSRFToken"] = csrfTokenValue;
  }

  headers["Content-Type"] = "application/json";

  const resp = await fetch("/api/auth/logout/", {
    method: "POST",
    credentials: "same-origin",
    headers,
  });

  if (!resp.ok) {
    const data = await readResponseBody(resp);
    throw new AuthRequestError(
      responseDetail(data, `Logout failed with status ${resp.status}`),
      resp.status,
      "logout_failed",
    );
  }

  setCsrfToken(null);
}
