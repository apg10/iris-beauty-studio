/**
 * bookingDateTime.ts
 *
 * Pure, deterministic, side-effect-free helpers for customer-facing
 * date and time presentation in a location-authoritative IANA timezone.
 *
 * The selected Location IANA timezone is authoritative.
 * Backend ISO instants are preserved exactly; helpers are presentation-only.
 */

/* ------------------------------------------------------------------ */
/* 1. calendarDateFromInstant                                          */
/* ------------------------------------------------------------------ */

/**
 * Given a JavaScript Date instant and an IANA timezone, return that
 * timezone's calendar date as YYYY-MM-DD.
 *
 * Uses Intl.DateTimeFormat + formatToParts — never getFullYear / getMonth / getDate.
 */
export function calendarDateFromInstant(
  date: Date,
  timeZone: string,
): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone,
  }).formatToParts(date);

  const year = parts.find((p) => p.type === "year")?.value ?? "";
  const month = parts.find((p) => p.type === "month")?.value ?? "";
  const day = parts.find((p) => p.type === "day")?.value ?? "";

  return `${year}-${month}-${day}`;
}

/**
 * Return true only for a non-empty IANA timezone accepted by Intl.
 * Customer-facing booking presentation must fail closed rather than falling
 * back to the device timezone when a location has bad timezone data.
 */
export function isValidIanaTimeZone(timeZone: string | null | undefined): timeZone is string {
  if (timeZone == null || timeZone.trim().length === 0) return false;

  try {
    new Intl.DateTimeFormat("en-US", { timeZone }).format();
    return true;
  } catch {
    return false;
  }
}

/* ------------------------------------------------------------------ */
/* 2. addCalendarDays                                                  */
/* ------------------------------------------------------------------ */

/**
 * Given a YYYY-MM-DD calendar date and N, add N calendar days without
 * using the device timezone.
 *
 * Strategy:
 *   - Parse YYYY-MM-DD into three numbers (y, m, d) via explicit parseInt.
 *   - Build a UTC-based Date with Date.UTC(...).
 *   - Use setUTCDate / getUTC* for safe neutral calendar arithmetic.
 *   - Return YYYY-MM-DD directly from UTC parts — no IANA timezone reinterpretation.
 *
 * This approach is deterministic, side-effect-free, and independent of the
 * host device's timezone.
 */
export function addCalendarDays(
  calendarDate: string,
  n: number,
): string {
  const [yearStr, monthStr, dayStr] = calendarDate.split("-");
  if (yearStr == null || monthStr == null || dayStr == null) {
    throw new Error(
      `addCalendarDays: expected YYYY-MM-DD but got "${calendarDate}"`,
    );
  }

  const year = parseInt(yearStr, 10);
  const month = parseInt(monthStr, 10);
  const day = parseInt(dayStr, 10);

  if (Number.isNaN(year) || Number.isNaN(month) || Number.isNaN(day)) {
    throw new Error(
      `addCalendarDays: date components must be numbers — got "${calendarDate}"`,
    );
  }

  // Build a UTC-based Date, then use setUTCDate for safe calendar arithmetic.
  const base = new Date(Date.UTC(year, month - 1, day));
  base.setUTCDate(base.getUTCDate() + n);

  // Return YYYY-MM-DD directly from UTC parts — no IANA timezone reinterpretation.
  const y = String(base.getUTCFullYear());
  const m = String(base.getUTCMonth() + 1).padStart(2, "0");
  const d = String(base.getUTCDate()).padStart(2, "0");

  return `${y}-${m}-${d}`;
}

/* ------------------------------------------------------------------ */
/* 3. formatCustomerTime                                               */
/* ------------------------------------------------------------------ */

/**
 * Given an ISO datetime instant and an IANA timezone, format a customer-
 * facing 12-hour time string such as "9:00 AM" or "10:30 PM".
 *
 * Uses Intl.DateTimeFormat + formatToParts — never getHours / getMinutes.
 */
export function formatCustomerTime(
  isoInstant: string,
  timeZone: string,
): string {
  const date = new Date(isoInstant);
  if (Number.isNaN(date.getTime())) {
    throw new Error(
      `formatCustomerTime: invalid ISO datetime — got "${isoInstant}"`,
    );
  }

  const parts = new Intl.DateTimeFormat("en-AU", {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZone,
  }).formatToParts(date);

  const hour = parts.find((p) => p.type === "hour")?.value ?? "";
  const minute = parts.find((p) => p.type === "minute")?.value ?? "";
  const dayPeriod = (parts.find((p) => p.type === "dayPeriod")?.value ?? "").toUpperCase();

  return `${hour}:${minute} ${dayPeriod}`;
}

/* ------------------------------------------------------------------ */
/* 4. formatCustomerCalendarDate                                       */
/* ------------------------------------------------------------------ */

/**
 * Given a location-authoritative YYYY-MM-DD calendar date, return a
 * human-readable customer-facing string such as "Friday, October 9".
 *
 * The input is NOT an instant — it is a pure calendar date that was
 * already selected in the location's timezone.  We must NOT reinterpret
 * it through the device local timezone.
 *
 * Strategy:
 *   - Parse YYYY-MM-DD into (y, m, d) with explicit parseInt.
 *   - Build a neutral Date via Date.UTC(y, m - 1, d).
 *   - Format with Intl.DateTimeFormat + timeZone: 'UTC' so the result is
 *     fully deterministic and independent of the host device timezone.
 *   - Pin locale to en-US for stable day/month names and ordering.
 */
export function formatCustomerCalendarDate(calendarDate: string): string {
  const [yearStr, monthStr, dayStr] = calendarDate.split("-");
  if (yearStr == null || monthStr == null || dayStr == null) {
    throw new Error(
      `formatCustomerCalendarDate: expected YYYY-MM-DD but got "${calendarDate}"`,
    );
  }

  const year = parseInt(yearStr, 10);
  const month = parseInt(monthStr, 10);
  const day = parseInt(dayStr, 10);

  if (Number.isNaN(year) || Number.isNaN(month) || Number.isNaN(day)) {
    throw new Error(
      `formatCustomerCalendarDate: date components must be numbers — got "${calendarDate}"`,
    );
  }

  // Build a neutral UTC-based Date from the calendar fields.
  const date = new Date(Date.UTC(year, month - 1, day));

  // Use timeZone: 'UTC' so we read back exactly the calendar fields we
  // passed in — never shifted by the device local timezone.
  const parts = new Intl.DateTimeFormat("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  }).formatToParts(date);

  const weekday = parts.find((p) => p.type === "weekday")?.value ?? "";
  const monthName = parts.find((p) => p.type === "month")?.value ?? "";
  const dayNum = parts.find((p) => p.type === "day")?.value ?? "";

  return `${weekday}, ${monthName} ${dayNum}`;
}
