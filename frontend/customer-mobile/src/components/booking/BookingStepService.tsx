/**
 * BookingStepService — Service selection screen component.
 *
 * Renders a list of services from the catalog with selection support.
 */

import { ScrollView, TouchableOpacity, View, TextStyle, ViewStyle } from 'react-native';
import { Text } from '../../ui/Text';
import { colors, shadows } from '../../ui/tokens';
import { formatMoney } from '../../utils/currency';

// ─── Types ──────────────────────────────────────────────────────────

export interface BookingService {
  id: number;
  name: string;
  description?: string;
  categoryName?: string | null;
  durationMinutes: number;
  price: number;
  currency: string;
}

export interface BookingStepServiceProps {
  services: BookingService[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  emptyMessage?: string;
  compact?: boolean;
}

// ─── Service Card Component ─────────────────────────────────────────

function ServiceCard({
  service,
  selected,
  onSelect,
}: {
  service: BookingService;
  selected: boolean;
  onSelect: () => void;
}) {
  const durationLabel =
    service.durationMinutes < 60
      ? `${service.durationMinutes} min`
      : `${Math.floor(service.durationMinutes / 60)}h ${service.durationMinutes % 60}m`;

  return (
    <TouchableOpacity
      accessibilityRole="button"
      accessibilityState={{ selected }}
      accessibilityLabel={`${service.name} — ${durationLabel}, ${formatMoney(service.price, service.currency)}`}
      onPress={onSelect}
      style={[styles.card, selected && styles.cardSelected]}
    >
      {/* Left accent bar */}
      <View
        style={[
          styles.accentBar,
          selected ? styles.accentBarSelected : styles.accentBarDefault,
        ]}
      />

      <View style={styles.cardContent}>
        <Text style={styles.serviceName}>{service.name}</Text>
        {service.description ? (
          <Text style={styles.serviceDescription} numberOfLines={2}>
            {service.description}
          </Text>
        ) : null}
        <Text style={styles.serviceMeta}>{durationLabel}</Text>
        <Text style={styles.servicePrice}>
          {formatMoney(service.price, service.currency)}
        </Text>
      </View>

      {/* Selection indicator */}
      <View
        style={[
          styles.checkCircle,
          selected && styles.checkCircleSelected,
        ]}
      >
        {selected && <Text style={styles.checkIcon}>✓</Text>}
      </View>
    </TouchableOpacity>
  );
}

// ─── Empty State Component ──────────────────────────────────────────

function EmptyCatalog({ message }: { message?: string }) {
  return (
    <View style={styles.emptyState}>
      <Text style={styles.emptyTitle}>No hay servicios disponibles</Text>
      <Text style={styles.emptySubtitle}>{message ?? 'Este salón no tiene servicios activos disponibles en este momento.'}</Text>
    </View>
  );
}

// ─── Component ──────────────────────────────────────────────────────

export function BookingStepService({
  services,
  selectedId,
  onSelect,
  emptyMessage,
  compact = false,
}: BookingStepServiceProps) {
  return (
    <View style={[styles.container, compact && styles.containerCompact]}>
      <Text style={compact ? styles.titleCompact : styles.title}>
        ¿Qué servicio deseas reservar?
      </Text>

      {services.length === 0 ? (
        <EmptyCatalog message={emptyMessage} />
      ) : (
        <ScrollView
          scrollEnabled={!compact}
          nestedScrollEnabled
          contentContainerStyle={styles.list}
        >
          {services.map((service) => (
            <ServiceCard
              key={service.id}
              service={service}
              selected={selectedId === service.id}
              onSelect={() => onSelect(service.id)}
            />
          ))}
        </ScrollView>
      )}
    </View>
  );
}

// ─── Styles ─────────────────────────────────────────────────────────

const styles = {
  container: {
    flex: 1,
    paddingHorizontal: 24,
    paddingTop: 16,
  } as ViewStyle,
  containerCompact: {
    paddingHorizontal: 0,
    paddingTop: 0,
  } as ViewStyle,
  titleCompact: {
    fontSize: 16,
    lineHeight: 22,
    marginBottom: 12,
    color: colors.secondaryText,
    fontWeight: '500' as const,
  } as TextStyle,
  title: {
    fontSize: 28,
    fontWeight: '700' as const,
    color: colors.text,
    lineHeight: 36,
    marginBottom: 20,
  } as TextStyle,
  list: {
    paddingBottom: 16,
  } as ViewStyle,
  card: {
    flexDirection: 'row' as const,
    alignItems: 'center' as const,
    backgroundColor: colors.surface,
    borderRadius: 20,
    borderWidth: 1.5,
    borderColor: colors.border,
    boxShadow: shadows.card,
    minHeight: 72,
    marginBottom: 16,
    paddingHorizontal: 16,
    paddingVertical: 16,
  } as ViewStyle,
  cardSelected: {
    borderColor: colors.primary,
    backgroundColor: colors.blush,
  } as ViewStyle,
  accentBar: {
    width: 4,
    borderRadius: 2,
    height: 36,
    marginRight: 14,
  } as ViewStyle,
  accentBarDefault: {
    backgroundColor: colors.border,
  } as ViewStyle,
  accentBarSelected: {
    backgroundColor: colors.primary,
  } as ViewStyle,
  cardContent: {
    flex: 1,
  } as ViewStyle,
  serviceName: {
    fontSize: 17,
    fontWeight: '700' as const,
    color: colors.text,
    marginBottom: 4,
  } as TextStyle,
  serviceDescription: {
    fontSize: 13,
    color: colors.secondaryText,
    lineHeight: 18,
    marginBottom: 4,
  } as TextStyle,
  serviceMeta: {
    fontSize: 14,
    color: colors.secondaryText,
    marginBottom: 2,
  } as TextStyle,
  servicePrice: {
    fontSize: 17,
    fontWeight: '700' as const,
    color: colors.primary,
    marginTop: 4,
  } as TextStyle,
  checkCircle: {
    width: 28,
    height: 28,
    borderRadius: 14,
    borderWidth: 2,
    borderColor: colors.border,
    alignItems: 'center' as const,
    justifyContent: 'center' as const,
    marginLeft: 12,
  } as ViewStyle,
  checkCircleSelected: {
    borderColor: colors.primary,
    backgroundColor: colors.primary,
  } as ViewStyle,
  checkIcon: {
    color: colors.surface,
    fontSize: 14,
    fontWeight: '700' as const,
  } as TextStyle,
  emptyState: {
    flex: 1,
    justifyContent: 'center' as const,
    alignItems: 'center' as const,
    paddingVertical: 60,
  } as ViewStyle,
  emptyTitle: {
    fontSize: 17,
    fontWeight: '700' as const,
    color: colors.text,
    marginBottom: 8,
  } as TextStyle,
  emptySubtitle: {
    fontSize: 14,
    color: colors.secondaryText,
    textAlign: 'center' as const,
    lineHeight: 20,
  } as TextStyle,
};
