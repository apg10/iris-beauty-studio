/// <reference types="jest" />

/**
 * Tests for useBookingFlow hook — booking selection flow state management.
 *
 * Verifies:
 * 1. service → nail technician flow
 * 2. correct backend identifiers used
 * 3. nail technician/date triggers correct availability request
 * 4. slots render from backend response
 * 5. empty availability state
 * 6. backend failure state
 * 7. upstream selection resets downstream state
 * 8. stale/out-of-order responses cannot overwrite newer state
 */

import { renderHook, act } from '@testing-library/react-native';
import { useBookingFlow, BookingService, BookingStaff, BookingSlot } from './useBookingFlow';
import type { CatalogLocation } from '../api/customerCatalog';

// ─── Mock API modules ────────────────────────────────────────────────

const mockFetchCatalog = jest.fn();
const mockFetchStaff = jest.fn();
const mockFetchAvailability = jest.fn();
const mockCreateGuestBookingHold = jest.fn();
const mockCreateBookingAttemptKey = jest.fn(() => 'attempt-key');

jest.mock('../api/customerCatalog', () => ({
  fetchCatalog: (...args: any[]) => mockFetchCatalog(...args),
}));

jest.mock('../api/customerStaff', () => ({
  fetchStaff: (...args: any[]) => mockFetchStaff(...args),
}));

jest.mock('../api/customerAvailability', () => {
  const actual = jest.requireActual('../api/customerAvailability');
  return {
    ...actual,
    fetchAvailability: (...args: any[]) => mockFetchAvailability(...args),
  };
});

jest.mock('../api/customerBooking', () => ({
  createGuestBookingHold: (...args: any[]) => mockCreateGuestBookingHold(...args),
  createBookingAttemptKey: () => mockCreateBookingAttemptKey(),
}));

// ─── Test Fixtures ───────────────────────────────────────────────────

const TEST_SERVICE_1: BookingService = {
  id: 1,
  name: 'Gel manicure',
  durationMinutes: 30,
  price: 25.0,
  currency: 'USD',
};

const TEST_SERVICE_2: BookingService = {
  id: 2,
  name: 'Nail art',
  durationMinutes: 20,
  price: 15.0,
  currency: 'USD',
};

const TEST_STAFF_1: BookingStaff = {
  id: 101,
  display_name: 'Alice Nail Artist',
  bio: 'Expert nail technician with 10 years experience',
  avatar_url: '',
};

const TEST_STAFF_2: BookingStaff = {
  id: 102,
  display_name: 'Bella Nail Artist',
  bio: 'Specialist in nail art',
  avatar_url: '',
};

const TEST_SLOT_1 = {
  start_at: '2026-09-20T10:00:00-04:00',
  end_at: '2026-09-20T10:30:00-04:00',
  staff_member_id: 101,
  staff_display_name: 'Alice Nail Artist',
};

const TEST_SLOT_2 = {
  start_at: '2026-09-20T11:00:00-04:00',
  end_at: '2026-09-20T11:30:00-04:00',
  staff_member_id: 101,
  staff_display_name: 'Alice Nail Artist',
};

// ─── Helper to set up mock responses ─────────────────────────────────

function setupCatalogMock(services: BookingService[]) {
  mockFetchCatalog.mockResolvedValue({
    data: {
      tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
      locations: [{ id: 1, name: 'Main Location', timezone: 'America/New_York' }],
      services: services.map((s) => ({
        id: s.id,
        name: s.name,
        description: '',
        price: s.price.toFixed(2),
        duration_minutes: s.durationMinutes,
        currency: s.currency,
        category_name: null,
      })),
    },
  });
}

function setupStaffMock(staff: BookingStaff[]) {
  mockFetchStaff.mockResolvedValue({
    data: {
      service: { id: 1, name: 'Gel manicure' },
      location: { id: 1, name: 'Main Location' },
      staff,
    },
  });
}

function setupAvailabilityMock(slots: typeof TEST_SLOT_1[]) {
  mockFetchAvailability.mockResolvedValue({
    data: {
      tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio' },
      location: { id: 1, name: 'Main Location', timezone: 'America/New_York' },
      service: { id: 1, name: 'Gel manicure', duration_minutes: 30, price: '25.00', currency: 'USD' },
      date: '2026-09-20',
      staff: [
        { id: TEST_STAFF_1.id, display_name: TEST_STAFF_1.display_name },
        { id: TEST_STAFF_2.id, display_name: TEST_STAFF_2.display_name },
      ],
      slots,
    },
  });
}

function setupErrorMock(errorKind: string, message: string) {
  mockFetchCatalog.mockResolvedValue({
    error: { kind: errorKind as any, message },
  });
}

// ─── Multi-location catalog helper ────────────────────────────────────

function setupMultiLocationCatalogMock(
  locations: Array<{ id: number; name: string; timezone: string }>,
  services: BookingService[],
) {
  mockFetchCatalog.mockResolvedValue({
    data: {
      tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
      locations,
      services: services.map((s) => ({
        id: s.id,
        name: s.name,
        description: '',
        price: s.price.toFixed(2),
        duration_minutes: s.durationMinutes,
        currency: s.currency,
        category_name: null,
      })),
    },
  });
}

// ─── Test Suite ──────────────────────────────────────────────────────

describe('useBookingFlow — Booking Selection Flow', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  // ── Test 1: service → nail technician flow ─────────────────────────

  it('should show services first, then nail technicians after service selection', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);

    const { result } = await renderHook(() => useBookingFlow());

    // Initial state: catalog loading
    expect(result.current.catalogState.status).toBe('loaded');
    expect(result.current.services.length).toBe(1);
    expect(result.current.eligibleStaff.length).toBe(0);

    // Select service
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Staff should now be loaded (mocked)
    expect(mockFetchStaff).toHaveBeenCalledWith(
      expect.any(Object),
      TEST_SERVICE_1.id,
      1, // locationId from catalog
    );
  });

  // ── Test 2: correct backend identifiers used ──────────────────────

  it('should pass correct service_id and location_id to staff API', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);

    const { result } = await renderHook(() => useBookingFlow());

    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    expect(mockFetchStaff).toHaveBeenCalledWith(
      expect.any(Object),
      TEST_SERVICE_1.id, // service_id matches selected service
      1, // location_id from catalog
    );
  });

  // ── Test 3: nail technician/date triggers correct availability request

  it('should request availability when date is selected', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([TEST_SLOT_1]);

    const { result } = await renderHook(() => useBookingFlow());

    // Select service → location is set from catalog
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Select staff (availability now requires service + location + staff + date)
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    // Select date
    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    expect(mockFetchAvailability).toHaveBeenCalledWith(
      expect.any(Object),
      TEST_SERVICE_1.id,
      1, // location_id
      '2026-09-20',
      TEST_STAFF_1.id,
    );
  });

  // ── Test 4: slots render from backend response ───────────────────

  it('should display available slots from availability response', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([TEST_SLOT_1, TEST_SLOT_2]);

    const { result } = await renderHook(() => useBookingFlow());

    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Select staff (availability now requires service + location + staff + date)
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    expect(result.current.availableSlots).toHaveLength(2);
    expect(result.current.availableSlots[0].start_at).toBe(TEST_SLOT_1.start_at);
    expect(result.current.availableSlots[0].staff_member_id).toBe(TEST_STAFF_1.id);
  });

  // ── Test 5: empty availability state ─────────────────────────────

  it('should handle empty slots gracefully', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([]);

    const { result } = await renderHook(() => useBookingFlow());

    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Select staff (availability now requires service + location + staff + date)
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    expect(result.current.availableSlots).toHaveLength(0);
    expect(result.current.availabilityState.status).toBe('loaded');
  });

  // ── Test 6: backend failure state ────────────────────────────────

  it('should display error state when availability API fails', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    mockFetchAvailability.mockResolvedValue({
      error: { kind: 'HTTP_ERROR', message: 'Service unavailable' },
    });

    const { result } = await renderHook(() => useBookingFlow());

    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Select staff (availability now requires service + location + staff + date)
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    expect(result.current.availabilityState.status).toBe('error');
    if (result.current.availabilityState.status === 'error') {
      expect(result.current.availabilityState.error.message).toBe('Service unavailable');
    }
  });

  // ── Test 7: upstream selection resets downstream state ───────────

  it('should clear nail technician/date/slot when service changes', async () => {
    setupCatalogMock([TEST_SERVICE_1, TEST_SERVICE_2]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([TEST_SLOT_1]);

    const { result } = await renderHook(() => useBookingFlow());

    // Select first service
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Select date
    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    expect(result.current.selectedDate).toBe('2026-09-20');

    // Change service — should clear downstream state
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_2.id);
    });

    expect(result.current.selectedStaffId).toBeNull();
    expect(result.current.selectedDate).toBeNull();
    expect(result.current.selectedSlotStart).toBeNull();
  });

  it('should clear date/slot when nail technician changes', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1, TEST_STAFF_2]);
    setupAvailabilityMock([TEST_SLOT_1]);

    const { result } = await renderHook(() => useBookingFlow());

    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Select first nail technician
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    expect(result.current.selectedDate).toBe('2026-09-20');

    // Change nail technician — should clear date/slot
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_2.id);
    });

    expect(result.current.selectedDate).toBeNull();
    expect(result.current.selectedSlotStart).toBeNull();
  });

  it('should clear slot when date changes', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([TEST_SLOT_1]);

    const { result } = await renderHook(() => useBookingFlow());

    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    // Select a slot
    await act(async () => {
      result.current.setSelectedSlotStart(TEST_SLOT_1.start_at, TEST_SLOT_1.end_at);
    });

    expect(result.current.selectedSlotStart).toBe(TEST_SLOT_1.start_at);

    // Change date — should clear slot
    await act(async () => {
      result.current.setSelectedDate('2026-09-21');
    });

    expect(result.current.selectedSlotStart).toBeNull();
  });

  // ── Test 8: stale/out-of-order responses cannot overwrite newer state ──

  it('should not allow stale availability response to overwrite newer state', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);

    const { result } = await renderHook(() => useBookingFlow());

    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    // Select staff (availability now requires service + location + staff + date)
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    // Simulate: first request for date 2026-09-20 (slow response)
    mockFetchAvailability.mockImplementation(
      () => new Promise((resolve) => setTimeout(() => resolve({ data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio' },
        location: { id: 1, name: 'Main Location', timezone: 'America/New_York' },
        service: { id: 1, name: 'Gel manicure', duration_minutes: 30, price: '25.00', currency: 'USD' },
        date: '2026-09-20',
        staff: [{ id: TEST_STAFF_1.id, display_name: TEST_STAFF_1.display_name }],
        slots: [TEST_SLOT_1],
      } }), 50)),
    );

    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    // Simulate: user changes date before slow response arrives
    const laterSlots = [
      {
        start_at: '2026-09-21T14:00:00-04:00',
        end_at: '2026-09-21T14:30:00-04:00',
        staff_member_id: TEST_STAFF_1.id,
        staff_display_name: TEST_STAFF_1.display_name,
      },
    ];

    mockFetchAvailability.mockImplementation(
      () => new Promise((resolve) => setTimeout(() => resolve({ data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio' },
        location: { id: 1, name: 'Main Location', timezone: 'America/New_York' },
        service: { id: 1, name: 'Gel manicure', duration_minutes: 30, price: '25.00', currency: 'USD' },
        date: '2026-09-21',
        staff: [{ id: TEST_STAFF_1.id, display_name: TEST_STAFF_1.display_name }],
        slots: laterSlots,
      } }), 10)),
    );

    // Change date (this aborts the previous request and starts a new one)
    await act(async () => {
      result.current.setSelectedDate('2026-09-21');
    });

    // Wait for both promises to settle
    await new Promise((resolve) => setTimeout(resolve, 100));

    // The availability state should reflect the LATEST request (2026-09-21), not the stale one (2026-09-20)
    expect(result.current.availabilityState.status).toBe('loaded');
    if (result.current.availabilityState.status === 'loaded') {
      expect(result.current.availableSlots[0].start_at).toBe(laterSlots[0].start_at);
    }
  });

  // ── Additional: booking context preservation ───────────────────────

  it('should preserve all selections in bookingContext for checkout', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([TEST_SLOT_1]);

    const { result } = await renderHook(() => useBookingFlow());

    // Complete the flow
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    await act(async () => {
      result.current.setSelectedSlotStart(TEST_SLOT_1.start_at, TEST_SLOT_1.end_at);
    });

    expect(result.current.bookingContext.serviceId).toBe(TEST_SERVICE_1.id);
    expect(result.current.bookingContext.staffId).toBe(TEST_STAFF_1.id);
    expect(result.current.bookingContext.date).toBe('2026-09-20');
    expect(result.current.bookingContext.slotStart).toBe(TEST_SLOT_1.start_at);
    expect(result.current.bookingContext.slotEnd).toBe(TEST_SLOT_1.end_at);
  });

  // ── Additional: catalog error handling ────────────────────────────

  it('should display error state when catalog API fails', async () => {
    setupErrorMock('NETWORK_OR_TIMEOUT', 'Unable to reach the catalog service');

    const { result } = await renderHook(() => useBookingFlow());

    // Wait for the initial fetch to complete
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(result.current.catalogState.status).toBe('error');
    if (result.current.catalogState.status === 'error') {
      expect(result.current.catalogState.error.kind).toBe('NETWORK_OR_TIMEOUT');
    }
  });

  // ── Canonical Location Semantics Tests ──────────────────────────────

  it('zero locations -> locationId is null', async () => {
    setupMultiLocationCatalogMock([], [TEST_SERVICE_1]);

    const { result } = await renderHook(() => useBookingFlow());

    expect(result.current.catalogState.status).toBe('loaded');
    expect(result.current.locations).toHaveLength(0);
    expect(result.current.locationId).toBeNull();
    expect(result.current.selectedLocation).toBeNull();
  });

  it('one location -> auto-selected with correct id and timezone', async () => {
    const testLocation: CatalogLocation = {
      id: 42,
      name: 'Downtown Branch',
      timezone: 'America/Los_Angeles',
    };
    setupMultiLocationCatalogMock([testLocation], [TEST_SERVICE_1]);

    const { result } = await renderHook(() => useBookingFlow());

    expect(result.current.catalogState.status).toBe('loaded');
    expect(result.current.locations).toHaveLength(1);
    expect(result.current.locationId).toBe(42);
    expect(result.current.selectedLocation).toEqual(testLocation);
  });

  it('two locations -> locationId remains null', async () => {
    const locA: CatalogLocation = { id: 10, name: 'Branch A', timezone: 'America/New_York' };
    const locB: CatalogLocation = { id: 20, name: 'Branch B', timezone: 'America/Chicago' };
    setupMultiLocationCatalogMock([locA, locB], [TEST_SERVICE_1]);

    const { result } = await renderHook(() => useBookingFlow());

    expect(result.current.catalogState.status).toBe('loaded');
    expect(result.current.locations).toHaveLength(2);
    expect(result.current.locationId).toBeNull();
    expect(result.current.selectedLocation).toBeNull();
  });

  it('explicit setLocationId works with multiple locations', async () => {
    const locA: CatalogLocation = { id: 10, name: 'Branch A', timezone: 'America/New_York' };
    const locB: CatalogLocation = { id: 20, name: 'Branch B', timezone: 'America/Chicago' };
    setupMultiLocationCatalogMock([locA, locB], [TEST_SERVICE_1]);

    const { result } = await renderHook(() => useBookingFlow());

    expect(result.current.locationId).toBeNull();

    await act(async () => {
      result.current.setLocationId(20);
    });

    expect(result.current.locationId).toBe(20);
    expect(result.current.selectedLocation).toEqual(locB);
  });

  it('changing location clears staff/date/slot but preserves service', async () => {
    const locA: CatalogLocation = { id: 10, name: 'Branch A', timezone: 'America/New_York' };
    const locB: CatalogLocation = { id: 20, name: 'Branch B', timezone: 'America/Chicago' };
    setupMultiLocationCatalogMock([locA], [TEST_SERVICE_1]);

    const { result } = await renderHook(() => useBookingFlow());

    // Auto-selected to locA
    expect(result.current.locationId).toBe(10);

    // Select a service and date first
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });
    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });
    expect(result.current.selectedDate).toBe('2026-09-20');

    // Change location to a new one (simulate by setting to locB via setLocationId)
    await act(async () => {
      result.current.setLocationId(20);
    });

    // Downstream cleared
    expect(result.current.selectedDate).toBeNull();
    expect(result.current.selectedSlotStart).toBeNull();
    expect(result.current.selectedSlotEnd).toBeNull();
    // Service preserved
    expect(result.current.selectedServiceId).toBe(TEST_SERVICE_1.id);
  });

  it('selectedLocation returns the correct object including timezone', async () => {
    const testLocation: CatalogLocation = {
      id: 7,
      name: 'Westside Studio',
      timezone: 'America/Denver',
    };
    setupMultiLocationCatalogMock([testLocation], [TEST_SERVICE_1]);

    const { result } = await renderHook(() => useBookingFlow());

    expect(result.current.selectedLocation).not.toBeNull();
    if (result.current.selectedLocation) {
      expect(result.current.selectedLocation.id).toBe(7);
      expect(result.current.selectedLocation.name).toBe('Westside Studio');
      expect(result.current.selectedLocation.timezone).toBe('America/Denver');
    }
  });

  // ── Lifecycle Regression Tests ──────────────────────────────────────

  it('staff effect re-run: second service change accepts response after cleanup', async () => {
    setupCatalogMock([TEST_SERVICE_1, TEST_SERVICE_2]);

    const { result } = await renderHook(() => useBookingFlow());

    // Select first service — triggers staff fetch for (service=1, loc=1)
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });

    expect(mockFetchStaff).toHaveBeenCalledTimes(1);

    // Select second service — cleanup fires (previously set mountedRef=false),
    // then staff effect re-runs with new deps, starting a second fetch
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_2.id);
    });

    expect(mockFetchStaff).toHaveBeenCalledTimes(2);

    // The hook must accept the second response — staffState should be loaded
    expect(result.current.staffState.status).toBe('loaded');
  });

  it('availability effect re-run: second date change accepts response after cleanup', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([TEST_SLOT_1]);

    const { result } = await renderHook(() => useBookingFlow());

    // Set up prerequisites
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });

    // First date selection — triggers availability fetch
    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });

    expect(mockFetchAvailability).toHaveBeenCalledTimes(1);
    expect(result.current.availabilityState.status).toBe('loaded');

    // Second date selection — cleanup fires (previously set mountedRef=false),
    // then availability effect re-runs with new deps, starting a second fetch
    await act(async () => {
      result.current.setSelectedDate('2026-09-21');
    });

    expect(mockFetchAvailability).toHaveBeenCalledTimes(2);

    // The hook must accept the second response — availabilityState should be loaded
    expect(result.current.availabilityState.status).toBe('loaded');
  });

  // ── Catalog Refresh Location Reconciliation Tests ───────────────────

  it('refresh with 2+ locations preserves an explicitly selected location that still exists', async () => {
    const locA: CatalogLocation = { id: 10, name: 'Branch A', timezone: 'America/New_York' };
    const locB: CatalogLocation = { id: 20, name: 'Branch B', timezone: 'America/Chicago' };
    const locC: CatalogLocation = { id: 30, name: 'Branch C', timezone: 'America/Los_Angeles' };

    // First catalog: [A, B]
    mockFetchCatalog.mockResolvedValue({
      data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
        locations: [locA, locB],
        services: [{ id: 1, name: 'Gel manicure', description: '', price: '25.00', duration_minutes: 30, currency: 'USD', category_name: null }],
      },
    });

    const { result } = await renderHook(() => useBookingFlow());

    expect(result.current.locationId).toBeNull(); // 2+ locations → no auto-select

    // User explicitly selects location B
    await act(async () => {
      result.current.setLocationId(20);
    });
    expect(result.current.locationId).toBe(20);

    // Refresh: catalog now has [A, B, C] — B still exists
    mockFetchCatalog.mockResolvedValue({
      data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
        locations: [locA, locB, locC],
        services: [{ id: 1, name: 'Gel manicure', description: '', price: '25.00', duration_minutes: 30, currency: 'USD', category_name: null }],
      },
    });

    await act(async () => {
      result.current.refreshCatalog();
    });

    // Wait for async update
    await new Promise((resolve) => setTimeout(resolve, 10));

    // B should still be selected (still exists in new catalog)
    expect(result.current.locationId).toBe(20);
  });

  it('refresh with 2+ locations clears an explicitly selected location that was removed', async () => {
    const locA: CatalogLocation = { id: 10, name: 'Branch A', timezone: 'America/New_York' };
    const locB: CatalogLocation = { id: 20, name: 'Branch B', timezone: 'America/Chicago' };

    // First catalog: [A, B]
    mockFetchCatalog.mockResolvedValue({
      data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
        locations: [locA, locB],
        services: [{ id: 1, name: 'Gel manicure', description: '', price: '25.00', duration_minutes: 30, currency: 'USD', category_name: null }],
      },
    });

    const { result } = await renderHook(() => useBookingFlow());

    expect(result.current.locationId).toBeNull(); // 2+ locations → no auto-select

    // User explicitly selects location B
    await act(async () => {
      result.current.setLocationId(20);
    });
    expect(result.current.locationId).toBe(20);

    // Refresh: catalog now has [A, C] — B was removed
    mockFetchCatalog.mockResolvedValue({
      data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
        locations: [locA, { id: 30, name: 'Branch C', timezone: 'America/Los_Angeles' }],
        services: [{ id: 1, name: 'Gel manicure', description: '', price: '25.00', duration_minutes: 30, currency: 'USD', category_name: null }],
      },
    });

    await act(async () => {
      result.current.refreshCatalog();
    });

    // Wait for async update
    await new Promise((resolve) => setTimeout(resolve, 10));

    // locationId should be cleared because B no longer exists
    expect(result.current.locationId).toBeNull();
  });

  it('refreshCatalog clears all location-dependent selections when selected location is removed', async () => {
    const locA: CatalogLocation = { id: 10, name: 'Branch A', timezone: 'America/New_York' };
    const locB: CatalogLocation = { id: 20, name: 'Branch B', timezone: 'America/Chicago' };

    // Initial catalog: [10, 20]
    mockFetchCatalog.mockResolvedValue({
      data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
        locations: [locA, locB],
        services: [{ id: 1, name: 'Gel manicure', description: '', price: '25.00', duration_minutes: 30, currency: 'USD', category_name: null }],
      },
    });

    const { result } = await renderHook(() => useBookingFlow());

    // Step 1: Select location 20
    await act(async () => {
      result.current.setLocationId(20);
    });
    expect(result.current.locationId).toBe(20);

    // Step 2: Select service, staff, date, slot
    setupStaffMock([TEST_STAFF_1]);
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
    });
    expect(result.current.selectedServiceId).toBe(TEST_SERVICE_1.id);
    await act(async () => {
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
    });
    expect(result.current.selectedStaffId).toBe(TEST_STAFF_1.id);

    setupAvailabilityMock([TEST_SLOT_1]);
    await act(async () => {
      result.current.setSelectedDate('2026-09-20');
    });
    expect(result.current.selectedDate).toBe('2026-09-20');

    await act(async () => {
      result.current.setSelectedSlotStart(TEST_SLOT_1.start_at, TEST_SLOT_1.end_at);
    });
    expect(result.current.selectedSlotStart).toBe(TEST_SLOT_1.start_at);
    expect(result.current.selectedSlotEnd).toBe(TEST_SLOT_1.end_at);

    // Step 3: Refresh catalog with locations [10, 30] — location 20 no longer exists
    mockFetchCatalog.mockResolvedValue({
      data: {
        tenant: { slug: 'iris-beauty-studio', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
        locations: [locA, { id: 30, name: 'Branch C', timezone: 'America/Los_Angeles' }],
        services: [{ id: 1, name: 'Gel manicure', description: '', price: '25.00', duration_minutes: 30, currency: 'USD', category_name: null }],
      },
    });

    await act(async () => {
      result.current.refreshCatalog();
    });

    // Wait for async update to settle
    await new Promise((resolve) => setTimeout(resolve, 10));

    // All location-dependent selections cleared
    expect(result.current.locationId).toBeNull();
    expect(result.current.selectedStaffId).toBeNull();
    expect(result.current.selectedDate).toBeNull();
    expect(result.current.selectedSlotStart).toBeNull();
    expect(result.current.selectedSlotEnd).toBeNull();

    // Service preserved
    expect(result.current.selectedServiceId).toBe(TEST_SERVICE_1.id);
  });

  it('sends only one hold request when Book Now is invoked twice while pending', async () => {
    setupCatalogMock([TEST_SERVICE_1]);
    setupStaffMock([TEST_STAFF_1]);
    setupAvailabilityMock([TEST_SLOT_1]);
    mockCreateGuestBookingHold.mockResolvedValue({
      data: {
        hold_id: 501,
        status: 'ACTIVE',
        expires_at: '2026-09-20T10:10:00Z',
        guest_token: 'token',
        checkout_url: null,
        total_amount: '25.00',
        due_now_amount: '25.00',
        remaining_amount: '0.00',
        currency: 'USD',
      },
    });

    const { result } = await renderHook(() => useBookingFlow());
    await act(async () => {
      result.current.setSelectedServiceId(TEST_SERVICE_1.id);
      result.current.setSelectedStaffId(TEST_STAFF_1.id);
      result.current.setSelectedDate('2026-09-20');
      result.current.setSelectedSlotStart(TEST_SLOT_1.start_at, TEST_SLOT_1.end_at);
    });

    await act(async () => {
      await Promise.all([
        result.current.createGuestHold(),
        result.current.createGuestHold(),
      ]);
    });

    expect(mockCreateGuestBookingHold).toHaveBeenCalledTimes(1);
  });
});
