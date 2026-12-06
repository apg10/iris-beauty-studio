/** @vitest-environment jsdom */

import { afterEach, describe, expect, it, vi } from "vitest";

// Top-level mock for auth so checkInBooking captures our test CSRF token
vi.mock("./auth", () => ({
  getCsrfToken: () => "test-csrf-token",
}));

import {
  AccessDeniedError,
  checkInBooking,
  completeBooking,
  fetchBookingDetail,
  fetchBookingsForDate,
  fetchTodayBookings,
  formatTenantDate,
  displayDateLabel,
  markNoShowBooking,
  navigatePreviousDay,
  navigateNextDay,
  navigateToday,
  NetworkOrServerError,
  startServiceBooking,
  TenantContextRequiredError,
} from "./bookings";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("bookings API", () => {
  it("derives the request date from the tenant timezone", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-10T01:30:00.000Z"));
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([]));
    vi.stubGlobal("fetch", fetchMock);

    await fetchTodayBookings("America/New_York");

    expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/?date=2026-09-09", {
      method: "GET",
      credentials: "same-origin",
    });
    expect(formatTenantDate("UTC", new Date("2026-09-10T01:30:00.000Z"))).toBe("2026-09-10");
  });

  it("returns the backend's plain array response", async () => {
    const bookings = [{ id: 1, status: "CONFIRMED" }];
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(bookings)));

    await expect(fetchTodayBookings("UTC")).resolves.toEqual(bookings);
  });

  it("maps access and tenant-context failures to typed errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Forbidden" }, 403)));
    await expect(fetchTodayBookings("UTC")).rejects.toBeInstanceOf(AccessDeniedError);

    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ error: "multiple_tenant_selection_required" }, 409)));
    await expect(fetchTodayBookings("UTC")).rejects.toBeInstanceOf(TenantContextRequiredError);
  });

  it("fetches a detail object with the same-origin request contract", async () => {
    const detail = { id: 101, status: "CONFIRMED", services: [], payment_summary: {} };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(detail));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await expect(fetchBookingDetail(101, controller.signal)).resolves.toEqual(detail);
    expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/101/", {
      method: "GET",
      credentials: "same-origin",
      signal: controller.signal,
    });
  });

  it("rejects inaccessible and malformed detail responses", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Not found." }, 404)));
    await expect(fetchBookingDetail(101)).rejects.toMatchObject({ status: 404 });

    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse(null)));
    await expect(fetchBookingDetail(101)).rejects.toBeInstanceOf(NetworkOrServerError);
  });

  it("preserves detail access and tenant-context error types", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Forbidden" }, 403)));
    await expect(fetchBookingDetail(101)).rejects.toBeInstanceOf(AccessDeniedError);

    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ error: "multiple_tenant_selection_required" }, 409)));
    await expect(fetchBookingDetail(101)).rejects.toBeInstanceOf(TenantContextRequiredError);
  });

  it("formats fetchBookingsForDate URL as YYYY-MM-DD date query param", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([{ id: 5 }]));
    vi.stubGlobal("fetch", fetchMock);

    await fetchBookingsForDate("2026-09-15");

    expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/?date=2026-09-15", {
      method: "GET",
      credentials: "same-origin",
    });
  });

  it("passes AbortSignal to fetchBookingsForDate when provided", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([{ id: 10 }]));
    vi.stubGlobal("fetch", fetchMock);

    await fetchBookingsForDate("2026-09-15", controller.signal);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/admin/bookings/?date=2026-09-15",
      expect.objectContaining({ signal: controller.signal }),
    );
  });

  it("navigates to previous calendar day in a given timezone", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-10T05:00:00.000Z"));

    const result = navigatePreviousDay("2026-09-10", "America/New_York");
    expect(result).toBe("2026-09-09");

    vi.setSystemTime(new Date("2026-09-10T04:00:00.000Z"));

    const resultEarly = navigatePreviousDay("2026-09-10", "America/New_York");
    expect(resultEarly).toBe("2026-09-09");
  });

  it("navigates to next calendar day in a given timezone", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-10T05:00:00.000Z"));

    const result = navigateNextDay("2026-09-10", "America/New_York");
    expect(result).toBe("2026-09-11");
  });

  it("navigates across month boundary correctly", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-30T05:00:00.000Z"));

    const nextMonth = navigateNextDay("2026-09-30", "UTC");
    expect(nextMonth).toBe("2026-10-01");
  });

  it("navigates across year boundary correctly", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-31T05:00:00.000Z"));

    const nextYear = navigateNextDay("2026-12-31", "UTC");
    expect(nextYear).toBe("2027-01-01");
  });

  it("resets to today using tenant-local time via navigateToday", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-10T12:00:00.000Z"));

    const today = navigateToday();
    expect(today).toBe("2026-09-10");
  });

  it("displays dateLabel for UTC timezone without drift", async () => {
    const utcLabel = displayDateLabel("2026-09-15", "UTC");
    expect(utcLabel).toBe("September 15, 2026");

    const decLabel = displayDateLabel("2026-12-31", "UTC");
    expect(decLabel).toBe("December 31, 2026");
  });

  describe("checkInBooking (TASK-UI-001I)", () => {
    it("sends POST to the exact check-in URL with same-origin credentials", async () => {
      const updatedBooking = { id: 101, status: "CHECKED_IN" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await checkInBooking(101);

      expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/101/check-in/", {
        method: "POST",
        credentials: "same-origin",
        headers: expect.objectContaining({ "Content-Type": "application/json" }),
        body: JSON.stringify({}),
        signal: undefined,
      });
    });

    it("includes X-CSRFToken header when a token exists in memory", async () => {
      const updatedBooking = { id: 101, status: "CHECKED_IN" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await checkInBooking(101);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/check-in/",
        expect.objectContaining({
          headers: expect.any(Object),
        }),
      );
      const callHeaders = (fetchMock.mock.calls[0][1] as RequestInit).headers;
      expect(callHeaders).toHaveProperty("X-CSRFToken", "test-csrf-token");
    });

    it("passes AbortSignal when provided", async () => {
      const controller = new AbortController();
      const updatedBooking = { id: 101, status: "CHECKED_IN" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await checkInBooking(101, controller.signal);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/check-in/",
        expect.objectContaining({ signal: controller.signal }),
      );
    });

    it("returns the updated booking with CHECKED_IN status on success", async () => {
      const updatedBooking = { id: 101, status: "CHECKED_IN" };
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(updatedBooking)));

      const result = await checkInBooking(101);

      expect(result.status).toBe("CHECKED_IN");
    });

    it("rejects with AccessDeniedError on 403", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Forbidden" }, 403)));
      await expect(checkInBooking(101)).rejects.toBeInstanceOf(AccessDeniedError);
    });

    it("rejects with NetworkOrServerError on 404", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Not found." }, 404)));
      await expect(checkInBooking(101)).rejects.toMatchObject({ status: 404 });
    });

    it("rejects with TenantContextRequiredError on 409", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ error: "multiple_tenant_selection_required" }, 409)));
      await expect(checkInBooking(101)).rejects.toBeInstanceOf(TenantContextRequiredError);
    });

    it("rejects with NetworkOrServerError on server errors (500)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Server error" }, 500)));
      await expect(checkInBooking(101)).rejects.toMatchObject({ status: 500 });
    });

    it("rejects with NetworkOrServerError on network failures (non-JSON body)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 502 })));
      await expect(checkInBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });

    it("rejects when response body is not a JSON object", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse([])));
      await expect(checkInBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });
  });

  describe("startServiceBooking (TASK-UI-001J)", () => {
    it("sends POST to the exact start-service URL with same-origin credentials", async () => {
      const updatedBooking = { id: 101, status: "IN_SERVICE" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await startServiceBooking(101);

      expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/101/start-service/", {
        method: "POST",
        credentials: "same-origin",
        headers: expect.objectContaining({ "Content-Type": "application/json" }),
        body: JSON.stringify({}),
        signal: undefined,
      });
    });

    it("includes X-CSRFToken header when a token exists in memory", async () => {
      const updatedBooking = { id: 101, status: "IN_SERVICE" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await startServiceBooking(101);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/start-service/",
        expect.objectContaining({
          headers: expect.any(Object),
        }),
      );
      const callHeaders = (fetchMock.mock.calls[0][1] as RequestInit).headers;
      expect(callHeaders).toHaveProperty("X-CSRFToken", "test-csrf-token");
    });

    it("passes AbortSignal when provided", async () => {
      const controller = new AbortController();
      const updatedBooking = { id: 101, status: "IN_SERVICE" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await startServiceBooking(101, controller.signal);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/start-service/",
        expect.objectContaining({ signal: controller.signal }),
      );
    });

    it("returns the updated booking with IN_SERVICE status on success", async () => {
      const updatedBooking = { id: 101, status: "IN_SERVICE" };
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(updatedBooking)));

      const result = await startServiceBooking(101);

      expect(result.status).toBe("IN_SERVICE");
    });

    it("rejects with AccessDeniedError on 403", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Forbidden" }, 403)));
      await expect(startServiceBooking(101)).rejects.toBeInstanceOf(AccessDeniedError);
    });

    it("rejects with NetworkOrServerError on 404", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Not found." }, 404)));
      await expect(startServiceBooking(101)).rejects.toMatchObject({ status: 404 });
    });

    it("rejects with TenantContextRequiredError on 409", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ error: "multiple_tenant_selection_required" }, 409)));
      await expect(startServiceBooking(101)).rejects.toBeInstanceOf(TenantContextRequiredError);
    });

    it("rejects with NetworkOrServerError on server errors (500)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Server error" }, 500)));
      await expect(startServiceBooking(101)).rejects.toMatchObject({ status: 500 });
    });

    it("rejects with NetworkOrServerError on network failures (non-JSON body)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 502 })));
      await expect(startServiceBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });

    it("rejects when response body is not a JSON object", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse([])));
      await expect(startServiceBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });
  });

  describe("completeBooking (TASK-UI-001K)", () => {
    it("sends POST to the exact complete URL with same-origin credentials", async () => {
      const updatedBooking = { id: 101, status: "COMPLETED" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await completeBooking(101);

      expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/101/complete/", {
        method: "POST",
        credentials: "same-origin",
        headers: expect.objectContaining({ "Content-Type": "application/json" }),
        body: JSON.stringify({}),
        signal: undefined,
      });
    });

    it("includes X-CSRFToken header when a token exists in memory", async () => {
      const updatedBooking = { id: 101, status: "COMPLETED" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await completeBooking(101);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/complete/",
        expect.objectContaining({
          headers: expect.any(Object),
        }),
      );
      const callHeaders = (fetchMock.mock.calls[0][1] as RequestInit).headers;
      expect(callHeaders).toHaveProperty("X-CSRFToken", "test-csrf-token");
    });

    it("passes AbortSignal when provided", async () => {
      const controller = new AbortController();
      const updatedBooking = { id: 101, status: "COMPLETED" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await completeBooking(101, controller.signal);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/complete/",
        expect.objectContaining({ signal: controller.signal }),
      );
    });

    it("returns the updated booking with COMPLETED status on success", async () => {
      const updatedBooking = { id: 101, status: "COMPLETED" };
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(updatedBooking)));

      const result = await completeBooking(101);

      expect(result.status).toBe("COMPLETED");
    });

    it("rejects with AccessDeniedError on 403", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Forbidden" }, 403)));
      await expect(completeBooking(101)).rejects.toBeInstanceOf(AccessDeniedError);
    });

    it("rejects with NetworkOrServerError on 404", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Not found." }, 404)));
      await expect(completeBooking(101)).rejects.toMatchObject({ status: 404 });
    });

    it("rejects with TenantContextRequiredError on 409", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ error: "multiple_tenant_selection_required" }, 409)));
      await expect(completeBooking(101)).rejects.toBeInstanceOf(TenantContextRequiredError);
    });

    it("rejects with NetworkOrServerError on server errors (500)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Server error" }, 500)));
      await expect(completeBooking(101)).rejects.toMatchObject({ status: 500 });
    });

    it("rejects with NetworkOrServerError on network failures (non-JSON body)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 502 })));
      await expect(completeBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });

    it("rejects when response body is not a JSON object", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse([])));
      await expect(completeBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });
  });

  describe("markNoShowBooking (TASK-UI-001L)", () => {
    it("sends POST to the exact mark-no-show URL with same-origin credentials", async () => {
      const updatedBooking = { id: 101, status: "NO_SHOW" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await markNoShowBooking(101);

      expect(fetchMock).toHaveBeenCalledWith("/api/admin/bookings/101/mark-no-show/", {
        method: "POST",
        credentials: "same-origin",
        headers: expect.objectContaining({ "Content-Type": "application/json" }),
        body: JSON.stringify({}),
        signal: undefined,
      });
    });

    it("includes X-CSRFToken header when a token exists in memory", async () => {
      const updatedBooking = { id: 101, status: "NO_SHOW" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await markNoShowBooking(101);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/mark-no-show/",
        expect.objectContaining({
          headers: expect.any(Object),
        }),
      );
      const callHeaders = (fetchMock.mock.calls[0][1] as RequestInit).headers;
      expect(callHeaders).toHaveProperty("X-CSRFToken", "test-csrf-token");
    });

    it("passes AbortSignal when provided", async () => {
      const controller = new AbortController();
      const updatedBooking = { id: 101, status: "NO_SHOW" };
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(updatedBooking));
      vi.stubGlobal("fetch", fetchMock);

      await markNoShowBooking(101, controller.signal);

      expect(fetchMock).toHaveBeenCalledWith(
        "/api/admin/bookings/101/mark-no-show/",
        expect.objectContaining({ signal: controller.signal }),
      );
    });

    it("returns the updated booking with NO_SHOW status on success", async () => {
      const updatedBooking = { id: 101, status: "NO_SHOW" };
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(updatedBooking)));

      const result = await markNoShowBooking(101);

      expect(result.status).toBe("NO_SHOW");
    });

    it("rejects with AccessDeniedError on 403", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Forbidden" }, 403)));
      await expect(markNoShowBooking(101)).rejects.toBeInstanceOf(AccessDeniedError);
    });

    it("rejects with NetworkOrServerError on 404", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Not found." }, 404)));
      await expect(markNoShowBooking(101)).rejects.toMatchObject({ status: 404 });
    });

    it("rejects with NetworkOrServerError on 409 (business conflict, not tenant error)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Too early for no-show." }, 409)));
      await expect(markNoShowBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });

    it("displays the backend error message on 409 business conflict", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Too early for no-show." }, 409)));
      await expect(markNoShowBooking(101)).rejects.toThrow("Too early for no-show.");
    });

    it("rejects with NetworkOrServerError on server errors (500)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Server error" }, 500)));
      await expect(markNoShowBooking(101)).rejects.toMatchObject({ status: 500 });
    });

    it("rejects with NetworkOrServerError on network failures (non-JSON body)", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 502 })));
      await expect(markNoShowBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });

    it("rejects when response body is not a JSON object", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse([])));
      await expect(markNoShowBooking(101)).rejects.toBeInstanceOf(NetworkOrServerError);
    });
  });
});
