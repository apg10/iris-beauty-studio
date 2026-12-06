import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { Text } from '../ui/Text';
import type { BookingService } from '../hooks/useBookingFlow';
import { colors, radii, spacing } from '../ui/tokens';
import { formatMoney } from '../utils/currency';

export interface ServiceCatalogScreenProps {
  services: BookingService[];
  onSelect: (service: BookingService) => void;
  onBack: () => void;
}

export function ServiceCatalogScreen({
  services,
  onSelect,
  onBack,
}: ServiceCatalogScreenProps) {
  return (
    <View style={styles.screen}>
      <ScrollView
        contentContainerStyle={styles.content}
        showsVerticalScrollIndicator={false}
      >
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Volver al inicio"
          onPress={onBack}
          style={styles.backButton}
        >
          <Text style={styles.backText}>← Inicio</Text>
        </Pressable>
        <Text accessibilityRole="header" style={styles.title}>
          Nuestros servicios
        </Text>
        <Text style={styles.subtitle}>
          Elige un servicio para conocer sus detalles y reservar tu cita.
        </Text>

        <Text style={styles.categoryHeading}>Categorías informativas</Text>
        <View style={styles.categoryRow}>
          {['Uñas', 'Spa', 'Maquillaje'].map((category) => (
            <View key={category} style={styles.categoryChip}>
              <Text style={styles.categoryText}>{category}</Text>
            </View>
          ))}
        </View>

        {services.length === 0 ? (
          <View style={styles.empty}>
            <Text style={styles.emptyTitle}>Catálogo sin servicios</Text>
            <Text style={styles.emptyText}>
              No hay servicios activos para mostrar en este momento.
            </Text>
          </View>
        ) : (
          services.map((service) => (
            <Pressable
              key={service.id}
              accessibilityRole="button"
              accessibilityLabel={`Ver detalles de ${service.name}`}
              onPress={() => onSelect(service)}
              style={({ pressed }) => [
                styles.card,
                pressed && styles.cardPressed,
              ]}
            >
              <View style={styles.cardAccent} />
              <View style={styles.cardCopy}>
                <Text style={styles.serviceName}>{service.name}</Text>
                {service.description ? (
                  <Text style={styles.description} numberOfLines={2}>
                    {service.description}
                  </Text>
                ) : null}
                <Text style={styles.meta}>
                  {service.durationMinutes} min
                </Text>
              </View>
              <Text style={styles.price}>
                {formatMoney(service.price, service.currency)}
              </Text>
            </Pressable>
          ))
        )}
      </ScrollView>
    </View>
  );
}

export interface ServiceDetailScreenProps {
  service: BookingService;
  onBook: () => void;
  onBack: () => void;
}

export function ServiceDetailScreen({
  service,
  onBook,
  onBack,
}: ServiceDetailScreenProps) {
  return (
    <ScrollView
      style={styles.screen}
      contentContainerStyle={styles.detailContent}
      showsVerticalScrollIndicator={false}
    >
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Volver a servicios"
        onPress={onBack}
        style={styles.backButton}
      >
        <Text style={styles.backText}>← Servicios</Text>
      </Pressable>
      <View style={styles.detailBadge}>
        <Text style={styles.detailBadgeText}>SERVICIO</Text>
      </View>
      <Text accessibilityRole="header" style={styles.detailTitle}>
        {service.name}
      </Text>
      <View style={styles.detailMetaRow}>
        <Text style={styles.detailMeta}>
          {service.durationMinutes} min
        </Text>
        <Text style={styles.detailPrice}>
          {formatMoney(service.price, service.currency)}
        </Text>
      </View>
      <View style={styles.detailCard}>
        <Text style={styles.detailLabel}>Sobre este servicio</Text>
        <Text style={styles.detailDescription}>
          {service.description || 'Descripción no disponible en el catálogo.'}
        </Text>
      </View>
      <Text style={styles.paymentNote}>
        El método de pago y las condiciones de tu cita se mostrarán durante la
        reserva. El pago presencial depende de la política del salón.
      </Text>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`Reservar ${service.name}`}
        onPress={onBook}
        style={({ pressed }) => [
          styles.bookButton,
          pressed && styles.bookButtonPressed,
        ]}
      >
        <Text style={styles.bookButtonText}>Reservar cita</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: {
    backgroundColor: colors.background,
    flex: 1,
  },
  content: {
    padding: spacing.xxl,
    paddingBottom: spacing.xxxl,
  },
  detailContent: {
    padding: spacing.xxl,
    paddingBottom: spacing.xxxl,
  },
  backButton: {
    alignSelf: 'flex-start',
    minHeight: 44,
    justifyContent: 'center',
    marginBottom: spacing.lg,
  },
  backText: {
    color: colors.mauve,
    fontSize: 15,
    fontWeight: '700',
  },
  title: {
    color: colors.text,
    fontSize: 30,
    fontWeight: '700',
    lineHeight: 38,
  },
  subtitle: {
    color: colors.secondaryText,
    fontSize: 15,
    lineHeight: 22,
    marginTop: spacing.sm,
  },
  categoryHeading: {
    color: colors.secondaryText,
    fontSize: 13,
    fontWeight: '700',
    marginTop: spacing.xl,
  },
  categoryRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: spacing.sm,
    marginVertical: spacing.xl,
  },
  categoryChip: {
    backgroundColor: colors.blushSoft,
    borderRadius: radii.full,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
  },
  categoryText: {
    color: colors.plum,
    fontSize: 13,
    fontWeight: '600',
  },
  card: {
    alignItems: 'center',
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: radii.lg,
    borderWidth: 1,
    flexDirection: 'row',
    marginBottom: spacing.md,
    minHeight: 108,
    padding: spacing.lg,
  },
  cardPressed: {
    backgroundColor: colors.cream,
  },
  cardAccent: {
    alignSelf: 'stretch',
    backgroundColor: colors.mauve,
    borderRadius: 3,
    marginRight: spacing.md,
    width: 5,
  },
  cardCopy: {
    flex: 1,
    paddingRight: spacing.sm,
  },
  serviceName: {
    color: colors.text,
    fontSize: 17,
    fontWeight: '700',
  },
  description: {
    color: colors.secondaryText,
    fontSize: 13,
    lineHeight: 18,
    marginTop: 4,
  },
  meta: {
    color: colors.secondaryText,
    fontSize: 13,
    marginTop: spacing.sm,
  },
  price: {
    color: colors.plum,
    fontSize: 15,
    fontWeight: '700',
  },
  empty: {
    alignItems: 'center',
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: radii.lg,
    borderWidth: 1,
    padding: spacing.xxl,
  },
  emptyTitle: {
    color: colors.text,
    fontSize: 18,
    fontWeight: '700',
  },
  emptyText: {
    color: colors.secondaryText,
    fontSize: 14,
    lineHeight: 20,
    marginTop: spacing.sm,
    textAlign: 'center',
  },
  detailBadge: {
    alignSelf: 'flex-start',
    backgroundColor: colors.blushSoft,
    borderRadius: radii.full,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
  },
  detailBadgeText: {
    color: colors.plum,
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 1.2,
  },
  detailTitle: {
    color: colors.text,
    fontSize: 34,
    fontWeight: '700',
    lineHeight: 42,
    marginTop: spacing.lg,
  },
  detailMetaRow: {
    alignItems: 'center',
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginTop: spacing.md,
  },
  detailMeta: {
    color: colors.secondaryText,
    fontSize: 16,
  },
  detailPrice: {
    color: colors.plum,
    fontSize: 20,
    fontWeight: '700',
  },
  detailCard: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: radii.lg,
    borderWidth: 1,
    marginTop: spacing.xxl,
    padding: spacing.xl,
  },
  detailLabel: {
    color: colors.text,
    fontSize: 16,
    fontWeight: '700',
  },
  detailDescription: {
    color: colors.secondaryText,
    fontSize: 15,
    lineHeight: 23,
    marginTop: spacing.sm,
  },
  paymentNote: {
    color: colors.secondaryText,
    fontSize: 13,
    lineHeight: 19,
    marginTop: spacing.xl,
  },
  bookButton: {
    alignItems: 'center',
    backgroundColor: colors.plum,
    borderRadius: radii.md,
    justifyContent: 'center',
    marginTop: spacing.xxl,
    minHeight: 54,
  },
  bookButtonPressed: {
    opacity: 0.82,
  },
  bookButtonText: {
    color: colors.surface,
    fontSize: 16,
    fontWeight: '700',
  },
});
