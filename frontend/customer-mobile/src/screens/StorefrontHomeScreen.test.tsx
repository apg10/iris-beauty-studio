import React from 'react';
import { fireEvent, render } from '@testing-library/react-native';
import { Text } from 'react-native';
import { StorefrontHomeScreen } from './StorefrontHomeScreen';

describe('StorefrontHomeScreen', () => {
  it('renders Iris categories, hero CTA, and API-backed content slot', async () => {
    const onBrowseServices = jest.fn();
    const { getByText, getByRole } = await render(
      <StorefrontHomeScreen
        tenantName="Iris Beauty Studio"
        onBrowseServices={onBrowseServices}
      >
        <Text>Servicio API</Text>
      </StorefrontHomeScreen>,
    );

    expect(getByText('Tu momento de belleza')).toBeTruthy();
    expect(getByText('Uñas')).toBeTruthy();
    expect(getByText('Spa')).toBeTruthy();
    expect(getByText('Maquillaje')).toBeTruthy();
    expect(getByText('Servicios')).toBeTruthy();

    fireEvent.press(getByRole('button', { name: 'Ver servicios' }));
    expect(onBrowseServices).toHaveBeenCalledTimes(1);
  });
});
