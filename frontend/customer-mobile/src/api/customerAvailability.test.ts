import {
  matchesCurrentAvailabilitySelection,
  AvailabilityResponse,
} from './customerAvailability';

const AVAILABILITY: AvailabilityResponse = {
  tenant: { slug: 'demo', name: 'Iris Beauty Studio' },
  location: { id: 1, name: 'Downtown Branch', timezone: 'America/New_York' },
  service: {
    id: 10,
    name: 'Gel manicure',
    duration_minutes: 30,
    price: '25.00',
    currency: 'USD',
  },
  date: '2026-10-06',
  slots: [{
    start_at: '2026-10-06T10:30:00.000Z',
    end_at: '2026-10-06T11:00:00.000Z',
    staff_member_id: 1,
  }],
};

const SELECTION = {
  serviceId: 10,
  locationId: 1,
  locationTimezone: 'America/New_York',
  date: '2026-10-06',
  staffId: 1,
  slotStart: '2026-10-06T10:30:00.000Z',
  slotEnd: '2026-10-06T11:00:00.000Z',
};

describe('matchesCurrentAvailabilitySelection', () => {
  it('accepts the exact current service/location/date/timezone/staff slot', () => {
    expect(matchesCurrentAvailabilitySelection(AVAILABILITY, SELECTION)).toBe(true);
  });

  it.each([
    ['service', { serviceId: 11 }],
    ['location', { locationId: 2 }],
    ['timezone', { locationTimezone: 'America/Chicago' }],
    ['date', { date: '2026-10-07' }],
    ['staff', { staffId: 2 }],
    ['slot start', { slotStart: '2026-10-06T11:30:00.000Z' }],
    ['slot end', { slotEnd: '2026-10-06T12:00:00.000Z' }],
  ])('rejects a stale %s selection', (_field, override) => {
    expect(matchesCurrentAvailabilitySelection(AVAILABILITY, { ...SELECTION, ...override })).toBe(false);
  });

  it('rejects a missing availability response', () => {
    expect(matchesCurrentAvailabilitySelection(null, SELECTION)).toBe(false);
  });

  it('rejects an invalid timezone even when catalog and availability values match', () => {
    const invalidTimezone = 'Not/A_Timezone';
    expect(matchesCurrentAvailabilitySelection(
      {
        ...AVAILABILITY,
        location: { ...AVAILABILITY.location, timezone: invalidTimezone },
      },
      { ...SELECTION, locationTimezone: invalidTimezone },
    )).toBe(false);
  });
});
