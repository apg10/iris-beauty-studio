import React from 'react';
import { fireEvent, render } from '@testing-library/react-native';
import { ServiceCatalogScreen, ServiceDetailScreen } from './ServiceCatalogScreen';

const service = {
  id: 7,
  name: 'Servicio recibido',
  description: 'Descripción recibida desde el catálogo.',
  durationMinutes: 45,
  price: 80,
  currency: 'COP',
};

describe('ServiceCatalogScreen', () => {
  it('shows service price and duration without creating local catalog data', async () => {
    const onSelect = jest.fn();
    const { getByText, getByRole } = await render(
      <ServiceCatalogScreen
        services={[service]}
        onSelect={onSelect}
        onBack={jest.fn()}
      />,
    );

    expect(getByText('Servicio recibido')).toBeTruthy();
    expect(getByText('Descripción recibida desde el catálogo.')).toBeTruthy();
    expect(getByText('COP 80')).toBeTruthy();
    expect(getByText('45 min')).toBeTruthy();

    fireEvent.press(getByRole('button', { name: 'Ver detalles de Servicio recibido' }));
    expect(onSelect).toHaveBeenCalledWith(service);
  });

  it('keeps the existing booking CTA in the service detail presentation', async () => {
    const onBook = jest.fn();
    const { getByText, getByRole } = await render(
      <ServiceDetailScreen service={service} onBook={onBook} onBack={jest.fn()} />,
    );

    expect(getByText('Descripción recibida desde el catálogo.')).toBeTruthy();
    expect(getByText('COP 80')).toBeTruthy();
    fireEvent.press(getByRole('button', { name: 'Reservar Servicio recibido' }));
    expect(onBook).toHaveBeenCalledTimes(1);
  });
});
