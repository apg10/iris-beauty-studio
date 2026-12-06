/**
 * Focused tests for public customer API helpers.
 *
 * Tests contract validation and URL-building behaviour.
 * Does NOT test useBookingFlow or any hook.
 */

import { fetchCatalog } from './customerCatalog';
import { CatalogResponse } from './customerCatalog';
import { fetchStaff, StaffResponse } from './customerStaff';
import { fetchAvailability, AvailabilityResponse } from './customerAvailability';

// ─── Test helpers ──────────────────────────────────────────────

const mockApiOrigin = 'https://api.example.com';
const mockTenantSlug = 'test-salon';

let fetchSpy: jest.SpyInstance;

function setEnv(origin: string, slug: string) {
  (process.env as Record<string, string>).EXPO_PUBLIC_API_ORIGIN = origin;
  (process.env as Record<string, string>).EXPO_PUBLIC_TENANT_SLUG = slug;
}

function clearEnv() {
  delete (process.env as Record<string, string | undefined>).EXPO_PUBLIC_API_ORIGIN;
  delete (process.env as Record<string, string | undefined>).EXPO_PUBLIC_TENANT_SLUG;
}

function makeValidCatalogResponse(overrides?: Partial<CatalogResponse>): CatalogResponse {
  return {
    tenant: {
      slug: 'test-salon',
      name: 'Test Salon',
      timezone: 'America/New_York',
      currency: 'USD',
    },
    locations: [
      { id: 1, name: 'Downtown', timezone: 'America/New_York' },
    ],
    services: [
      {
        id: 10,
        name: 'Gel manicure',
        description: 'Classic manicure',
        price: '25.00',
        duration_minutes: 30,
        currency: 'USD',
        category_name: 'Nail care',
      },
    ],
    ...overrides,
  };
}

function makeValidStaffResponse(): Record<string, unknown> {
  return {
    service: { id: 10, name: 'Gel manicure' },
    location: { id: 1, name: 'Downtown' },
    staff: [
      { id: 5, display_name: 'John', bio: 'Stylist', avatar_url: 'https://example.com/avatar.png' },
    ],
  };
}

function makeValidAvailabilityResponse(): Record<string, unknown> {
  return {
    tenant: { slug: 'test-salon', name: 'Test Salon' },
    location: { id: 1, name: 'Downtown', timezone: 'America/New_York' },
    service: { id: 10, name: 'Gel manicure', duration_minutes: 30, price: '25.00', currency: 'USD' },
    date: '2026-01-15',
    slots: [
      { start_at: '2026-01-15T10:00:00Z', end_at: '2026-01-15T10:30:00Z', staff_member_id: 5 },
    ],
  };
}

function mockFetchResponse(status: number, body: unknown) {
  fetchSpy.mockResolvedValueOnce({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response);
}

function expectError<T>(result: Promise<{ data: T } | { error: unknown }>): Promise<{ error: unknown }> {
  return result.then(r => {
    if ('data' in r) {
      throw new Error(`Expected error but got data`);
    }
    return r;
  });
}

// ─── Catalog tests ─────────────────────────────────────────────

describe('Catalog API', () => {
  beforeEach(() => {
    clearEnv();
    setEnv(mockApiOrigin, mockTenantSlug);
    fetchSpy = jest.spyOn(globalThis, 'fetch',);
  });

  afterEach(() => {
    fetchSpy.mockRestore();
  });

  test('1. valid locations array accepted', async () => {
    const resp = makeValidCatalogResponse();
    mockFetchResponse(200, resp);
    const result = await fetchCatalog(new AbortController().signal);
    expect('data' in result).toBe(true);
    if ('data' in result) {
      expect(result.data.locations.length).toBe(1);
      expect(result.data.locations[0].id).toBe(1);
      expect(result.data.locations[0].name).toBe('Downtown');
      expect(result.data.locations[0].timezone).toBe('America/New_York');
    }
  });

  test('2. locations: [] accepted', async () => {
    const resp = makeValidCatalogResponse({ locations: [] });
    mockFetchResponse(200, resp);
    const result = await fetchCatalog(new AbortController().signal);
    expect('data' in result).toBe(true);
  });

  test('3. missing locations rejected as INVALID_RESPONSE', async () => {
    const resp = makeValidCatalogResponse();
    // Remove locations key entirely
    const { locations, ...rest } = resp as any;
    mockFetchResponse(200, rest as unknown as CatalogResponse);
    const result = await expectError<CatalogResponse>(fetchCatalog(new AbortController().signal));
    if ('error' in result) {
      expect((result.error as { kind: string }).kind).toBe('INVALID_RESPONSE');
    }
  });

  test('4. malformed location rejected', async () => {
    const resp = makeValidCatalogResponse({
      locations: [{ id: 'not-a-number' as unknown as number, name: 'X', timezone: 'Z' }],
    });
    mockFetchResponse(200, resp);
    const result = await expectError<CatalogResponse>(fetchCatalog(new AbortController().signal));
    if ('error' in result) {
      expect((result.error as { kind: string }).kind).toBe('INVALID_RESPONSE');
    }
  });
});

// ─── Staff tests ───────────────────────────────────────────────

describe('Staff API', () => {
  beforeEach(() => {
    clearEnv();
    setEnv(mockApiOrigin, mockTenantSlug);
    fetchSpy = jest.spyOn(globalThis, 'fetch');
  });

  afterEach(() => {
    fetchSpy.mockRestore();
  });

  test('5. accepted real response shape', async () => {
    const resp = makeValidStaffResponse();
    mockFetchResponse(200, resp);
    const result = await fetchStaff(new AbortController().signal, 10, 1);
    expect('data' in result).toBe(true);
    if ('data' in result) {
      expect(result.data.service.id).toBe(10);
      expect(result.data.service.name).toBe('Gel manicure');
      expect(result.data.location.id).toBe(1);
      expect(result.data.staff.length).toBe(1);
      expect(result.data.staff[0].display_name).toBe('John');
    }
  });

  test('6. malformed service/location rejected', async () => {
    const resp = makeValidStaffResponse();
    // Break service.id
    (resp as any).service.id = 'not-a-number';
    mockFetchResponse(200, resp);
    const result = await expectError<StaffResponse>(fetchStaff(new AbortController().signal, 10, 1));
    if ('error' in result) {
      expect((result.error as { kind: string }).kind).toBe('INVALID_RESPONSE');
    }
  });

  test('7. malformed staff entry rejected', async () => {
    const resp = makeValidStaffResponse();
    // Break first staff entry - remove display_name
    (resp as any).staff[0].display_name = null;
    mockFetchResponse(200, resp);
    const result = await expectError<StaffResponse>(fetchStaff(new AbortController().signal, 10, 1));
    if ('error' in result) {
      expect((result.error as { kind: string }).kind).toBe('INVALID_RESPONSE');
    }
  });
});

// ─── Availability tests ────────────────────────────────────────

describe('Availability API', () => {
  beforeEach(() => {
    clearEnv();
    setEnv(mockApiOrigin, mockTenantSlug);
    fetchSpy = jest.spyOn(globalThis, 'fetch');
  });

  afterEach(() => {
    fetchSpy.mockRestore();
  });

  test('8. accepted real backend response WITHOUT top-level staff', async () => {
    const resp = makeValidAvailabilityResponse();
    // Ensure no top-level staff field
    delete (resp as any).staff;
    mockFetchResponse(200, resp);
    const result = await fetchAvailability(new AbortController().signal, 10, 1, '2026-01-15');
    expect('data' in result).toBe(true);
  });

  test('9. accepted slots WITHOUT staff_display_name', async () => {
    const resp = makeValidAvailabilityResponse();
    // Ensure no staff_display_name on slot
    (resp as any).slots[0].staff_display_name = undefined;
    mockFetchResponse(200, resp);
    const result = await fetchAvailability(new AbortController().signal, 10, 1, '2026-01-15');
    expect('data' in result).toBe(true);
    if ('data' in result) {
      expect(result.data.slots[0].start_at).toBe('2026-01-15T10:00:00Z');
      expect(result.data.slots[0].staff_member_id).toBe(5);
    }
  });

  test('10. malformed slot rejected', async () => {
    const resp = makeValidAvailabilityResponse();
    // Break staff_member_id - make it non-finite
    (resp as any).slots[0].staff_member_id = NaN;
    mockFetchResponse(200, resp);
    const result = await expectError<AvailabilityResponse>(fetchAvailability(new AbortController().signal, 10, 1, '2026-01-15'));
    if ('error' in result) {
      expect((result.error as { kind: string }).kind).toBe('INVALID_RESPONSE');
    }
  });

  test('11. staffId supplied produces staff_id query parameter', async () => {
    const resp = makeValidAvailabilityResponse();
    mockFetchResponse(200, resp);
    const ac = new AbortController();
    await fetchAvailability(ac.signal, 10, 1, '2026-01-15', 42);
    const callArgs = (fetchSpy.mock.calls[0] as [string, unknown]);
    const urlStr = callArgs[0];
    expect(urlStr).toContain('staff_id=42');
  });

  test('12. staffId omitted does NOT produce staff_id query parameter', async () => {
    const resp = makeValidAvailabilityResponse();
    mockFetchResponse(200, resp);
    const ac = new AbortController();
    await fetchAvailability(ac.signal, 10, 1, '2026-01-15');
    const callArgs = (fetchSpy.mock.calls[0] as [string, unknown]);
    const urlStr = callArgs[0];
    expect(urlStr).not.toContain('staff_id');
  });

  test('13. date remains encoded correctly', async () => {
    const resp = makeValidAvailabilityResponse();
    mockFetchResponse(200, resp);
    const ac = new AbortController();
    await fetchAvailability(ac.signal, 10, 1, '2026-01-15');
    const callArgs = (fetchSpy.mock.calls[0] as [string, unknown]);
    const urlStr = callArgs[0];
    expect(urlStr).toContain('date=2026-01-15');
  });

  test('14. existing timeout/network/error behavior remains intact where practical', async () => {
    // Test that a non-ok status returns HTTP_ERROR
    mockFetchResponse(500, {});
    const result = await expectError<AvailabilityResponse>(fetchAvailability(new AbortController().signal, 10, 1, '2026-01-15'));
    if ('error' in result) {
      expect((result.error as { kind: string }).kind).toBe('HTTP_ERROR');
    }

    // Test that a parse error returns PARSE_ERROR
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => { throw new Error('not json'); },
    } as unknown as Response);
    const result2 = await expectError<AvailabilityResponse>(fetchAvailability(new AbortController().signal, 10, 1, '2026-01-15'));
    if ('error' in result2) {
      expect((result2.error as { kind: string }).kind).toBe('PARSE_ERROR');
    }
  });
});
