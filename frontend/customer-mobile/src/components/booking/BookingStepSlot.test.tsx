/**
 * BookingStepSlot — Timezone-aware rendering regression tests.
 *
 * Proves that:
 * 1. Slot times are displayed using the location timezone (not device-local).
 * 2. Accessibility labels include the formatted time and staff name.
 * 3. Raw ISO instants are never shown as customer-visible time.
 * 4. A null timeZone guard shows the "choose a location" message.
 */

import React from 'react';
import { render } from '@testing-library/react-native';
import { BookingStepSlot } from './BookingStepSlot';

// ─── Fixture data ──────────────────────────────────────────────────────

const timezone = 'America/New_York';

const slotFixture = {
  start_at: '2026-10-06T10:30:00.000Z',
  end_at: '2026-10-06T11:00:00.000Z',
  staff_member_id: 1,
  staff_display_name: 'Alex',
};

const slots = [slotFixture];

// ─── Test suite ────────────────────────────────────────────────────────

describe('BookingStepSlot timezone rendering', () => {
  it('displays slot time as "6:30 AM" when timeZone is America/New_York', async () => {
    const { getByText, getByLabelText } = await render(
      <BookingStepSlot
        slots={slots}
        selectedStart={slotFixture.start_at}
        timeZone={timezone}
        onSelect={() => {}}
      />
    );

    // Visible slot text is exactly "6:30 AM"
    expect(getByText('6:30 AM')).toBeTruthy();

    // Accessibility label includes time and staff name
    const accessibilityLabel = getByLabelText('6:30 AM con Alex');
    expect(accessibilityLabel).toBeDefined();

    // Raw ISO instant must NOT appear as customer-visible text
    expect(() => getByText(slotFixture.start_at)).toThrow();
  });

  it('shows "Choose a location before viewing available times." when timeZone is null', async () => {
    const { getByText, queryByLabelText } = await render(
      <BookingStepSlot
        slots={slots}
        selectedStart={null}
        timeZone={null}
        onSelect={() => {}}
      />
    );

    // Exact guard text appears
    expect(getByText('Elige una sede antes de consultar los horarios disponibles.')).toBeTruthy();

    // Slot accessibility label is absent (no slot cards rendered)
    expect(queryByLabelText(/con Alex/)).toBeNull();
  });
});
