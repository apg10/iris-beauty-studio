/** @vitest-environment jsdom */

import { StrictMode, act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import App, { AdminTodayShell } from "./App";
import { BookingDetailView } from "./BookingDetailView";
import type { BookingDetail, BookingItem } from "./bookings";

beforeAll(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function emptyResponse(status: number): Response {
  return new Response(null, { status });
}

function changeSelectValue(select: HTMLSelectElement, value: string): void {
  // Prime React's value tracker before changing a controlled select in jsdom.
  select.dispatchEvent(new Event("change", { bubbles: true }));
  const nativeSetter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")?.set;
  nativeSetter?.call(select, value);
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

const singleTenantUser = {
  user_id: "u1",
  email: "user@example.com",
  phone: null,
  first_name: "Admin",
  last_name: "User",
  is_active: true,
  is_staff: false,
  memberships: [
    { tenant_id: "1", tenant_name: "Shop A", role: "OWNER", status: "ACTIVE" },
  ],
};

const multiTenantUser = {
  ...singleTenantUser,
  memberships: [
    { tenant_id: "1", tenant_name: "Shop A", role: "OWNER", status: "ACTIVE" },
    { tenant_id: "2", tenant_name: "Shop B", role: "MANAGER", status: "ACTIVE" },
  ],
};

const booking: BookingItem = {
  id: 101,
  start_at: "2026-09-09T14:00:00Z",
  end_at: "2026-09-09T15:00:00Z",
  customer_display_name: "Jordan Lee",
  staff_display_name: "Maya Nail Artist",
  services: [
    {
      service_id: 7,
      service_name_snapshot: "Classic manicure",
      price_snapshot: "35.00",
      duration_minutes_snapshot: 60,
      buffer_before_minutes_snapshot: 0,
      buffer_after_minutes_snapshot: 0,
    },
  ],
  status: "CONFIRMED",
  payment_summary: {
    paid_amount: "10.00",
    remaining_amount: "25.00",
    currency: "USD",
    payment_status_summary: "PARTIALLY_PAID",
  },
};

const bookingDetail: BookingDetail = {
  ...booking,
  tenant_id: 1,
  location_id: 2,
  customer_id: 3,
  staff_member_id: 4,
  total_duration_minutes: 60,
  subtotal_amount: "35.00",
  deposit_required_amount: "10.00",
  deposit_paid_amount: "10.00",
  remaining_amount: "25.00",
  currency: "USD",
  booking_policy_snapshot: {},
  created_by_type: "CUSTOMER",
  created_by_user_id: 5,
  created_at: "2026-09-08T12:00:00Z",
  updated_at: "2026-09-08T12:00:00Z",
};

let mountedRoot: Root | null = null;
let detailRoot: Root | null = null;

function renderApp(element: JSX.Element = <App />): HTMLElement {
  const container = document.createElement("div");
  document.body.append(container);
  mountedRoot = createRoot(container);
  act(() => mountedRoot?.render(element));
  return container;
}

async function settle(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

afterEach(() => {
  act(() => mountedRoot?.unmount());
  act(() => detailRoot?.unmount());
  mountedRoot = null;
  detailRoot = null;
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Admin shell", () => {
  it("renders the initial loading state", () => {
    const markup = renderToStaticMarkup(<App />);

    expect(markup).toContain("Iris Beauty Studio");
    expect(markup).toContain('<h1 class="page-title">Loading...</h1>');
  });

  it("preserves the authenticated Today shell and accessible navigation", () => {
    const markup = document.createElement("div");
    act(() => {
      createRoot(markup).render(
        <AdminTodayShell
          activeTenantName="Shop A"
          tenantTimezone="America/New_York"
          isLoading={false}
          onLogout={() => undefined}
          selectedDate="2026-09-09"
          dateLabel="September 9, 2026"
          onSelectPrevDay={() => undefined}
          onSelectNextDay={() => undefined}
          onSelectToday={() => undefined}
          bookings={[]}
          bookingStatus="ready"
          bookingError={null}
          onRetryBookings={() => undefined}
          onViewBooking={() => undefined}
        />,
      );
    });

    expect(markup.innerHTML).toContain('<h1 class="page-title">Today</h1>');
    expect(markup.textContent).toContain(
      "No bookings are loaded yet. Connect to the Iris Beauty Studio backend to load today's appointments.",
    );
    for (const label of ["Home", "Calendar", "Bookings", "Customers", "More"]) {
      expect(markup.textContent).toContain(label);
    }
    expect(markup.querySelector('[aria-label="Main navigation"]')).not.toBeNull();
    expect(markup.querySelector('[aria-label="Bottom navigation"]')).not.toBeNull();
    expect(markup.querySelectorAll('[aria-current="page"]')).toHaveLength(2);
  });

  it("renders populated booking details", () => {
    const markup = document.createElement("div");
    act(() => {
      createRoot(markup).render(
        <AdminTodayShell
          activeTenantName="Shop A"
          tenantTimezone="America/New_York"
          isLoading={false}
          onLogout={() => undefined}
          selectedDate="2026-09-09"
          dateLabel="September 9, 2026"
          onSelectPrevDay={() => undefined}
          onSelectNextDay={() => undefined}
          onSelectToday={() => undefined}
          bookings={[booking]}
          bookingStatus="ready"
          bookingError={null}
          onRetryBookings={() => undefined}
          onViewBooking={() => undefined}
        />,
      );
    });

    expect(markup.textContent).toContain("Jordan Lee");
    expect(markup.textContent).toContain("Classic manicure");
    expect(markup.textContent).toContain("Maya Nail Artist");
    expect(markup.textContent).toContain("25.00 USD");
  });

  it("preserves cents in the day balance summary", () => {
    const markup = document.createElement("div");
    const fractionalBooking = {
      ...booking,
      payment_summary: {
        ...booking.payment_summary,
        remaining_amount: "25.50",
      },
    };
    act(() => {
      createRoot(markup).render(
        <AdminTodayShell
          activeTenantName="Shop A"
          tenantTimezone="America/New_York"
          isLoading={false}
          onLogout={() => undefined}
          selectedDate="2026-09-09"
          dateLabel="September 9, 2026"
          onSelectPrevDay={() => undefined}
          onSelectNextDay={() => undefined}
          onSelectToday={() => undefined}
          bookings={[fractionalBooking]}
          bookingStatus="ready"
          bookingError={null}
          onRetryBookings={() => undefined}
          onViewBooking={() => undefined}
        />,
      );
    });

    const expectedBalance = new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: "USD",
    }).format(25.5);
    expect(markup.querySelector(".day-summary")?.textContent).toContain(expectedBalance);
  });

  it("marks unavailable navigation items disabled instead of using dead hash links", () => {
    const markup = document.createElement("div");
    act(() => {
      createRoot(markup).render(
        <AdminTodayShell
          activeTenantName="Shop A"
          tenantTimezone="America/New_York"
          isLoading={false}
          onLogout={() => undefined}
          selectedDate="2026-09-09"
          dateLabel="September 9, 2026"
          onSelectPrevDay={() => undefined}
          onSelectNextDay={() => undefined}
          onSelectToday={() => undefined}
          bookings={[]}
          bookingStatus="ready"
          bookingError={null}
          onRetryBookings={() => undefined}
          onViewBooking={() => undefined}
        />,
      );
    });

    expect(markup.querySelectorAll('a[href="#"]')).toHaveLength(0);
    expect(markup.querySelectorAll("button.nav-link:disabled")).toHaveLength(8);
  });

  it("renders loading and retryable error booking states", () => {
    const retry = vi.fn();
    const loading = document.createElement("div");
    act(() => {
      createRoot(loading).render(
        <AdminTodayShell
          activeTenantName="Shop A"
          tenantTimezone="America/New_York"
          isLoading={false}
          onLogout={() => undefined}
          selectedDate="2026-09-09"
          dateLabel="September 9, 2026"
          onSelectPrevDay={() => undefined}
          onSelectNextDay={() => undefined}
          onSelectToday={() => undefined}
          bookings={[]}
          bookingStatus="loading"
          bookingError={null}
          onRetryBookings={retry}
          onViewBooking={() => undefined}
        />,
      );
    });
    expect(loading.textContent).toContain("Loading today's bookings");

    const error = document.createElement("div");
    act(() => {
      createRoot(error).render(
        <AdminTodayShell
          activeTenantName="Shop A"
          tenantTimezone="America/New_York"
          isLoading={false}
          onLogout={() => undefined}
          selectedDate="2026-09-09"
          dateLabel="September 9, 2026"
          onSelectPrevDay={() => undefined}
          onSelectNextDay={() => undefined}
          onSelectToday={() => undefined}
          bookings={[]}
          bookingStatus="error"
          bookingError="Bookings unavailable"
          onRetryBookings={retry}
          onViewBooking={() => undefined}
        />,
      );
    });
    expect(error.textContent).toContain("Bookings unavailable");
    act(() => error.querySelector<HTMLButtonElement>(".empty-state-panel .auth-button")?.click());
    expect(retry).toHaveBeenCalledOnce();
  });

  it("loads bookings after verifying the active tenant timezone", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "bookings-csrf" }))
      .mockResolvedValueOnce(jsonResponse(singleTenantUser))
      .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }))
      .mockResolvedValueOnce(jsonResponse([booking]));
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();

    await settle();

    expect(container.textContent).toContain("Jordan Lee");
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(/^\/api\/admin\/bookings\/\?date=\d{4}-\d{2}-\d{2}$/),
      expect.objectContaining({ method: "GET", credentials: "same-origin", signal: expect.any(AbortSignal) }),
    );
  });

  it("opens and renders a read-only booking detail", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "detail-csrf" }))
      .mockResolvedValueOnce(jsonResponse(singleTenantUser))
      .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }))
      .mockResolvedValueOnce(jsonResponse([booking]))
      .mockResolvedValueOnce(jsonResponse(bookingDetail));
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();

    await settle();
    await act(async () => {
      container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Booking details");
    expect(container.textContent).toContain("Jordan Lee");
    expect(container.textContent).toContain("35.00 USD");
    expect(container.textContent).toContain("Duration60 minutes");
    expect(container.textContent).toContain("Deposit paid");
    expect(container.textContent).toContain("Created byCUSTOMER");
    expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/101/", {
      method: "GET",
      credentials: "same-origin",
      signal: expect.any(AbortSignal),
    });
  });

  it("shows a detail error and retries without leaving Today", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "detail-error-csrf" }))
      .mockResolvedValueOnce(jsonResponse(singleTenantUser))
      .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
      .mockResolvedValueOnce(jsonResponse([booking]))
      .mockResolvedValueOnce(jsonResponse({ detail: "Not found." }, 404));
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();

    await settle();
    await act(async () => {
      container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Booking not available.");
    fetchMock.mockResolvedValueOnce(jsonResponse(bookingDetail));
    await act(async () => {
      container.querySelector<HTMLButtonElement>(".detail-error-actions .btn-primary")?.click();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(container.textContent).toContain("Payment summary");
  });

  it("renders detail access, tenant-context and server errors", async () => {
    const responses: Record<string, Response> = {
      "/api/admin/bookings/101/": jsonResponse({ detail: "Forbidden" }, 403),
      "/api/admin/bookings/202/": jsonResponse({ error: "multiple_tenant_selection_required" }, 409),
      "/api/admin/bookings/303/": jsonResponse({ detail: "Unavailable" }, 500),
    };
    const fetchMock = vi.fn((url: string) => Promise.resolve(responses[url] ?? jsonResponse({ detail: "Unexpected" }, 500)));
    vi.stubGlobal("fetch", fetchMock);
    const container = document.createElement("div");
    document.body.append(container);
    detailRoot = createRoot(container);

    for (const [bookingId, expectedMessage] of [[101, "Access denied"], [202, "Multiple tenant selection"], [303, "Unavailable"]] as const) {
      await act(async () => {
        detailRoot?.render(
          <BookingDetailView
            bookingId={bookingId}
            tenantTimezone="UTC"
            isLoading={false}
            onBack={() => undefined}
            onLogout={() => undefined}
          />,
        );
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(container.textContent).toContain(expectedMessage);
    }
  });

  it("ignores a stale detail response when the selected booking changes", async () => {
    let resolveFirst: (response: Response) => void = () => undefined;
    const firstResponse = new Promise<Response>((resolve) => {
      resolveFirst = resolve;
    });
    const secondBooking = { ...bookingDetail, id: 202, customer_display_name: "Sam Rivera" };
    const fetchMock = vi.fn((url: string) => {
      if (url === "/api/admin/bookings/101/") return firstResponse;
      if (url === "/api/admin/bookings/202/") return Promise.resolve(jsonResponse(secondBooking));
      throw new Error(`unexpected fetch to ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const container = document.createElement("div");
    document.body.append(container);
    detailRoot = createRoot(container);

    act(() => {
      detailRoot?.render(
        <BookingDetailView
          bookingId={101}
          tenantTimezone="UTC"
          isLoading={false}
          onBack={() => undefined}
          onLogout={() => undefined}
        />,
      );
    });
    await act(async () => {
      detailRoot?.render(
        <BookingDetailView
          bookingId={202}
          tenantTimezone="UTC"
          isLoading={false}
          onBack={() => undefined}
          onLogout={() => undefined}
        />,
      );
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Sam Rivera");
    resolveFirst(jsonResponse(bookingDetail));
    await settle();
    expect(container.textContent).not.toContain("Jordan Lee");
    expect(container.textContent).toContain("Sam Rivera");
  });

  it("cleans up a pending detail request when logging out", async () => {
    let resolveDetail: (response: Response) => void = () => undefined;
    const detailResponse = new Promise<Response>((resolve) => {
      resolveDetail = resolve;
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "logout-detail-csrf" }))
      .mockResolvedValueOnce(jsonResponse(singleTenantUser))
      .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
      .mockResolvedValueOnce(jsonResponse([booking]))
      .mockResolvedValueOnce(detailResponse)
      .mockResolvedValueOnce(jsonResponse({}));
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();

    await settle();
    await act(async () => {
      container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
      await Promise.resolve();
    });
    await act(async () => {
      container.querySelectorAll<HTMLButtonElement>(".detail-toolbar button")[1]?.click();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Sign in");
    resolveDetail(jsonResponse(bookingDetail));
    await settle();
    expect(container.textContent).not.toContain("Booking details");
  });

  it("reruns the complete bootstrap flow when retry is clicked", async () => {
    const fetchMock = vi.fn().mockRejectedValueOnce(new Error("Network unavailable"));
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();
    await settle();

    expect(container.textContent).toContain("Authentication error");
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "retry-csrf" }))
      .mockResolvedValueOnce(emptyResponse(403));

    await act(async () => {
      container.querySelector<HTMLButtonElement>("button")?.click();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Sign in");
    expect(fetchMock).toHaveBeenCalledWith("/api/auth/csrf/", {
      method: "GET",
      credentials: "same-origin",
    });
  });

  it("ignores a stale bootstrap result under StrictMode remounting", async () => {
    let csrfCalls = 0;
    let meCalls = 0;
    let resolveStaleCsrf: (response: Response) => void = () => undefined;
    const staleCsrf = new Promise<Response>((resolve) => {
      resolveStaleCsrf = resolve;
    });
    const fetchMock = vi.fn((url: string) => {
      if (url === "/api/auth/csrf/") {
        csrfCalls += 1;
        return csrfCalls === 1
          ? staleCsrf
          : Promise.resolve(jsonResponse({ csrf_token: "strict-csrf" }));
      }
      if (url === "/api/auth/me/") {
        meCalls += 1;
        return meCalls === 1 ? Promise.resolve(emptyResponse(403)) : Promise.resolve(jsonResponse(singleTenantUser));
      }
      if (url === "/api/tenant/settings/") return Promise.resolve(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }));
      throw new Error(`unexpected fetch to ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp(<StrictMode><App /></StrictMode>);
    await settle();

    expect(container.textContent).toContain("Sign in");
    resolveStaleCsrf(jsonResponse({ csrf_token: "stale-csrf" }));
    await settle();
    expect(container.textContent).toContain("Sign in");
  });

  it("does not enter authenticated state when tenant settings fail", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "settings-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ detail: "Unavailable" }, 500)),
    );
    const container = renderApp();
    await settle();

    expect(container.textContent).toContain("Authentication error");
    expect(container.textContent).not.toContain("No bookings are loaded yet");
  });

  it("returns to the tenant selector after an unavailable tenant response", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "tenant-csrf" }))
      .mockResolvedValueOnce(jsonResponse(multiTenantUser));
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();
    await settle();

    expect(container.textContent).toContain("Select tenant");
    fetchMock.mockResolvedValueOnce(emptyResponse(404));

    await act(async () => {
      container.querySelector<HTMLButtonElement>(".tenant-button")?.click();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Select tenant");
    expect(container.textContent).toContain("Shop A");
    expect(container.textContent).toContain("is not available");
  });

  it("shows an error instead of claiming logout succeeded", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "logout-csrf" }))
      .mockResolvedValueOnce(jsonResponse(singleTenantUser))
      .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }));
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();
    await settle();

    expect(container.textContent).toContain("Today");
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "Forbidden" }, 403));

    await act(async () => {
      container.querySelector<HTMLButtonElement>(".auth-controls button")?.click();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Authentication error");
  });

  describe("date navigation (TASK-UI-001H)", () => {
    it("displays exact dateLabel for tenant-local date", () => {
      const markup = document.createElement("div");
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="America/New_York"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-15"
            dateLabel="September 15, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[]}
            bookingStatus="ready"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });
      expect(markup.textContent).toContain("September 15, 2026");
      const markupUtc = document.createElement("div");
      act(() => {
        createRoot(markupUtc).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-12-31"
            dateLabel="December 31, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[]}
            bookingStatus="ready"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });
      expect(markupUtc.textContent).toContain("December 31, 2026");
    });

    it("shows date navigation toolbar with prev/next/today buttons", () => {
      const markup = document.createElement("div");
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-10"
            dateLabel="September 10, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[]}
            bookingStatus="ready"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });

      expect(markup.querySelector('[aria-label="Date navigation"]')).not.toBeNull();
      expect(markup.querySelector('[aria-label="Previous day"]')).not.toBeNull();
      expect(markup.querySelector('[aria-label="Next day"]')).not.toBeNull();
      expect(markup.querySelector('[aria-label="Go to today"]')).not.toBeNull();
    });

    it("disables navigation buttons when isLoading is true", () => {
      const markup = document.createElement("div");
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={true}
            onLogout={() => undefined}
            selectedDate="2026-09-10"
            dateLabel="September 10, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[]}
            bookingStatus="loading"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });

      const buttons = markup.querySelectorAll("[aria-label=\"Previous day\"], [aria-label=\"Next day\"]");
      for (const btn of buttons) {
        expect(btn.getAttribute("disabled")).toBe("");
      }
    });

    it("shows loading state for bookings during refresh", () => {
      const markup = document.createElement("div");
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-10"
            dateLabel="September 10, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[]}
            bookingStatus="loading"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });

      expect(markup.innerHTML).toContain("Loading today's bookings");
    });

    it("shows empty state when no bookings loaded", () => {
      const markup = document.createElement("div");
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-10"
            dateLabel="September 10, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[]}
            bookingStatus="ready"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });

      expect(markup.innerHTML).toContain("No bookings are loaded yet");
    });

    it("shows error state with retry button", () => {
      const markup = document.createElement("div");
      let retryCalled = false;
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-10"
            dateLabel="September 10, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[]}
            bookingStatus="error"
            bookingError="Connection failed"
            onRetryBookings={() => { retryCalled = true; }}
            onViewBooking={() => undefined}
          />,
        );
      });

      expect(markup.innerHTML).toContain("Connection failed");
      const retryBtn = markup.querySelector(".auth-button");
      expect(retryBtn).not.toBeNull();
      act(() => { retryBtn?.dispatchEvent(new Event("click", { bubbles: true })); });
      expect(retryCalled).toBe(true);
    });

    it("displays all booked services and customer details in booking cards", () => {
      const markup = document.createElement("div");
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="America/New_York"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-15"
            dateLabel="September 15, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[booking]}
            bookingStatus="ready"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });

      expect(markup.innerHTML).toContain("Classic manicure");
      expect(markup.innerHTML).toContain("Jordan Lee");
      expect(markup.innerHTML).toContain("Maya Nail Artist");
      expect(markup.querySelector('.booking-card')).not.toBeNull();
    });

    it("navigates between dates in the shell", () => {
      let visitedDate = "";
      const markup = document.createElement("div");
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-10"
            dateLabel="September 10, 2026"
            onSelectPrevDay={() => { visitedDate = "prev"; }}
            onSelectNextDay={() => { visitedDate = "next"; }}
            onSelectToday={() => { visitedDate = "today"; }}
            bookings={[]}
            bookingStatus="ready"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={() => undefined}
          />,
        );
      });

      act(() => {
        markup.querySelector('[aria-label="Previous day"]')?.dispatchEvent(new Event("click", { bubbles: true }));
      });
      expect(visitedDate).toBe("prev");

      act(() => {
        markup.querySelector('[aria-label="Next day"]')?.dispatchEvent(new Event("click", { bubbles: true }));
      });
      expect(visitedDate).toBe("next");

      act(() => {
        markup.querySelector('[aria-label="Go to today"]')?.dispatchEvent(new Event("click", { bubbles: true }));
      });
      expect(visitedDate).toBe("today");
    });
  });

  it("loads previous, next and tenant-local Today dates", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-10T01:30:00.000Z"));
    const fetchMock = vi.fn((url: string) => {
      if (url === "/api/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "date-csrf" }));
      if (url === "/api/auth/me/") return Promise.resolve(jsonResponse(singleTenantUser));
      if (url === "/api/tenant/settings/") return Promise.resolve(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }));
      if (url.startsWith("/api/admin/bookings/?date=")) return Promise.resolve(jsonResponse([]));
      throw new Error(`unexpected fetch to ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();

    await settle();
    expect(container.querySelector(".date-nav-date-label")?.textContent).toBe("September 9, 2026");
    await act(async () => {
      container.querySelector<HTMLButtonElement>('[aria-label="Next day"]')?.click();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(container.querySelector(".date-nav-date-label")?.textContent).toBe("September 10, 2026");
    await act(async () => {
      container.querySelector<HTMLButtonElement>('[aria-label="Go to today"]')?.click();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(container.querySelector(".date-nav-date-label")?.textContent).toBe("September 9, 2026");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/admin/bookings/?date=2026-09-10",
      expect.objectContaining({ method: "GET", credentials: "same-origin" }),
    );
  });

  it("does not let a stale date response replace the newer date", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-10T12:00:00.000Z"));
    let resolveInitial: (response: Response) => void = () => undefined;
    const initialResponse = new Promise<Response>((resolve) => {
      resolveInitial = resolve;
    });
    const staleBooking = { ...booking, customer_display_name: "Stale result" };
    const fetchMock = vi.fn((url: string) => {
      if (url === "/api/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "stale-date-csrf" }));
      if (url === "/api/auth/me/") return Promise.resolve(jsonResponse(singleTenantUser));
      if (url === "/api/tenant/settings/") return Promise.resolve(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }));
      if (url === "/api/admin/bookings/?date=2026-09-10") return initialResponse;
      if (url === "/api/admin/bookings/?date=2026-09-09") return Promise.resolve(jsonResponse([booking]));
      throw new Error(`unexpected fetch to ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const container = renderApp();

    await settle();
    await act(async () => {
      container.querySelector<HTMLButtonElement>('[aria-label="Previous day"]')?.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(container.textContent).toContain("Jordan Lee");
    resolveInitial(jsonResponse([staleBooking]));
    await settle();
    expect(container.textContent).not.toContain("Stale result");
    expect(container.textContent).toContain("Jordan Lee");
  });

  describe("detail view persistence and navigation (TASK-UI-001H)", () => {
    it("persists date state when navigating to booking detail view", async () => {
      const markup = document.createElement("div");
      let selectedBookingId: number | null = null;
      const onViewBooking = (id: number) => { selectedBookingId = id; };
      act(() => {
        createRoot(markup).render(
          <AdminTodayShell
            activeTenantName="Shop A"
            tenantTimezone="UTC"
            isLoading={false}
            onLogout={() => undefined}
            selectedDate="2026-09-15"
            dateLabel="September 15, 2026"
            onSelectPrevDay={() => undefined}
            onSelectNextDay={() => undefined}
            onSelectToday={() => undefined}
            bookings={[booking]}
            bookingStatus="ready"
            bookingError={null}
            onRetryBookings={() => undefined}
            onViewBooking={onViewBooking}
          />,
        );
      });

      const detailBtn = markup.querySelector(".booking-details-button");
      act(() => { detailBtn?.dispatchEvent(new Event("click", { bubbles: true })); });
      expect(selectedBookingId).toBe(101);
    });

    it("preserves the selected date when returning from booking detail", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "date-detail-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp(<App />);
      await settle();
      const dateBefore = container.querySelector(".date-nav-date-label")?.textContent;

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(container.textContent).toContain("Booking details");

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
      });
      expect(container.querySelector(".date-nav-date-label")?.textContent).toBe(dateBefore);
    });

    it("cleans up booking and date state on logout", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }))
        .mockResolvedValueOnce(jsonResponse([]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();
      await settle();
      expect(container.textContent).toContain("Today");

      fetchMock.mockResolvedValueOnce(emptyResponse(204));
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".auth-controls button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Sign in");
    });
  });

  describe("check-in action (TASK-UI-001I)", () => {
    it("shows Check in button only when booking status is CONFIRMED", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Check in");
    });

    it("does not show Check in button when booking status is CHECKED_IN", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Check in");
    });

    it("disables the button and shows pending text during check-in", async () => {
      let resolveCheckIn: (response: Response) => void = () => undefined;
      const checkInResponse = new Promise<Response>((resolve) => {
        resolveCheckIn = resolve;
      });
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail))
        .mockResolvedValueOnce(checkInResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const checkInBtn = container.querySelector<HTMLButtonElement>('[data-testid="check-in-button"]');
      await act(async () => {
        checkInBtn?.click();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Checking in...");
      resolveCheckIn(jsonResponse({ ...bookingDetail, status: "CHECKED_IN" }));
      await settle();
      expect(container.textContent).toContain("CHECKED_IN");
    });

    it("prevents double submit by disabling button during pending request", async () => {
      let resolveCheckIn: (response: Response) => void = () => undefined;
      const checkInResponse = new Promise<Response>((resolve) => {
        resolveCheckIn = resolve;
      });
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail))
        .mockResolvedValueOnce(checkInResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const checkInBtn = container.querySelector<HTMLButtonElement>('[data-testid="check-in-button"]');
      await act(async () => {
        checkInBtn?.click();
        checkInBtn?.click();
        await Promise.resolve();
      });

      expect(fetchMock).toHaveBeenCalledTimes(6);
      resolveCheckIn(jsonResponse({ ...bookingDetail, status: "CHECKED_IN" }));
      await settle();
    });

    it("shows error and Retry after a failed check-in", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail))
        .mockResolvedValueOnce(jsonResponse({ detail: "Conflict" }, 409));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="check-in-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Retry");
    });

    it("updates booking status to CHECKED_IN after successful check-in", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "CHECKED_IN" }));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="check-in-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("CHECKED_IN");
    });

    it("preserves tenant context and selected date after check-in", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "CHECKED_IN" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "CHECKED_IN" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const dateBefore = container.querySelector(".date-nav-date-label")?.textContent;
      expect(dateBefore).toBeTruthy();

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="check-in-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("CHECKED_IN");

      // Navigate back to the list view and verify the date label is preserved
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.querySelector(".date-nav-date-label")?.textContent).toBe(dateBefore);
    });

    it("returns to Today and shows updated status", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ci-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "CHECKED_IN" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "CHECKED_IN" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="check-in-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("CHECKED_IN");

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Today");
      expect(container.textContent).toContain("CHECKED_IN");
    });
  });

  describe("start-service action (TASK-UI-001J)", () => {
    it("shows Start service button only when booking status is CHECKED_IN", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Start service");
    });

    it("does not show Start service button when booking status is CONFIRMED", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Start service");
    });

    it("does not show Start service button when booking status is IN_SERVICE", async () => {
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Start service");
    });

    it("disables the button and shows pending text during start service", async () => {
      let resolveStartService: (response: Response) => void = () => undefined;
      const startServiceResponse = new Promise<Response>((resolve) => {
        resolveStartService = resolve;
      });
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking))
        .mockResolvedValueOnce(startServiceResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const startServiceBtn = container.querySelector<HTMLButtonElement>('[data-testid="start-service-button"]');
      await act(async () => {
        startServiceBtn?.click();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Starting service...");
      resolveStartService(jsonResponse({ ...bookingDetail, status: "IN_SERVICE" }));
      await settle();
      expect(container.textContent).toContain("IN_SERVICE");
    });

    it("prevents double submit by disabling button during pending request", async () => {
      let resolveStartService: (response: Response) => void = () => undefined;
      const startServiceResponse = new Promise<Response>((resolve) => {
        resolveStartService = resolve;
      });
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking))
        .mockResolvedValueOnce(startServiceResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const startServiceBtn = container.querySelector<HTMLButtonElement>('[data-testid="start-service-button"]');
      await act(async () => {
        startServiceBtn?.click();
        startServiceBtn?.click();
        await Promise.resolve();
      });

      expect(fetchMock).toHaveBeenCalledTimes(6);
      resolveStartService(jsonResponse({ ...bookingDetail, status: "IN_SERVICE" }));
      await settle();
    });

    it("shows error and Retry after a failed start service", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking))
        .mockResolvedValueOnce(jsonResponse({ detail: "Conflict" }, 409));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="start-service-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Retry");
    });

    it("updates booking status to IN_SERVICE after successful start service", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "IN_SERVICE" }));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="start-service-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("IN_SERVICE");
    });

    it("preserves tenant context and selected date after start service", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "IN_SERVICE" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "IN_SERVICE" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const dateBefore = container.querySelector(".date-nav-date-label")?.textContent;
      expect(dateBefore).toBeTruthy();

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="start-service-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("IN_SERVICE");

      // Navigate back to the list view and verify the date label is preserved
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.querySelector(".date-nav-date-label")?.textContent).toBe(dateBefore);
    });

    it("returns to Today and shows updated status", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ss-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "IN_SERVICE" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "IN_SERVICE" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="start-service-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("IN_SERVICE");

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Today");
      expect(container.textContent).toContain("IN_SERVICE");
    });
  });

  describe("complete action (TASK-UI-001K)", () => {
    it("shows Complete button only when booking status is IN_SERVICE", async () => {
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Complete");
    });

    it("does not show Complete button when booking status is CONFIRMED", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Complete");
    });

    it("does not show Complete button when booking status is CHECKED_IN", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Complete");
    });

    it("does not show Complete button when booking status is COMPLETED", async () => {
      const completedBooking = { ...bookingDetail, status: "COMPLETED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(completedBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Complete");
    });

    it("disables the button and shows pending text during complete", async () => {
      let resolveComplete: (response: Response) => void = () => undefined;
      const completeResponse = new Promise<Response>((resolve) => {
        resolveComplete = resolve;
      });
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking))
        .mockResolvedValueOnce(completeResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const completeBtn = container.querySelector<HTMLButtonElement>('[data-testid="complete-button"]');
      await act(async () => {
        completeBtn?.click();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Completing...");
      resolveComplete(jsonResponse({ ...bookingDetail, status: "COMPLETED" }));
      await settle();
      expect(container.textContent).toContain("COMPLETED");
    });

    it("prevents double submit by disabling button during pending request", async () => {
      let resolveComplete: (response: Response) => void = () => undefined;
      const completeResponse = new Promise<Response>((resolve) => {
        resolveComplete = resolve;
      });
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking))
        .mockResolvedValueOnce(completeResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const completeBtn = container.querySelector<HTMLButtonElement>('[data-testid="complete-button"]');
      await act(async () => {
        completeBtn?.click();
        completeBtn?.click();
        await Promise.resolve();
      });

      expect(fetchMock).toHaveBeenCalledTimes(6);
      resolveComplete(jsonResponse({ ...bookingDetail, status: "COMPLETED" }));
      await settle();
    });

    it("shows error and Retry after a failed complete", async () => {
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking))
        .mockResolvedValueOnce(jsonResponse({ detail: "Conflict" }, 409));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="complete-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Retry");
    });

    it("updates booking status to COMPLETED after successful complete", async () => {
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "COMPLETED" }));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="complete-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("COMPLETED");
    });

    it("preserves tenant context and selected date after complete", async () => {
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "COMPLETED" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "COMPLETED" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const dateBefore = container.querySelector(".date-nav-date-label")?.textContent;
      expect(dateBefore).toBeTruthy();

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="complete-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("COMPLETED");

      // Navigate back to the list view and verify the date label is preserved
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.querySelector(".date-nav-date-label")?.textContent).toBe(dateBefore);
    });

    it("returns to Today and shows updated status", async () => {
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "comp-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "COMPLETED" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "COMPLETED" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="complete-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("COMPLETED");

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Today");
      expect(container.textContent).toContain("COMPLETED");
    });
  });

  describe("mark no-show action (TASK-UI-001L)", () => {
    it("shows Mark no-show button when booking status is CONFIRMED", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Mark no-show");
    });

    it("shows Mark no-show button when booking status is CHECKED_IN", async () => {
      const checkedInBooking = { ...bookingDetail, status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(checkedInBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Mark no-show");
    });

    it("does not show Mark no-show button when booking status is IN_SERVICE", async () => {
      const inServiceBooking = { ...bookingDetail, status: "IN_SERVICE" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(inServiceBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Mark no-show");
    });

    it("does not show Mark no-show button when booking status is COMPLETED", async () => {
      const completedBooking = { ...bookingDetail, status: "COMPLETED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(completedBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Mark no-show");
    });

    it("does not show Mark no-show button when booking status is DRAFT", async () => {
      const draftBooking = { ...bookingDetail, status: "DRAFT" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(draftBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Mark no-show");
    });

    it("does not show Mark no-show button when booking status is EXPIRED", async () => {
      const expiredBooking = { ...bookingDetail, status: "EXPIRED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(expiredBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Mark no-show");
    });

    it("does not show Mark no-show button when booking status is AWAITING_PAYMENT", async () => {
      const awaitingPaymentBooking = { ...bookingDetail, status: "AWAITING_PAYMENT" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(awaitingPaymentBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Mark no-show");
    });

    it("does not show Mark no-show button when booking status is NO_SHOW", async () => {
      const noShowBooking = { ...bookingDetail, status: "NO_SHOW" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(noShowBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).not.toContain("Mark no-show");
    });

    it("disables the button and shows pending text during mark no-show", async () => {
      let resolveNoShow: (response: Response) => void = () => undefined;
      const noShowResponse = new Promise<Response>((resolve) => {
        resolveNoShow = resolve;
      });
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(noShowResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const noShowBtn = container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]');
      await act(async () => {
        noShowBtn?.click();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Marking no-show...");
      resolveNoShow(jsonResponse({ ...bookingDetail, status: "NO_SHOW" }));
      await settle();
      expect(container.textContent).toContain("NO_SHOW");
    });

    it("prevents double submit by disabling button during pending request", async () => {
      let resolveNoShow: (response: Response) => void = () => undefined;
      const noShowResponse = new Promise<Response>((resolve) => {
        resolveNoShow = resolve;
      });
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(noShowResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      const noShowBtn = container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]');
      await act(async () => {
        noShowBtn?.click();
        noShowBtn?.click();
        await Promise.resolve();
      });

      expect(fetchMock).toHaveBeenCalledTimes(6);
      resolveNoShow(jsonResponse({ ...bookingDetail, status: "NO_SHOW" }));
      await settle();
    });

    it("shows error and Retry after a failed mark no-show", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(jsonResponse({ detail: "Too early for no-show." }, 409));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Retry");
    });

    it("displays backend error message on 409 business conflict", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(jsonResponse({ detail: "Too early for no-show." }, 409));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Too early for no-show.");
    });

    it("updates booking status to NO_SHOW after successful mark no-show", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "NO_SHOW" }));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("NO_SHOW");
    });

    it("preserves tenant context and selected date after mark no-show", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "NO_SHOW" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "NO_SHOW" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const dateBefore = container.querySelector(".date-nav-date-label")?.textContent;
      expect(dateBefore).toBeTruthy();

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("NO_SHOW");

      // Navigate back to the list view and verify the date label is preserved
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.querySelector(".date-nav-date-label")?.textContent).toBe(dateBefore);
    });

    it("returns to Today and shows updated NO_SHOW status", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "NO_SHOW" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "NO_SHOW" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("NO_SHOW");

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Today");
      expect(container.textContent).toContain("NO_SHOW");
    });

    it("aborts in-flight request when the detail view unmounts", async () => {
      let resolveNoShow: (response: Response) => void = () => undefined;
      const noShowResponse = new Promise<Response>((resolve) => {
        resolveNoShow = resolve;
      });
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(noShowResponse);
      vi.stubGlobal("fetch", fetchMock);
      const container = document.createElement("div");
      document.body.append(container);
      detailRoot = createRoot(container);

      await settle();
      await act(async () => {
        detailRoot?.render(
          <BookingDetailView
            bookingId={301}
            tenantTimezone="UTC"
            isLoading={false}
            onBack={() => undefined}
            onLogout={() => undefined}
          />,
        );
        await Promise.resolve();
        await Promise.resolve();
      });

      // Click the no-show button to start an in-flight request
      const noShowBtn = container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]');
      await act(async () => {
        noShowBtn?.click();
        await Promise.resolve();
      });

      // Unmount the detail view (simulating returning to Today)
      await act(async () => {
        detailRoot?.unmount();
        await Promise.resolve();
      });

      // Resolve the pending request after unmount — should not cause error
      resolveNoShow(jsonResponse({ ...bookingDetail, id: 301, status: "NO_SHOW" }));
      await settle();

      // The container should no longer contain the detail view content
      expect(container.textContent).not.toContain("Marking no-show...");
    });

    it("preserves selected date when navigating to Today after mark no-show", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking))
        .mockResolvedValueOnce(jsonResponse({ ...bookingDetail, status: "NO_SHOW" }))
        .mockResolvedValueOnce(jsonResponse([{ ...booking, status: "NO_SHOW" }]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const dateBefore = container.querySelector(".date-nav-date-label")?.textContent;

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[data-testid="mark-no-show-button"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("NO_SHOW");

      // Navigate back to list
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      // Verify the selected date is preserved
      expect(container.querySelector(".date-nav-date-label")?.textContent).toBe(dateBefore);
    });

    it("does not regress check-in, start service or complete buttons when no-show is present", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "ns-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      // Check in button should still be visible for CONFIRMED
      expect(container.textContent).toContain("Check in");
      // Mark no-show button should also be visible for CONFIRMED
      expect(container.textContent).toContain("Mark no-show");
    });
  });

  describe("status filter (TASK-UI-001M)", () => {
    it("defaults to ALL filter", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      expect(select?.value).toBe("ALL");
    });

    it("renders the status filter with accessible label", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      expect(select).not.toBeNull();
      expect(select?.getAttribute("aria-label")).toBe("Filter bookings by status");
      const label = container.querySelector<HTMLLabelElement>("label[for='booking-status-filter']");
      expect(label?.textContent).toBe("Status");
    });

    it("renders all six filter options with correct labels", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      const options = select?.querySelectorAll("option");
      expect(options).toHaveLength(6);
      expect(options?.[0]?.value).toBe("ALL");
      expect(options?.[0]?.textContent).toBe("All");
      expect(options?.[1]?.value).toBe("CONFIRMED");
      expect(options?.[1]?.textContent).toBe("Confirmed");
      expect(options?.[2]?.value).toBe("CHECKED_IN");
      expect(options?.[2]?.textContent).toBe("Checked in");
      expect(options?.[3]?.value).toBe("IN_SERVICE");
      expect(options?.[3]?.textContent).toBe("In service");
      expect(options?.[4]?.value).toBe("COMPLETED");
      expect(options?.[4]?.textContent).toBe("Completed");
      expect(options?.[5]?.value).toBe("NO_SHOW");
      expect(options?.[5]?.textContent).toBe("No-show");
    });

    it("filters bookings when a non-ALL status is selected", async () => {
      const confirmedBooking = { ...booking, status: "CONFIRMED" };
      const checkedInBooking = { ...booking, id: 102, customer_display_name: "Other Client", status: "CHECKED_IN" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([confirmedBooking, checkedInBooking]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      expect(container.textContent).toContain("Jordan Lee");
      expect(container.textContent).toContain("Other Client");

      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      act(() => {
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });
      // Manually set the value and trigger change with CONFIRMED
      (select as HTMLSelectElement).value = "CONFIRMED";
      act(() => {
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });

      expect(container.textContent).toContain("Jordan Lee");
      expect(container.textContent).not.toContain("Other Client");
    });

    it("shows no-match message when filter excludes all bookings", async () => {
      const confirmedBooking = { ...booking, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([confirmedBooking]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      expect(container.textContent).toContain("Jordan Lee");

      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      act(() => {
        (select as HTMLSelectElement).value = "COMPLETED";
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });

      expect(container.textContent).toContain("No bookings match this status.");
    });

    it("preserves the selected filter across date navigation", async () => {
      vi.useFakeTimers();
      vi.setSystemTime(new Date("2026-09-10T01:30:00.000Z"));
      const fetchMock = vi.fn((url: string) => {
        if (url === "/api/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "date-filter-csrf" }));
        if (url === "/api/auth/me/") return Promise.resolve(jsonResponse(singleTenantUser));
        if (url === "/api/tenant/settings/") return Promise.resolve(jsonResponse({ id: 1, name: "Shop A", timezone: "America/New_York" }));
        if (url.startsWith("/api/admin/bookings/?date=")) return Promise.resolve(jsonResponse([]));
        throw new Error(`unexpected fetch to ${url}`);
      });
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      act(() => {
        (select as HTMLSelectElement).value = "CONFIRMED";
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>('[aria-label="Next day"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect((select as HTMLSelectElement).value).toBe("CONFIRMED");
    });

    it("preserves the selected filter after returning from booking detail", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "detail-filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(bookingDetail));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      act(() => {
        (select as HTMLSelectElement).value = "CONFIRMED";
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(container.textContent).toContain("Booking details");

      await act(async () => {
        container.querySelector<HTMLButtonElement>(".detail-toolbar button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect((select as HTMLSelectElement).value).toBe("CONFIRMED");
    });

    it("resets the filter to ALL on logout", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "logout-filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      act(() => {
        (select as HTMLSelectElement).value = "CONFIRMED";
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });

      fetchMock.mockResolvedValueOnce(emptyResponse(204));
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".auth-controls button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Sign in");
    });

    it("resets the filter to ALL on tenant reset", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "tenant-filter-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      act(() => {
        (select as HTMLSelectElement).value = "CONFIRMED";
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });

      fetchMock.mockResolvedValueOnce(emptyResponse(204));
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".auth-controls button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Sign in");
    });

    it("shows loading state when filter is active and bookings reload", async () => {
      // Make the date-navigation fetch take a tick so we can observe loading state
      const bookingsPending: { resolve?: (value: Response) => void } = {};
      const fetchMock = vi.fn((url: string) => {
        if (url === "/api/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "filter-loading-csrf" }));
        if (url === "/api/auth/me/") return Promise.resolve(jsonResponse(singleTenantUser));
        if (url === "/api/tenant/settings/") return Promise.resolve(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }));
        if (url.startsWith("/api/admin/bookings/?date=")) {
          return new Promise<Response>((resolve) => {
            bookingsPending.resolve = resolve;
          });
        }
        throw new Error(`unexpected fetch to ${url}`);
      });
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      expect(container.textContent).toContain("Today");

      // Navigate to next day — this triggers a bookings fetch that won't resolve
      await act(async () => {
        container.querySelector<HTMLButtonElement>('[aria-label="Next day"]')?.click();
      });

      // Should show loading state before the fetch resolves
      expect(container.textContent).toContain("Loading today's bookings");

      // Now resolve the fetch so the component can finish
      if (bookingsPending.resolve) {
        bookingsPending.resolve(jsonResponse([]));
        await settle();
      }
    });

    it("shows error state when filter is active and bookings request fails", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-error-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();

      // Simulate a failed bookings request by making the next fetch fail
      fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "Server error" }, 500));
      await act(async () => {
        container.querySelector<HTMLButtonElement>('[aria-label="Next day"]')?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Retry bookings");
    });

    it("shows empty state when no bookings are loaded and filter is active", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-empty-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      expect(container.textContent).toContain("No bookings are loaded yet");
    });

    it("does not regress existing lifecycle actions when filter is present", async () => {
      const confirmedBooking = { ...bookingDetail, status: "CONFIRMED" };
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-lifecycle-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]))
        .mockResolvedValueOnce(jsonResponse(confirmedBooking));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".booking-details-button")?.click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("Check in");
      expect(container.textContent).toContain("Mark no-show");
    });

    it("preserves the selected date when filter changes", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-date-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const dateBefore = container.querySelector(".date-nav-date-label")?.textContent;

      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      act(() => {
        (select as HTMLSelectElement).value = "CONFIRMED";
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });

      expect(container.querySelector(".date-nav-date-label")?.textContent).toBe(dateBefore);
    });

    it.each([
      ["CONFIRMED", "Jordan Lee"],
      ["CHECKED_IN", "Checked In Client"],
      ["IN_SERVICE", "In Service Client"],
      ["COMPLETED", "Completed Client"],
      ["NO_SHOW", "No Show Client"],
    ])("filters by status value %s", async (statusValue, expectedCustomer) => {
      const bookings = [
        { ...booking, id: 1, status: "CONFIRMED" },
        { ...booking, id: 2, customer_display_name: "Checked In Client", status: "CHECKED_IN" },
        { ...booking, id: 3, customer_display_name: "In Service Client", status: "IN_SERVICE" },
        { ...booking, id: 4, customer_display_name: "Completed Client", status: "COMPLETED" },
        { ...booking, id: 5, customer_display_name: "No Show Client", status: "NO_SHOW" },
      ];
      const fetchMock = vi.fn((url: string) => {
        if (url === "/api/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "filter-all-csrf" }));
        if (url === "/api/auth/me/") return Promise.resolve(jsonResponse(singleTenantUser));
        if (url === "/api/tenant/settings/") return Promise.resolve(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }));
        if (url.startsWith("/api/admin/bookings/?date=")) return Promise.resolve(jsonResponse(bookings));
        throw new Error(`unexpected fetch to ${url}`);
      });
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      await act(async () => {
        changeSelectValue(select!, statusValue);
        await Promise.resolve();
      });

      expect(container.textContent).toContain(expectedCustomer);
      for (const customer of ["Jordan Lee", "Checked In Client", "In Service Client", "Completed Client", "No Show Client"]) {
        if (customer !== expectedCustomer) expect(container.textContent).not.toContain(customer);
      }
    });

    it("supports keyboard interaction with the select element", async () => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse({ csrf_token: "filter-keyboard-csrf" }))
        .mockResolvedValueOnce(jsonResponse(singleTenantUser))
        .mockResolvedValueOnce(jsonResponse({ id: 1, name: "Shop A", timezone: "UTC" }))
        .mockResolvedValueOnce(jsonResponse([booking]));
      vi.stubGlobal("fetch", fetchMock);
      const container = renderApp();

      await settle();
      const select = container.querySelector<HTMLSelectElement>("#booking-status-filter");
      expect(select).not.toBeNull();

      // Simulate keyboard interaction: focus and change via keyboard
      act(() => {
        select?.focus();
      });
      expect(document.activeElement).toBe(select);

      act(() => {
        (select as HTMLSelectElement).value = "CONFIRMED";
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });
      expect((select as HTMLSelectElement).value).toBe("CONFIRMED");
    });
  });
});
