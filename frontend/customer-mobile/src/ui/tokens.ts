// Customer Mobile source of visual values. Subsequent slices adopt tokens gradually.
// This declaration does not load Manrope or alter runtime typography.
export const colors = {
  background: '#FBF9F5',
  cream: '#F5F0E8',
  surface: '#FFFFFF',
  text: '#1C1A17',
  secondaryText: '#57534E',
  copper: '#B8734F',
  copperPressed: '#A26240',
  sage: '#6E7E6B',
  sageLight: '#E8F0E6',
  olive: '#69734D',
  oliveLight: '#E9EBD9',
  oliveBorder: '#CCD2B5',
  darkGreen: '#24382D',
  border: '#E8E2D8',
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
  full: 9999,
} as const;
