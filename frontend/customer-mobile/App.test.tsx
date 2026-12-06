/// <reference types="jest" />

/**
 * App-level regression tests for location booking states.
 *
 * Covers:
 * 1. Zero locations -> booking-unavailable state
 * 2. One location -> auto-selected location chip visible
 * 3. Two locations -> service selection triggers location step,
 *    location selection advances to nail technician step
 */

import React from 'react';
import { render, fireEvent } from '@testing-library/react-native';
import App from './App';

// ─── Fixtures ────────────────────────────────────────────────────────

const TEST_TENANT = { slug: 'demo', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' };
const TEST_LOC_A = { id: 1, name: 'Downtown Branch', timezone: 'America/New_York' };
const TEST_LOC_B = { id: 2, name: 'Uptown Branch', timezone: 'America/Chicago' };
const TEST_SERVICE = { id: 10, name: 'Gel manicure', durationMinutes: 30, price: 25.0, currency: 'USD' };

// ─── Mock useBookingFlow ─────────────────────────────────────────────

jest.mock('./src/hooks/useBookingFlow', () => ({
  useBookingFlow: jest.fn(),
}));

const { useBookingFlow } = require('./src/hooks/useBookingFlow');

type UseBookingFlowReturn = ReturnType<typeof useBookingFlow>;

function buildMock(overrides: Partial<UseBookingFlowReturn>): UseBookingFlowReturn {
  return {
    catalogState: { status: 'loaded', data: { tenant: TEST_TENANT, locations: [], services: [] } },
    locations: [],
    selectedLocation: null,
    services: [],
    selectedServiceId: null,
    setSelectedServiceId: jest.fn(),
    staffState: { status: 'idle' },
    eligibleStaff: [],
    selectedStaffId: null,
    selectedStaffName: null,
    setSelectedStaffId: jest.fn(),
    locationId: null,
    setLocationId: jest.fn(),
    selectedDate: null,
    setSelectedDate: jest.fn(),
    availabilityState: { status: 'idle' },
    availableSlots: [],
    selectedSlotStart: null,
    selectedSlotEnd: null,
    setSelectedSlotStart: jest.fn(),
    bookingContext: { serviceId: null, serviceName: null, staffId: null, staffName: null, date: null, slotStart: null, slotEnd: null, locationId: null },
    refreshCatalog: jest.fn(),
    isStaffLoading: false,
    isAvailabilityLoading: false,
    ...overrides,
  };
}

// ─── Location Flow Regressions ───────────────────────────────────────

describe('location booking states', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('shows booking unavailable and retries when no locations exist', async () => {
    const refreshCatalog = jest.fn();
    (useBookingFlow as jest.Mock).mockReturnValue(
      buildMock({ refreshCatalog }),
    );

    const { getByRole, getByText, queryByText } = await render(<App />);

    expect(getByText('Reservas no disponibles')).toBeTruthy();
    expect(getByText('Este salón aún no tiene sedes configuradas para reservar.')).toBeTruthy();
    expect(queryByText('¿Qué servicio deseas reservar?')).toBeNull();

    fireEvent.press(getByRole('button', { name: 'Reintentar' }));
    expect(refreshCatalog).toHaveBeenCalledTimes(1);
  });

  it('shows the auto-selected location without a location-selection step', async () => {
    (useBookingFlow as jest.Mock).mockReturnValue(
      buildMock({
        catalogState: {
          status: 'loaded',
          data: { tenant: TEST_TENANT, locations: [TEST_LOC_A], services: [TEST_SERVICE] },
        },
        locations: [TEST_LOC_A],
        selectedLocation: TEST_LOC_A,
        services: [TEST_SERVICE],
        locationId: TEST_LOC_A.id,
      }),
    );

    const { getByText, queryByText } = await render(<App />);

    expect(getByText('📍 Sede ')).toBeTruthy();
    expect(getByText(TEST_LOC_A.name)).toBeTruthy();
    expect(queryByText('Elige una sede')).toBeNull();
  });

  it('requires a location selection before showing nail technicians for multi-location tenants', async () => {
    const setLocationId = jest.fn();
    (useBookingFlow as jest.Mock).mockReturnValue(
      buildMock({
        catalogState: {
          status: 'loaded',
          data: {
            tenant: TEST_TENANT,
            locations: [TEST_LOC_A, TEST_LOC_B],
            services: [TEST_SERVICE],
          },
        },
        locations: [TEST_LOC_A, TEST_LOC_B],
        services: [TEST_SERVICE],
        setLocationId,
      }),
    );

    const { findByText, getByLabelText } = await render(<App />);

    fireEvent.press(getByLabelText('Gel manicure — 30 min, USD 25.00'));
    expect(await findByText('Elige una sede')).toBeTruthy();

    fireEvent.press(getByLabelText('Seleccionar sede Downtown Branch — Hora local · New York'));
    expect(setLocationId).toHaveBeenCalledWith(TEST_LOC_A.id);
    expect(await findByText('Elige tu técnica')).toBeTruthy();
  });
});

// ─── Booking Progress States ──────────────────────────────────────────

describe('booking progress states', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  function expectProgressValue(
    renderResult: Awaited<ReturnType<typeof render>>,
    expected: { now: number; min: number; max: number },
  ) {
    const json = renderResult.toJSON();
    function findProgressbar(node: any): any {
      if (!node) return null;
      if (node.type === 'View' && node.props?.accessibilityRole === 'progressbar') {
        return node;
      }
      if (node.children && Array.isArray(node.children)) {
        for (const child of node.children) {
          const found = findProgressbar(child);
          if (found) return found;
        }
      }
      return null;
    }
    const progressbar = findProgressbar(json);
    expect(progressbar).toBeTruthy();
    expect(progressbar.props.accessibilityValue).toEqual(expected);
  }

  it('single-location: service -> nail technician progress indices', async () => {
    (useBookingFlow as jest.Mock).mockReturnValue(
      buildMock({
        catalogState: {
          status: 'loaded',
          data: { tenant: TEST_TENANT, locations: [TEST_LOC_A], services: [TEST_SERVICE] },
        },
        locations: [TEST_LOC_A],
        selectedLocation: TEST_LOC_A,
        services: [TEST_SERVICE],
        locationId: TEST_LOC_A.id,
      }),
    );

    const renderResult = await render(<App />);
    const { getByLabelText, findByText } = renderResult;

    // Initial service step: 1/5
    expectProgressValue(renderResult, { now: 1, min: 1, max: 5 });

    // Press service card -> advances to nail technician step
    fireEvent.press(getByLabelText('Gel manicure — 30 min, USD 25.00'));
    expect(await findByText('Elige tu técnica')).toBeTruthy();

    // Nail technician step: 2/5
    expectProgressValue(renderResult, { now: 2, min: 1, max: 5 });
  });

  it('multi-location: service -> location -> nail technician progress indices', async () => {
    (useBookingFlow as jest.Mock).mockReturnValue(
      buildMock({
        catalogState: {
          status: 'loaded',
          data: {
            tenant: TEST_TENANT,
            locations: [TEST_LOC_A, TEST_LOC_B],
            services: [TEST_SERVICE],
          },
        },
        locations: [TEST_LOC_A, TEST_LOC_B],
        services: [TEST_SERVICE],
      }),
    );

    const renderResult = await render(<App />);
    const { getByLabelText, findByText } = renderResult;

    // Service step: 1/6
    expectProgressValue(renderResult, { now: 1, min: 1, max: 6 });

    // Press service card -> advances to location step
    fireEvent.press(getByLabelText('Gel manicure — 30 min, USD 25.00'));
    expect(await findByText('Elige una sede')).toBeTruthy();

    // Location step: 2/6
    expectProgressValue(renderResult, { now: 2, min: 1, max: 6 });

    // Press location card -> advances to nail technician step
    fireEvent.press(getByLabelText('Seleccionar sede Downtown Branch — Hora local · New York'));
    expect(await findByText('Elige tu técnica')).toBeTruthy();

    // Nail technician step: 3/6
    expectProgressValue(renderResult, { now: 3, min: 1, max: 6 });
  });
});
