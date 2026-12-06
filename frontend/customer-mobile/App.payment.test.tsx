import React from 'react';
import { fireEvent, render, waitFor } from '@testing-library/react-native';
import App from './App';

const mockCreateBookingCheckout = jest.fn();
const mockFetchBookingStatus = jest.fn();

jest.mock('./src/api/customerBooking', () => ({
  createBookingCheckout: (...args: any[]) => mockCreateBookingCheckout(...args),
  fetchBookingStatus: (...args: any[]) => mockFetchBookingStatus(...args),
}));

jest.mock('./src/hooks/useBookingFlow', () => ({
  useBookingFlow: jest.fn(),
}));

const { useBookingFlow } = require('./src/hooks/useBookingFlow');

const HOLD = {
  hold_id: 501,
  status: 'ACTIVE',
  expires_at: '2026-10-06T11:00:00.000Z',
  service_id: 10,
  location_id: 1,
  staff_member_id: 7,
  currency: 'USD',
  subtotal_amount: '25.00',
  due_now_amount: '25.00',
  remaining_amount: '0.00',
  booking_policy_snapshot: {},
};

function buildMock(overrides: Record<string, unknown> = {}) {
  return {
    catalogState: {
      status: 'loaded',
      data: {
        tenant: { slug: 'demo', name: 'Iris Beauty Studio', timezone: 'America/New_York', currency: 'USD' },
        locations: [{ id: 1, name: 'Main Branch', timezone: 'America/New_York' }],
        services: [{ id: 10, name: 'Gel manicure', description: '', price: '25.00', duration_minutes: 30, currency: 'USD' }],
      },
    },
    locations: [{ id: 1, name: 'Main Branch', timezone: 'America/New_York' }],
    selectedLocation: { id: 1, name: 'Main Branch', timezone: 'America/New_York' },
    services: [{ id: 10, name: 'Gel manicure', durationMinutes: 30, price: 25, currency: 'USD' }],
    selectedServiceId: 10,
    setSelectedServiceId: jest.fn(),
    staffState: { status: 'loaded' },
    eligibleStaff: [{ id: 7, display_name: 'Alex' }],
    selectedStaffId: 7,
    selectedStaffName: 'Alex',
    setSelectedStaffId: jest.fn(),
    locationId: 1,
    setLocationId: jest.fn(),
    selectedDate: '2026-10-06',
    setSelectedDate: jest.fn(),
    availabilityState: { status: 'idle' },
    availableSlots: [],
    selectedSlotStart: null,
    selectedSlotEnd: null,
    setSelectedSlotStart: jest.fn(),
    bookingContext: {
      serviceId: 10,
      serviceName: 'Gel manicure',
      staffId: 7,
      staffName: 'Alex',
      date: '2026-10-06',
      slotStart: '2026-10-06T10:30:00.000Z',
      slotEnd: '2026-10-06T11:00:00.000Z',
      locationId: 1,
    },
    refreshCatalog: jest.fn(),
    isStaffLoading: false,
    isAvailabilityLoading: false,
    holdState: { status: 'created', data: { ...HOLD, guest_token: 'capability-secret' } },
    createGuestHold: jest.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

function successfulCheckout() {
  return {
    data: {
      hold_id: 501,
      payment_id: 900,
      checkout_session_id: 'cs_test_1',
      checkout_url: 'https://checkout.stripe.test/session',
      amount: '25.00',
      currency: 'USD',
      status: 'PENDING',
    },
  };
}

function statusWithReconciliation(status: string) {
  return {
    data: {
      hold_id: 501,
      status: 'EXPIRED',
      expires_at: '2026-10-06T11:00:00.000Z',
      payment_status: 'SUCCEEDED',
      booking_id: null,
      currency: 'USD',
      subtotal_amount: '25.00',
      due_now_amount: '25.00',
      remaining_amount: '0.00',
      reconciliation: { case_id: 1, status, decision: 'REFUND' },
    },
  };
}

describe('guest checkout and reconciliation states', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCreateBookingCheckout.mockResolvedValue(successfulCheckout());
    mockFetchBookingStatus.mockResolvedValue(statusWithReconciliation('PENDING'));
  });

  it('fails closed when a created hold has no capability token', async () => {
    (useBookingFlow as jest.Mock).mockReturnValue(buildMock({
      holdState: { status: 'created', data: { ...HOLD } },
    }));

    const result = await render(<App />);
    expect(await result.findByText('Reserva no disponible')).toBeTruthy();
    expect(result.getByText('Guest capability token missing. Please try booking again.')).toBeTruthy();
    expect(mockCreateBookingCheckout).not.toHaveBeenCalled();
  });

  it.each(['PENDING', 'UNKNOWN'])('does not finalize an expired hold while reconciliation is %s', async (status) => {
    mockFetchBookingStatus.mockResolvedValue(statusWithReconciliation(status));
    (useBookingFlow as jest.Mock).mockReturnValue(buildMock());

    const result = await render(<App />);
    await waitFor(() => expect(mockFetchBookingStatus).toHaveBeenCalled());
    expect(result.getByText('Procesando el pago')).toBeTruthy();
    expect(result.queryByText('La reserva temporal expiró')).toBeNull();
  });

  it.each([
    ['REFUND_INITIATED', 'Reembolso iniciado'],
    ['REFUND_FAILED', 'El reembolso requiere atención'],
    ['MANUAL_REVIEW', 'Pago en revisión'],
  ])('renders the server-owned %s reconciliation state', async (status, title) => {
    mockFetchBookingStatus.mockResolvedValue(statusWithReconciliation(status));
    (useBookingFlow as jest.Mock).mockReturnValue(buildMock());

    const result = await render(<App />);
    expect(await result.findByText(title)).toBeTruthy();
    expect(result.queryByText('La reserva temporal expiró')).toBeNull();
  });

  it('allows checkout retry after a provider error', async () => {
    mockCreateBookingCheckout
      .mockResolvedValueOnce({ error: { kind: 'NETWORK', message: 'Checkout unavailable.' } })
      .mockResolvedValueOnce(successfulCheckout());
    (useBookingFlow as jest.Mock).mockReturnValue(buildMock());

    const result = await render(<App />);
    expect(await result.findByText('Reserva no disponible')).toBeTruthy();
    fireEvent.press(result.getByLabelText('Intentar de nuevo'));
    await waitFor(() => expect(mockCreateBookingCheckout).toHaveBeenCalledTimes(2));
  });

  it('aborts checkout/status work when the payment screen unmounts', async () => {
    (useBookingFlow as jest.Mock).mockReturnValue(buildMock());

    const result = await render(<App />);
    await waitFor(() => expect(mockFetchBookingStatus).toHaveBeenCalled());
    const checkoutSignal = mockCreateBookingCheckout.mock.calls[0][2] as AbortSignal;
    await result.unmount();
    expect(checkoutSignal.aborted).toBe(true);
  });
});
