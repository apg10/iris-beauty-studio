import { formatMoney } from './currency';

describe('formatMoney', () => {
  it('formats Colombian pesos with Colombian grouping and no decimals', () => {
    expect(formatMoney(23000, 'COP')).toBe('COP 23.000');
  });

  it('keeps an unknown currency explicit instead of defaulting to USD', () => {
    expect(formatMoney(23, 'XYZ')).toBe('XYZ 23.00');
    expect(formatMoney(23, '')).toBe('Moneda 23,00');
  });
});
