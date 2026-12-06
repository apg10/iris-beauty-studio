// Customer Mobile source of visual values.
// Palette: soft blush backgrounds, dusty-rose primary, deep plum for emphasis
// and a champagne accent. Text/background pairs meet WCAG AA contrast.
export const colors = {
  background: '#FFF8F6',
  cream: '#FBEDEA',
  surface: '#FFFFFF',
  text: '#2B1E23',
  secondaryText: '#6E5B62',
  mutedText: '#9A8890',
  primary: '#B04A66',
  primaryPressed: '#963B55',
  mauve: '#8A6B7D',
  blush: '#FCE8EC',
  blushSoft: '#FBEDEA',
  blushBorder: '#F0CBD3',
  plum: '#4A2638',
  champagne: '#C9A27A',
  champagneLight: '#F6EBDD',
  border: '#F0DDE0',
  errorBg: '#FDECEA',
  errorText: '#C0392B',
} as const;

export const spacing = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 20,
  xxl: 24,
  xxxl: 32,
} as const;

export const radii = {
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  full: 9999,
} as const;

// Soft, rose-tinted elevation. `boxShadow` is supported by React Native 0.86
// and React Native Web.
export const shadows = {
  card: '0 2px 12px rgba(176, 74, 102, 0.08)',
  raised: '0 6px 20px rgba(176, 74, 102, 0.16)',
  nav: '0 -4px 16px rgba(74, 38, 56, 0.06)',
} as const;

// Poppins is the only typeface in the app. One family name per weight, as
// registered in src/ui/useAppFonts.ts.
export const fonts = {
  regular: 'Poppins_400Regular',
  medium: 'Poppins_500Medium',
  semibold: 'Poppins_600SemiBold',
  bold: 'Poppins_700Bold',
} as const;

export function fontFamilyForWeight(weight: unknown): string {
  const w = weight === 'bold' ? 700 : Number(weight);
  // Poppins is wide and visually heavy, so each requested weight renders one
  // step lighter. This keeps the look airy and premium.
  if (!Number.isFinite(w) || w <= 400) return fonts.regular;
  if (w <= 600) return fonts.medium;
  return fonts.semibold;
}
