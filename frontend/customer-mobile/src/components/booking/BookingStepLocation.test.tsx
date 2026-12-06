import { fireEvent, render } from '@testing-library/react-native';
import { BookingStepLocation } from './BookingStepLocation';

describe('BookingStepLocation timezone contract', () => {
  it('allows a valid location and presents its local timezone label', async () => {
    const onSelect = jest.fn();
    const { getByLabelText } = await render(
      <BookingStepLocation
        locations={[{ id: 1, name: 'Main Branch', timezone: 'America/New_York' }]}
        selectedId={null}
        onSelect={onSelect}
      />,
    );

    const location = getByLabelText('Seleccionar sede Main Branch — Hora local · New York');
    fireEvent.press(location);
    expect(onSelect).toHaveBeenCalledWith(1);
  });

  it('disables an invalid-timezone location instead of falling back to local time', async () => {
    const onSelect = jest.fn();
    const { getByLabelText } = await render(
      <BookingStepLocation
        locations={[{ id: 2, name: 'Broken Branch', timezone: 'Not/A_Timezone' }]}
        selectedId={null}
        onSelect={onSelect}
      />,
    );

    const location = getByLabelText('Seleccionar sede Broken Branch — Zona horaria no disponible');
    expect(location.props.accessibilityState.disabled).toBe(true);
    fireEvent.press(location);
    expect(onSelect).not.toHaveBeenCalled();
  });
});
