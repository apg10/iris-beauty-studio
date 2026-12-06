import type { ReactNode } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { colors, radii, spacing } from '../ui/tokens';

export interface StorefrontHomeScreenProps {
  tenantName: string;
  locationName?: string;
  onBrowseServices: () => void;
  children?: ReactNode;
}

const CATEGORIES = ['Uñas', 'Spa', 'Maquillaje'];

/**
 * Storefront landing surface. Service cards remain the child of the booking
 * flow so selection continues to use the existing backend-backed flow.
 */
export function StorefrontHomeScreen({
  tenantName,
  locationName,
  onBrowseServices,
  children,
}: StorefrontHomeScreenProps) {
  return (
    <View style={styles.screen}>
      <ScrollView
        contentContainerStyle={styles.content}
        showsVerticalScrollIndicator={false}
      >
        <View style={styles.header}>
          <Text style={styles.eyebrow}>IRIS BEAUTY STUDIO</Text>
          <Text accessibilityRole="header" style={styles.title}>
            Tu momento de belleza
          </Text>
          <Text style={styles.subtitle}>
            Descubre servicios pensados para ti en {tenantName}.
          </Text>
          {locationName ? (
            <View style={styles.locationChip}>
              <Text style={styles.locationChipLabel}>📍 Sede </Text>
              <Text style={styles.locationChipText}>{locationName}</Text>
            </View>
          ) : null}
        </View>

        <View style={styles.hero}>
          <View style={styles.heroCopy}>
            <Text style={styles.heroEyebrow}>CUIDADO CON INTENCIÓN</Text>
            <Text style={styles.heroTitle}>Reserva tu próximo ritual</Text>
            <Text style={styles.heroBody}>
              Elige un servicio del catálogo y encuentra un horario disponible.
            </Text>
          </View>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Ver servicios"
            onPress={onBrowseServices}
            style={({ pressed }) => [
              styles.heroButton,
              pressed && styles.heroButtonPressed,
            ]}
          >
            <Text style={styles.heroButtonText}>Ver servicios</Text>
          </Pressable>
        </View>

        <Text style={styles.sectionTitle}>Categorías informativas</Text>
        <View style={styles.categoryRow}>
          {CATEGORIES.map((category) => (
            <View
              key={category}
              style={styles.categoryChip}
            >
              <Text style={styles.categoryText}>{category}</Text>
            </View>
          ))}
        </View>

        <View style={styles.featuredHeader}>
          <View>
            <Text style={styles.sectionTitle}>Servicios</Text>
            <Text style={styles.sectionSubtitle}>
              Precios y duración según el catálogo actual
            </Text>
          </View>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Ver todos los servicios"
            onPress={onBrowseServices}
            hitSlop={8}
          >
            <Text style={styles.linkText}>Ver todos</Text>
          </Pressable>
        </View>

        {children}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: {
    flex: 1,
    backgroundColor: colors.background,
  },
  content: {
    paddingHorizontal: spacing.xxl,
    paddingTop: spacing.xxl,
    paddingBottom: spacing.xxxl,
  },
  header: {
    marginBottom: spacing.xl,
  },
  eyebrow: {
    color: colors.olive,
    fontSize: 12,
    fontWeight: '700',
    letterSpacing: 1.6,
    marginBottom: spacing.sm,
  },
  title: {
    color: colors.text,
    fontSize: 32,
    fontWeight: '700',
    lineHeight: 40,
  },
  subtitle: {
    color: colors.secondaryText,
    fontSize: 15,
    lineHeight: 22,
    marginTop: spacing.sm,
  },
  locationChip: {
    alignSelf: 'flex-start',
    backgroundColor: colors.oliveLight,
    borderRadius: radii.full,
    flexDirection: 'row',
    marginTop: spacing.md,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
  },
  locationChipLabel: {
    color: colors.darkGreen,
    fontSize: 13,
  },
  locationChipText: {
    color: colors.darkGreen,
    fontSize: 13,
    fontWeight: '700',
  },
  hero: {
    backgroundColor: colors.darkGreen,
    borderRadius: radii.lg,
    padding: spacing.xl,
    marginBottom: spacing.xxl,
  },
  heroCopy: {
    maxWidth: 290,
  },
  heroEyebrow: {
    color: colors.cream,
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 1.4,
    marginBottom: spacing.sm,
  },
  heroTitle: {
    color: colors.surface,
    fontSize: 24,
    fontWeight: '700',
    lineHeight: 30,
  },
  heroBody: {
    color: colors.cream,
    fontSize: 14,
    lineHeight: 20,
    marginTop: spacing.sm,
  },
  heroButton: {
    alignSelf: 'flex-start',
    backgroundColor: colors.cream,
    borderRadius: radii.md,
    marginTop: spacing.lg,
    minHeight: 44,
    justifyContent: 'center',
    paddingHorizontal: spacing.lg,
  },
  heroButtonPressed: {
    opacity: 0.8,
  },
  heroButtonText: {
    color: colors.darkGreen,
    fontSize: 15,
    fontWeight: '700',
  },
  sectionTitle: {
    color: colors.text,
    fontSize: 19,
    fontWeight: '700',
    lineHeight: 26,
  },
  categoryRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: spacing.sm,
    marginTop: spacing.md,
    marginBottom: spacing.xxl,
  },
  categoryChip: {
    backgroundColor: colors.oliveLight,
    borderColor: colors.oliveBorder,
    borderRadius: radii.full,
    borderWidth: 1,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
  },
  categoryText: {
    color: colors.darkGreen,
    fontSize: 14,
    fontWeight: '600',
  },
  featuredHeader: {
    alignItems: 'flex-end',
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginBottom: spacing.md,
  },
  sectionSubtitle: {
    color: colors.secondaryText,
    fontSize: 12,
    lineHeight: 18,
    marginTop: 2,
  },
  linkText: {
    color: colors.olive,
    fontSize: 14,
    fontWeight: '700',
    marginBottom: 2,
  },
});
