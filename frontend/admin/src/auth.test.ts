import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AuthRequestError,
  bootstrapCsrf,
  getActiveMemberships,
  getCsrfToken,
  getMe,
  getTenantSettings,
  hasSingleActiveMembership,
  login,
  logout,
  selectTenant,
  type AuthUser,
} from "./auth";

const user: AuthUser = {
  user_id: "u1",
  email: "user@example.com",
  phone: null,
  first_name: "Admin",
  last_name: "User",
  is_active: true,
  is_staff: false,
  memberships: [
    { tenant_id: "1", tenant_name: "Shop A", role: "OWNER", status: "ACTIVE" },
    { tenant_id: "2", tenant_name: "Shop B", role: "MANAGER", status: "DISABLED" },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function emptyResponse(status: number): Response {
  return new Response(null, { status });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("membership helpers", () => {
  it("keeps only active memberships", () => {
    expect(getActiveMemberships(user)).toEqual([user.memberships[0]]);
    expect(hasSingleActiveMembership(user)).toBe(true);
    expect(hasSingleActiveMembership(null)).toBe(false);
  });
});

describe("CSRF bootstrap", () => {
  it("uses the relative endpoint and same-origin credentials", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ csrf_token: "csrf-1" }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(bootstrapCsrf()).resolves.toBe("csrf-1");
    expect(fetchMock).toHaveBeenCalledWith("/api/auth/csrf/", {
      method: "GET",
      credentials: "same-origin",
    });
    expect(getCsrfToken()).toBe("csrf-1");
  });

  it("surfaces bootstrap failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Unavailable" }, 500)));

    await expect(bootstrapCsrf()).rejects.toThrow("CSRF bootstrap failed with status 500");
  });
});

describe("login", () => {
  it("sends CSRF, refreshes it after login, and loads /me", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    fetchMock.mockResolvedValueOnce(jsonResponse({ csrf_token: "before-login" }));
    await bootstrapCsrf();
    fetchMock.mockReset();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ message: "Login successful." }, 201))
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "after-login" }))
      .mockResolvedValueOnce(jsonResponse(user));

    await expect(login("user@example.com", "secret")).resolves.toEqual(user);

    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/auth/login/", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": "before-login",
      },
      body: JSON.stringify({ email: "user@example.com", password: "secret" }),
    });
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/auth/csrf/", {
      method: "GET",
      credentials: "same-origin",
    });
    expect(getCsrfToken()).toBe("after-login");
  });

  it("maps 401 to invalid credentials", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ email: ["Invalid credentials."] }, 401)));

    await expect(login("bad@example.com", "wrong")).rejects.toMatchObject({
      status: 401,
      code: "invalid_credentials",
    });
  });

  it("keeps a 403 login failure distinct from invalid credentials", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "CSRF Failed" }, 403)));

    await expect(login("user@example.com", "secret")).rejects.toMatchObject({
      status: 403,
      code: "login_forbidden",
    });
  });
});

describe("current user", () => {
  it("returns the authenticated user and uses same-origin credentials", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(user));
    vi.stubGlobal("fetch", fetchMock);

    await expect(getMe()).resolves.toEqual(user);
    expect(fetchMock).toHaveBeenCalledWith("/api/auth/me/", {
      method: "GET",
      credentials: "same-origin",
    });
  });

  it("returns null only for an unauthenticated response", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(emptyResponse(403)));

    await expect(getMe()).resolves.toBeNull();
  });

  it("surfaces operational failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Server error" }, 500)));

    await expect(getMe()).rejects.toMatchObject({
      status: 500,
      code: "auth_check_failed",
    });
  });
});

describe("tenant selection", () => {
  it("sends the selected membership with CSRF and same-origin credentials", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockResolvedValueOnce(jsonResponse({ csrf_token: "tenant-csrf" }));
    await bootstrapCsrf();
    fetchMock.mockReset();
    fetchMock.mockResolvedValueOnce(emptyResponse(200));

    await expect(selectTenant("1")).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledWith("/api/preferences/tenant/", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": "tenant-csrf",
      },
      body: JSON.stringify({ tenant_id: "1" }),
    });
  });

  it("maps an unavailable tenant to a typed 404 error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(emptyResponse(404)));

    await expect(selectTenant("999")).rejects.toMatchObject({
      status: 404,
      code: "tenant_not_found",
    });
  });
});

describe("tenant settings", () => {
  it("confirms the active tenant context", async () => {
    const settings = { id: 1, name: "Shop A", timezone: "UTC" };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(settings));
    vi.stubGlobal("fetch", fetchMock);

    await expect(getTenantSettings()).resolves.toEqual(settings);
    expect(fetchMock).toHaveBeenCalledWith("/api/tenant/settings/", {
      method: "GET",
      credentials: "same-origin",
    });
  });

  it("recognizes the real ambiguous-context response", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          error: "multiple_tenant_selection_required",
          message: "Select one tenant before using scoped APIs.",
        }, 409),
      ),
    );

    await expect(getTenantSettings()).rejects.toMatchObject({
      status: 409,
      code: "multiple_tenant_selection_required",
    });
  });

  it("does not convert settings failures into an authenticated result", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Unavailable" }, 500)));

    await expect(getTenantSettings()).rejects.toBeInstanceOf(AuthRequestError);
  });
});

describe("logout and persistence", () => {
  it("clears the in-memory CSRF token after logout", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockResolvedValueOnce(jsonResponse({ csrf_token: "csrf-logout" }));
    await bootstrapCsrf();
    fetchMock.mockResolvedValueOnce(emptyResponse(200));

    await logout();
    expect(getCsrfToken()).toBeNull();
    expect(fetchMock).toHaveBeenLastCalledWith("/api/auth/logout/", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": "csrf-logout",
      },
    });
  });

  it("does not clear CSRF when the server rejects logout", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockResolvedValueOnce(jsonResponse({ csrf_token: "csrf-failed-logout" }));
    await bootstrapCsrf();
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "Forbidden" }, 403));

    await expect(logout()).rejects.toMatchObject({ status: 403, code: "logout_failed" });
    expect(getCsrfToken()).toBe("csrf-failed-logout");
  });

  it("does not access browser storage", async () => {
    let localStorageAccessed = false;
    let sessionStorageAccessed = false;
    const localDescriptor = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
    const sessionDescriptor = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");

    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      get() {
        localStorageAccessed = true;
        return undefined;
      },
    });
    Object.defineProperty(globalThis, "sessionStorage", {
      configurable: true,
      get() {
        sessionStorageAccessed = true;
        return undefined;
      },
    });

    try {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ csrf_token: "csrf-storage" })));
      await bootstrapCsrf();
    } finally {
      if (localDescriptor) Object.defineProperty(globalThis, "localStorage", localDescriptor);
      else Reflect.deleteProperty(globalThis, "localStorage");
      if (sessionDescriptor) Object.defineProperty(globalThis, "sessionStorage", sessionDescriptor);
      else Reflect.deleteProperty(globalThis, "sessionStorage");
    }

    expect(localStorageAccessed).toBe(false);
    expect(sessionStorageAccessed).toBe(false);
  });
});
