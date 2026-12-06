import { ActivityIndicator, View } from 'react-native';
import App from './App';
import { colors } from './src/ui/tokens';
import { useAppFonts } from './src/ui/useAppFonts';

/** Waits for Poppins to load, then renders the app. */
export default function Root() {
  const fontsReady = useAppFonts();
  if (!fontsReady) {
    return (
      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.background }}>
        <ActivityIndicator color={colors.primary} />
      </View>
    );
  }
  return <App />;
}
