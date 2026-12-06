/// <reference types="jest" />

/**
 * End-to-end App-level regression test for the single-location review flow.
 *
 * Proves the complete booking journey reaches the real BookingStepReview screen
 * by mocking intermediate step components with accessible controls that call
 * their existing callbacks, then asserting footer text and progress indicator state.
 */

import React from 'react';
import { render, fireEvent } from '@testing-library/react-native';
import App from './App';
import { Text, TouchableOpacity } from 'react-native';

// ─── Minimal accessible mocks for intermediate step components ──────

function MockServiceComponent(props: { services: any[]; selectedId: number | null; onSelect: (id: number) => void }) {
  return (
    <TouchableOpacity accessibilityRole="button" accessibilityLabel={props.services[0]?.name ?? ''} onPress={() => props.onSelect(props.services[0].id)}>
      <Text>{props.services[0]?.name}</Text>
    </TouchableOpacity>
  );
}

function MockBarberComponent(props: { staff: any[]; selectedId: number | null; onSelect: (id: number) => void }) {
  return (
    <TouchableOpacity accessibilityRole="button" accessibilityLabel={props.staff[0]?.display_name ?? ''} onPress={() => props.onSelect(props.staff[0].id)}>
      <Text>{props.staff[0]?.display_name}</Text>
    </TouchableOpacity>
  );
}

function MockDateComponent(props: { selectedDate: string | null; onSelect: (date: string) => void }) {
  return (
    <TouchableOpacity accessibilityRole="button" accessibilityLabel={props.selectedDate ?? ''} onPress={() => props.onSelect(props.selectedDate ?? '2026-10-06')}>
      <Text>{props.selectedDate}</Text>
    </TouchableOpacity>
  );
}

function MockSlotComponent(props: { slots: any[]; selectedStart: string | null; onSelect: (start: string, end: string) => void }) {
  return (
    <TouchableOpacity accessibilityRole="button" accessibilityLabel={props.slots[0]?.start_at ?? ''} onPress={() => props.onSelect(props.slots[0].start_at, props.slots[0].end_at)}>
      <Text>{props.slots[0]?.start_at}</Text>
    </TouchableOpacity>
  );
}

// ─── Mock useBookingFlow with a complete valid one-location booking ──

jest.mock('./src/hooks/useBookingFlow', () => ({
  useBookingFlow: jest.fn(),
}));

const { useBookingFlow } = require('./src/hooks/useBookingFlow');

type UseBookingFlowReturn = ReturnType<typeof useBookingFlow>;

function buildMock(overrides: Partial<UseBookingFlowReturn>): UseBookingFlowReturn {
  return {
    catalogState: { status: 'loaded', data: { tenant: { slug: 'demo', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' }, locations: [], services: [] } },
    locations: [{ id: 1, name: 'Downtown Branch', timezone: 'America/New_York' }],
    selectedLocation: { id: 1, name: 'Downtown Branch', timezone: 'America/New_York' },
    services: [{ id: 10, name: 'Gel manicure', durationMinutes: 30, price: 25.0, currency: 'USD' }],
    selectedServiceId: 10,
    setSelectedServiceId: jest.fn(),
    staffState: { status: 'loaded' },
    eligibleStaff: [{ id: 1, display_name: 'Alex' }],
    selectedStaffId: 1,
    selectedStaffName: 'Alex',
    setSelectedStaffId: jest.fn(),
    locationId: 1,
    setLocationId: jest.fn(),
    selectedDate: '2026-10-06',
    setSelectedDate: jest.fn(),
     availabilityState: {
       status: 'loaded',
       data: {
         tenant: { slug: 'demo', name: 'Iris Beauty Studio' },
         location: { id: 1, name: 'Downtown Branch', timezone: 'America/New_York' },
         service: { id: 10, name: 'Gel manicure', duration_minutes: 30, price: '25.00', currency: 'USD' },
         date: '2026-10-06',
         slots: [{ start_at: '2026-10-06T10:30:00.000Z', end_at: '2026-10-06T11:00:00.000Z', staff_member_id: 1 }],
       },
     },
     availableSlots: [{ start_at: '2026-10-06T10:30:00.000Z', end_at: '2026-10-06T11:00:00.000Z', staff_member_id: 1 }],
    selectedSlotStart: '2026-10-06T10:30:00.000Z',
    selectedSlotEnd: '2026-10-06T11:00:00.000Z',
    setSelectedSlotStart: jest.fn(),
    bookingContext: { serviceId: 10, serviceName: 'Gel manicure', staffId: 1, staffName: 'Alex', date: '2026-10-06', slotStart: '2026-10-06T10:30:00.000Z', slotEnd: '2026-10-06T11:00:00.000Z', locationId: 1 },
    refreshCatalog: jest.fn(),
     isStaffLoading: false,
     isAvailabilityLoading: false,
     holdState: { status: 'idle' },
     createGuestHold: jest.fn().mockResolvedValue(undefined),
     ...overrides,
  };
}

// ─── Mock intermediate step components (not Review — render real) ──

jest.mock('./src/components/booking/BookingStepService', () => ({ __esModule: true, BookingStepService: MockServiceComponent }));
jest.mock('./src/components/booking/BookingStepBarber', () => ({ __esModule: true, BookingStepBarber: MockBarberComponent }));
jest.mock('./src/components/booking/BookingStepDate', () => ({ __esModule: true, BookingStepDate: MockDateComponent }));
jest.mock('./src/components/booking/BookingStepSlot', () => ({ __esModule: true, BookingStepSlot: MockSlotComponent }));

// ─── Helper to find progressbar via JSON tree traversal (RTL v14) ──

function getProgressValue(renderResult: Awaited<ReturnType<typeof render>>): { now: number; min: number; max: number } | null {
  const json = renderResult.toJSON();
  function findProgressbar(node: any): any {
    if (!node) return null;
    if (node.type === 'View' && node.props?.accessibilityRole === 'progressbar') {
      return node;
    }
    if (Array.isArray(node.children)) {
      for (const child of node.children) {
        const found = findProgressbar(child);
        if (found) return found;
      }
    }
    return null;
  }
  const progressbar = findProgressbar(json);
  if (!progressbar) return null;
  return progressbar.props.accessibilityValue as { now: number; min: number; max: number };
}

// ─── Single test ──────────────────────────────────────────────────────

describe('review flow transition', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('single-location booking reaches the real review screen', async () => {
    // Mock useBookingFlow with complete valid one-location booking
     let releaseHold: (() => void) | undefined;
     const createGuestHold = jest.fn(
       () => new Promise<void>((resolve) => {
         releaseHold = resolve;
       }),
     );
     (useBookingFlow as jest.Mock).mockReturnValue(buildMock({ createGuestHold }));

    const renderResult = await render(<App />);
     const { getByLabelText, queryByLabelText, findAllByText, findByText } = renderResult;

    // 1. Press mocked service control -> advances to nail technician
    fireEvent.press(await renderResult.findByLabelText(/Gel manicure/));
    expect(await findByText('Alex')).toBeTruthy();

    // 2. Press mocked nail technician control -> advances to date
    fireEvent.press(getByLabelText('Alex'));
    expect(await findByText('2026-10-06')).toBeTruthy();

    // 3. Press mocked date control -> advances to slot
    fireEvent.press(getByLabelText('2026-10-06'));
    expect(await findByText('2026-10-06T10:30:00.000Z')).toBeTruthy();

    // 4. Press mocked slot control -> advances to review (footer changes to "Review appointment")
    fireEvent.press(getByLabelText('2026-10-06T10:30:00.000Z'));
     expect(await findByText('Revisar reserva')).toBeTruthy();

    // 5. Press "Review appointment" -> advances to review screen
    fireEvent.press(getByLabelText('Revisar reserva'));
    expect(await findByText('Revisa tu reserva')).toBeTruthy();

    // 6. Assert timezone-authoritative slot time "6:30 AM" appears in Review row and footer
    const reviewTime = await findByText('6:30 AM');
    expect(reviewTime).toBeTruthy();

    // Verify "6:30 AM" appears at least twice (Review row + footer).
    const allTimes = await findAllByText(/6:30 AM/);
    expect(allTimes.length).toBeGreaterThanOrEqual(2);

    // 7. Assert real review screen renders all expected values
    expect(await findByText('Gel manicure — 30 min')).toBeTruthy();
    expect((await findAllByText('Downtown Branch')).length).toBeGreaterThanOrEqual(2);
    expect(await findByText('Alex')).toBeTruthy();
    expect(await findByText('Tuesday, October 6')).toBeTruthy();
    expect(await findByText('USD 25.00')).toBeTruthy();

    // 7b. Assert human-readable date appears in Review row and footer (at least twice)
    const allHumanDates = await findAllByText(/Tuesday, October 6/);
    expect(allHumanDates.length).toBeGreaterThanOrEqual(2);

     // 8. Assert CTA shows "Book Now" (guest checkout approved per ADR-012)
     expect(await findByText('Reservar ahora')).toBeTruthy();

      fireEvent.press(getByLabelText('Reservar ahora'));
      await Promise.resolve();
      fireEvent.press(getByLabelText('Reservar ahora'));
      expect(createGuestHold).toHaveBeenCalledTimes(1);
      releaseHold?.();
      await Promise.resolve();

    // No auth-gate text should appear
    const signInText = queryByLabelText(/Sign in to continue/i);
    expect(signInText).toBeNull();

    // Old checkout text must no longer appear
    const oldCta = queryByLabelText(/Continue to checkout/i);
    expect(oldCta).toBeNull();

    // 9. Assert review progressbar accessibility value is exactly { now: 5, min: 1, max: 5 }
    const progressValue = getProgressValue(renderResult);
    expect(progressValue).toEqual({ now: 5, min: 1, max: 5 });
    renderResult.unmount();
  });

  it('closes the review state when the selected service is missing', async () => {
    (useBookingFlow as jest.Mock).mockReturnValue(
      buildMock({ selectedServiceId: 999 }),
    );

    const renderResult = await render(<App />);
    const { findByText } = renderResult;

    fireEvent.press(await renderResult.findByLabelText('Servicios'));
    fireEvent.press(await renderResult.findByLabelText('Ver detalles de Gel manicure'));
    fireEvent.press(await renderResult.findByLabelText('Reservar Gel manicure'));
    fireEvent.press(await renderResult.findByLabelText('Alex'));
    fireEvent.press(await renderResult.findByLabelText('2026-10-06'));
    fireEvent.press(await renderResult.findByLabelText('2026-10-06T10:30:00.000Z'));
    fireEvent.press(await renderResult.findByLabelText('Revisar reserva'));

    expect(await findByText('No se encontró el servicio')).toBeTruthy();
    expect(renderResult.queryByText('USD 0.00')).toBeNull();
  });
});
