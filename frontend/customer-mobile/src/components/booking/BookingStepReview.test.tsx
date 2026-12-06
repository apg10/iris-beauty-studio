/// <reference types="jest" />

/**
 * Focused React Native Testing Library tests for BookingStepReview.
 *
 * Covers:
 * 1. Review title and all labelled appointment data rendered with fixture values.
 * 2. Formatted total exactly as "USD 25.00".
 * 3. No element with accessibility role button.
 */

import React from 'react';
import { render, fireEvent } from '@testing-library/react-native';
import { BookingStepReview } from './BookingStepReview';

// ─── Stable Fixture ─────────────────────────────────────────────────

const FILL = {
  serviceName: 'Gel manicure',
  durationMinutes: 30,
  price: 25,
  currency: 'USD',
  locationName: 'Downtown Branch',
  staffName: 'Alex',
  dateLabel: 'Monday, October 6',
  timeLabel: '10:30 AM',
};

describe('BookingStepReview', () => {
  it('renders the review title and all labelled appointment data', async () => {
    const { getByText } = await render(<BookingStepReview {...FILL} />);

    // Title
    expect(getByText('Revisa tu reserva')).toBeTruthy();

    // Row labels
    expect(getByText('Servicio')).toBeTruthy();
    expect(getByText('Sede')).toBeTruthy();
    expect(getByText('Técnica')).toBeTruthy();
    expect(getByText('Fecha')).toBeTruthy();
    expect(getByText('Horario')).toBeTruthy();
    expect(getByText('Total')).toBeTruthy();

    // Row values with fixture data
    expect(getByText('Gel manicure — 30 min')).toBeTruthy();
    expect(getByText(FILL.locationName)).toBeTruthy();
    expect(getByText(FILL.staffName)).toBeTruthy();
    expect(getByText(FILL.dateLabel)).toBeTruthy();
    expect(getByText(FILL.timeLabel)).toBeTruthy();
  });

  it('renders the formatted total exactly as USD 25.00', async () => {
    const { getByText } = await render(<BookingStepReview {...FILL} />);
    expect(getByText('USD 25.00')).toBeTruthy();
  });

  it('renders no element with accessibility role button (no onBookNow)', async () => {
    const renderResult = await render(<BookingStepReview {...FILL} />);
    const json = renderResult.toJSON();

    function hasButton(node: any): boolean {
      if (!node) return false;
      if (node.props?.accessibilityRole === 'button') return true;
      if (Array.isArray(node.children)) {
        return node.children.some(hasButton);
      }
      return false;
    }

    // Without onBookNow, the component should never render a button element.
    expect(hasButton(json)).toBe(false);
  });

  // ─── CTA Button Tests (guest checkout approved per ADR-012) ─────────

  it('renders Book Now button when onBookNow is provided', async () => {
    const onBookNow = jest.fn();
    const { getByLabelText } = await render(<BookingStepReview {...FILL} onBookNow={onBookNow} />);
    expect(getByLabelText('Reservar ahora')).toBeTruthy();
  });

  it('Book Now button is enabled when not booking (press calls handler)', async () => {
    const onBookNow = jest.fn();
    const { getByLabelText } = await render(<BookingStepReview {...FILL} onBookNow={onBookNow} />);
    fireEvent.press(getByLabelText('Reservar ahora'));
    expect(onBookNow).toHaveBeenCalledTimes(1);
  });

  it('Book Now button is disabled while isBooking is true (press does not call handler)', async () => {
    const onBookNow = jest.fn();
    const { getByLabelText } = await render(
      <BookingStepReview {...FILL} onBookNow={onBookNow} isBooking={true} />
    );
    fireEvent.press(getByLabelText('Reservar ahora'));
    expect(onBookNow).not.toHaveBeenCalled();
  });

  it('does not render Book Now when onBookNow is undefined', async () => {
    const { queryByLabelText } = await render(<BookingStepReview {...FILL} />);
    expect(queryByLabelText('Reservar ahora')).toBeNull();
  });

  it('does not render any auth-gate text when onBookNow is provided', async () => {
    const onBookNow = jest.fn();
    const { getByText, queryByText } = await render(
      <BookingStepReview {...FILL} onBookNow={onBookNow} />
    );
    // Book Now CTA must be present
    expect(getByText('Reservar ahora')).toBeTruthy();
    // No sign-in prerequisite text should appear
    expect(queryByText(/Sign in/)).toBeNull();
  });
});
