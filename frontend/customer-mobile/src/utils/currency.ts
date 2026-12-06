/**
 * Customer-facing amount formatting.
 *
 * Currency is supplied by the catalog/API. Never infer a currency when the
 * value is missing or unknown.
 */
export function formatMoney(amount: number, currency: string): string {
  const numericAmount = Number(amount);
  const code = typeof currency === 'string' ? currency.trim().toUpperCase() : '';
  const fallbackCode = code || 'Moneda';

  if (!Number.isFinite(numericAmount)) {
    return `${fallbackCode} —`;
  }

  if (code === 'COP') {
    const formatted = new Intl.NumberFormat('es-CO', {
      minimumFractionDigits: 0,
      maximumFractionDigits: 0,
      useGrouping: true,
    }).format(numericAmount);
    return `COP ${formatted}`;
  }

  const fallbackNumber = new Intl.NumberFormat('es-CO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    useGrouping: true,
  }).format(numericAmount);

  if (!/^[A-Z]{3}$/.test(code)) {
    return `${fallbackCode} ${fallbackNumber}`;
  }

  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: code,
      currencyDisplay: 'code',
    }).format(numericAmount).replace(/\u00a0/g, ' ');
  } catch {
    // Keep the API-provided code visible without inventing a different one.
    return `${code} ${fallbackNumber}`;
  }
}
