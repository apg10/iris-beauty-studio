import { StyleSheet, Text as RNText, TextInput as RNTextInput } from 'react-native';
import type { TextInputProps, TextProps } from 'react-native';
import { fontFamilyForWeight } from './tokens';

/**
 * Drop-in replacements for React Native's Text and TextInput that render in
 * Poppins. Poppins ships one font file per weight, so the requested
 * `fontWeight` is translated into the matching family name and then reset to
 * normal (otherwise the platform would synthesize a second bold on top).
 */
function withPoppins(style: TextProps['style']) {
  const flat = StyleSheet.flatten(style) ?? {};
  return [style, { fontFamily: fontFamilyForWeight(flat.fontWeight), fontWeight: 'normal' as const }];
}

export function Text({ style, ...props }: TextProps) {
  return <RNText {...props} style={withPoppins(style)} />;
}

export function TextInput({ style, ...props }: TextInputProps) {
  return <RNTextInput {...props} style={withPoppins(style)} />;
}
