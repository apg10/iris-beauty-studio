import {
  createGuestBookingHold,
  createAuthenticatedBookingHold,
  createBookingCheckout,
  createAuthenticatedBookingCheckout,
  fetchBookingStatus,
  fetchAuthenticatedBookingStatus,
} from './customerBooking';

describe('customer booking transport boundaries', () => {
  const originalOrigin = process.env.EXPO_PUBLIC_API_ORIGIN;
  const originalSlug = process.env.EXPO_PUBLIC_TENANT_SLUG;

  beforeEach(() => {
    process.env.EXPO_PUBLIC_API_ORIGIN = 'https://api.example.test';
    process.env.EXPO_PUBLIC_TENANT_SLUG = 'demo-shop';
    globalThis.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ data: {} }),
    }) as unknown as typeof fetch;
  });

  afterAll(() => {
    process.env.EXPO_PUBLIC_API_ORIGIN = originalOrigin;
    process.env.EXPO_PUBLIC_TENANT_SLUG = originalSlug;
  });

  it('sends only selection fields for a hold and never trusts a client quote', async () => {
    await createGuestBookingHold({
      serviceId: 10,
      locationId: 1,
      staffMemberId: 7,
      startAt: '2026-10-06T10:30:00.000Z',
      customer: { first_name: 'Guest' },
    }, undefined, 'hold-key');

    const [url, init] = (globalThis.fetch as jest.Mock).mock.calls[0];
    const body = JSON.parse(init.body as string);
    expect(url).not.toContain('Guest');
    expect(body).toEqual({
      service_id: 10,
      location_id: 1,
      staff_member_id: 7,
      start_at: '2026-10-06T10:30:00.000Z',
      customer: { first_name: 'Guest' },
    });
    expect(body).not.toHaveProperty('amount');
    expect(body).not.toHaveProperty('currency');
    expect(body).not.toHaveProperty('status');
  });

  it('keeps capability tokens in headers and never puts them in URLs or quote bodies', async () => {
    await createBookingCheckout(501, 'capability-secret', undefined);

    const [url, init] = (globalThis.fetch as jest.Mock).mock.calls[0];
    expect(url).not.toContain('capability-secret');
    expect(init.headers['X-Booking-Capability']).toBe('capability-secret');
    expect(JSON.parse(init.body as string)).toEqual({});
  });

  it('keeps capability tokens out of status URLs and uses an abortable request', async () => {
    const controller = new AbortController();
    await fetchBookingStatus(501, 'capability-secret', controller.signal);

    const [url, init] = (globalThis.fetch as jest.Mock).mock.calls[0];
    expect(url).not.toContain('capability-secret');
    expect(init.headers['X-Booking-Capability']).toBe('capability-secret');
    expect(init.signal).toBe(controller.signal);
  });

  it('uses the authenticated hold route and Bearer header without guest fields', async () => {
    await createAuthenticatedBookingHold({
      serviceId: 10,
      locationId: 1,
      staffMemberId: 7,
      startAt: '2026-10-06T10:30:00.000Z',
    }, 'session-secret');

    const [url, init] = (globalThis.fetch as jest.Mock).mock.calls[0];
    expect(url).toBe('https://api.example.test/api/customer/shops/demo-shop/booking-holds/');
    expect(init.headers.Authorization).toBe('Bearer session-secret');
    expect(init.headers['X-Booking-Capability']).toBeUndefined();
    expect(init.headers['Idempotency-Key']).toBeUndefined();
    expect(JSON.parse(init.body as string)).toEqual({
      service_id: 10,
      location_id: 1,
      staff_member_id: 7,
      start_at: '2026-10-06T10:30:00.000Z',
    });
  });

  it('uses Bearer auth for authenticated checkout and status', async () => {
    await createAuthenticatedBookingCheckout(501, 'session-secret');
    await fetchAuthenticatedBookingStatus(501, 'session-secret');

    const [, checkoutInit] = (globalThis.fetch as jest.Mock).mock.calls[0];
    const [, statusInit] = (globalThis.fetch as jest.Mock).mock.calls[1];
    expect(checkoutInit.headers.Authorization).toBe('Bearer session-secret');
    expect(checkoutInit.headers['X-Booking-Capability']).toBeUndefined();
    expect(statusInit.headers.Authorization).toBe('Bearer session-secret');
    expect(statusInit.headers['X-Booking-Capability']).toBeUndefined();
  });
});
