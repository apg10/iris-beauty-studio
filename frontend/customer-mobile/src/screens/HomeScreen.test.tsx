/// <reference types="jest" />

import React from 'react';
import { render, fireEvent } from '@testing-library/react-native';
import { HomeScreen } from './HomeScreen';

describe('HomeScreen', () => {
  it('renders the exact brand, greeting, and neutral appointment empty copy', async () => {
    const { getByText, getByRole } = await render(
      <HomeScreen onBookAppointment={jest.fn()} />,
    );

    expect(getByText('IRIS BEAUTY STUDIO')).toBeTruthy();
    expect(getByText('Welcome to Iris Beauty Studio')).toBeTruthy();
    expect(getByRole('header', { name: 'Welcome to Iris Beauty Studio' })).toBeTruthy();
    expect(getByText('TU PRÓXIMA CITA')).toBeTruthy();
    expect(getByText('No tienes citas próximas')).toBeTruthy();
    expect(getByText('¿Listo para reservar tu próxima cita?')).toBeTruthy();
    expect(getByText('Reservar una cita')).toBeTruthy();
  });

  it('exposes the booking button by role and label and invokes its callback once', async () => {
    const onBookAppointment = jest.fn();
    const { getByRole } = await render(
      <HomeScreen onBookAppointment={onBookAppointment} />,
    );

    expect(onBookAppointment).not.toHaveBeenCalled();
    fireEvent.press(getByRole('button', { name: 'Reservar una cita' }));
    expect(onBookAppointment).toHaveBeenCalledTimes(1);
    expect(onBookAppointment).toHaveBeenCalledWith();
  });

  it('has only one button and no status, price, identity, or future-action UI', async () => {
    const { getAllByRole, getAllByText, queryByText } = await render(
      <HomeScreen onBookAppointment={jest.fn()} />,
    );

    expect(getAllByRole('button')).toHaveLength(1);
    expect(getAllByText(/.+/)).toHaveLength(6);
    expect(
      queryByText(
        /confirmed|\$|\bUSD\b|pay at salon|\bAdrian\b|^AD$|quick actions|profile|login|reschedule|cancel|shop|promotion/i,
      ),
    ).toBeNull();
  });
});
