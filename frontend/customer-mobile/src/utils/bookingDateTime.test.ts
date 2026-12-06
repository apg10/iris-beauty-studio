/**
 * bookingDateTime.test.ts
 *
 * Adversarial tests for location-authoritative timezone presentation.
 * These tests use one ISO instant to verify that the helpers respect the
 * provided IANA timezone — not the host device's timezone.
 */

import {
  calendarDateFromInstant,
  formatCustomerTime,
  formatCustomerCalendarDate,
  isValidIanaTimeZone,
} from "./bookingDateTime";

describe("isValidIanaTimeZone", () => {
  it("accepts a valid IANA timezone and rejects missing or invalid values", () => {
    expect(isValidIanaTimeZone("America/New_York")).toBe(true);
    expect(isValidIanaTimeZone(null)).toBe(false);
    expect(isValidIanaTimeZone("Not/A_Timezone")).toBe(false);
  });
});

describe("calendarDateFromInstant", () => {
  /**
   * TEST 1 — Same instant, different location calendar date.
   *
   * UTC 2024-12-31T13:30:00Z is:
   *   - 2025-01-01 in Australia/Sydney (AEDT, UTC+11)
   *   - 2024-12-31 in America/Los_Angeles (PST, UTC-8)
   */
  it("returns Jan 1 for Sydney but Dec 31 for LA on the same instant", () => {
    const instant = new Date("2024-12-31T13:30:00Z");

    expect(calendarDateFromInstant(instant, "Australia/Sydney")).toBe(
      "2025-01-01",
    );
    expect(calendarDateFromInstant(instant, "America/Los_Angeles")).toBe(
      "2024-12-31",
    );
  });
});

describe("formatCustomerTime", () => {
  /**
   * TEST 2 — Location-authoritative 12-hour time crossing midnight.
   *
   * UTC 2024-12-31T13:30:00Z is 00:30 AEDT on Jan 1 in Sydney,
   * which must display as "12:30 AM" (uppercase).
   */
  it("returns uppercase AM/PM for a Sydney instant that crosses midnight", () => {
    const instant = new Date("2024-12-31T13:30:00Z");

    expect(formatCustomerTime(instant.toISOString(), "Australia/Sydney")).toBe(
      "12:30 AM",
    );
  });
});

describe("formatCustomerCalendarDate", () => {
  /**
   * TEST 3 — Verify that a YYYY-MM-DD calendar date is presented without
   * any device-local timezone shift.
   *
   * 2026-10-09 is a Friday in the Gregorian calendar.
   * If we accidentally convert through a device-local timezone, the weekday
   * or month/day could be wrong — this test catches that bug.
   */
  it("formats '2026-10-09' as 'Friday, October 9'", () => {
    expect(formatCustomerCalendarDate("2026-10-09")).toBe(
      "Friday, October 9",
    );
  });

  /**
   * TEST 4 — Another date with a different weekday to confirm determinism.
   *
   * 2026-10-05 is a Monday in the Gregorian calendar.
   */
  it("formats '2026-10-05' as 'Monday, October 5'", () => {
    expect(formatCustomerCalendarDate("2026-10-05")).toBe(
      "Monday, October 5",
    );
  });
});
