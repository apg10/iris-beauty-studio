import { useFonts } from 'expo-font';

/** Loads the four Poppins weights used by the app. Returns true when ready. */
export function useAppFonts(): boolean {
  const [loaded, error] = useFonts({
    Poppins_400Regular: require('../../assets/fonts/Poppins-Regular.ttf'),
    Poppins_500Medium: require('../../assets/fonts/Poppins-Medium.ttf'),
    Poppins_600SemiBold: require('../../assets/fonts/Poppins-SemiBold.ttf'),
    Poppins_700Bold: require('../../assets/fonts/Poppins-Bold.ttf'),
  });
  // On error fall back to the system font rather than blocking the app.
  return loaded || error != null;
}
