import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { Text } from '../ui/Text';
import { SafeAreaView } from 'react-native-safe-area-context';
import { colors, spacing, radii } from '../ui/tokens';

export interface HomeScreenProps {
  onBookAppointment: () => void;
}

export function HomeScreen({ onBookAppointment }: HomeScreenProps) {
  return (
    <SafeAreaView style={styles.container}>
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.header}>
          <Text style={styles.brand}>IRIS BEAUTY STUDIO</Text>
          <Text accessibilityRole="header" style={styles.heading}>
            Welcome to Iris Beauty Studio
          </Text>
        </View>

        <Text style={styles.sectionLabel}>TU PRÓXIMA CITA</Text>
        <View style={styles.card}>
          <Text style={styles.emptyTitle}>No tienes citas próximas</Text>
          <Text style={styles.emptyDescription}>¿Listo para reservar tu próxima cita?</Text>
        </View>

        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Reservar una cita"
          onPress={() => onBookAppointment()}
          style={({ pressed }) => [
            styles.bookButton,
            { backgroundColor: pressed ? colors.primaryPressed : colors.primary },
          ]}
        >
          <Text style={styles.bookButtonText}>Reservar una cita</Text>
        </Pressable>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.background,
  },
  content: {
    flexGrow: 1,
    paddingHorizontal: spacing.xxl,
    paddingVertical: spacing.xxxl,
  },
  header: {
    marginBottom: spacing.xxxl,
  },
  brand: {
    color: colors.secondaryText,
    fontSize: 14,
    fontWeight: '600',
    lineHeight: 22,
    letterSpacing: 1.5,
    marginBottom: spacing.md,
  },
  heading: {
    color: colors.text,
    fontSize: 32,
    fontWeight: '700',
    lineHeight: 40,
  },
  sectionLabel: {
    color: colors.secondaryText,
    fontSize: 14,
    fontWeight: '600',
    lineHeight: 22,
    letterSpacing: 1,
    marginBottom: spacing.lg,
  },
  card: {
    backgroundColor: colors.surface,
    borderRadius: radii.lg,
    borderWidth: 1,
    borderColor: colors.border,
    padding: spacing.xxl,
  },
  emptyTitle: {
    color: colors.text,
    fontSize: 20,
    fontWeight: '600',
    lineHeight: 28,
    marginBottom: spacing.sm,
  },
  emptyDescription: {
    color: colors.secondaryText,
    fontSize: 16,
    lineHeight: 24,
  },
  bookButton: {
    alignItems: 'center',
    justifyContent: 'center',
    minHeight: 56,
    borderRadius: radii.md,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.lg,
    marginTop: spacing.xxl,
  },
  bookButtonText: {
    color: '#FFFFFF',
    fontSize: 18,
    fontWeight: '700',
    lineHeight: 26,
    textAlign: 'center',
  },
});
