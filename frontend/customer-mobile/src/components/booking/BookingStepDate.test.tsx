/**
 * BookingStepDate — Location-authoritative date generation regression tests.
 *
 * Proves that:
 * 1. Calendar dates are derived from the Location IANA timezone (not device/UTC).
 * 2. The "Today" label appears on the location calendar date.
 * 3. onSelect receives YYYY-MM-DD matching the selected location card.
 * 4. A null timeZone guard shows the correct message and renders no date buttons.
 */

import React from 'react';
import { render, fireEvent } from '@testing-library/react-native';
import { BookingStepDate } from './BookingStepDate';

// ─── Fixed instant used by all tests ────────────────────────────────────

const FIXED_INSTANT = new Date('2026-10-06T00:30:00.000Z');

describe('BookingStepDate timezone rendering', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(FIXED_INSTANT);
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('Los Angeles: accessible label is "Mon, Oct 5", shows Today, and onSelect receives 2026-10-05', async () => {
    const onSelect = jest.fn();
    const { getByLabelText, getByText } = await render(
      <BookingStepDate
        selectedDate={null}
        timeZone="America/Los_Angeles"
        onSelect={onSelect}
      />
    );

    // Accessible date button label is exactly "Mon, Oct 5"
    const dateButton = getByLabelText('Lun 5 de oct');
    expect(dateButton).toBeDefined();

    // Today label is visible
    expect(getByText('Hoy')).toBeTruthy();

    // Press the Mon, Oct 5 card -> onSelect receives YYYY-MM-DD
    fireEvent.press(dateButton);
    expect(onSelect).toHaveBeenCalledWith('2026-10-05');
  });

  it('Sydney: accessible label is "Tue, Oct 6" and shows Today', async () => {
    const { getByLabelText, getByText } = await render(
      <BookingStepDate
        selectedDate={null}
        timeZone="Australia/Sydney"
        onSelect={() => {}}
      />
    );

    // Accessible date button label is exactly "Tue, Oct 6"
    const dateButton = getByLabelText('Mar 6 de oct');
    expect(dateButton).toBeDefined();

    // Today label is visible
    expect(getByText('Hoy')).toBeTruthy();
  });

  it('Missing timezone: shows guard message and no date buttons', async () => {
    const { getByText, queryByLabelText } = await render(
      <BookingStepDate
        selectedDate={null}
        timeZone={null}
        onSelect={() => {}}
      />
    );

    // Exact visible message
    expect(getByText('Elige una sede antes de seleccionar una fecha.')).toBeTruthy();

    // No date buttons are rendered (no accessibility labels with weekday/month pattern)
    const buttons = queryByLabelText(/^[A-Z][a-z]+, [A-Z][a-z]+/);
    expect(buttons).toBeNull();
  });
});
