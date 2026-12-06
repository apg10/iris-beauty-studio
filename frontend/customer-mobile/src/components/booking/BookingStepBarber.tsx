/**
 * BookingStepBarber — Nail technician (staff) selection screen component.
 *
 * Renders a list of eligible nail technicians for the selected service + location.
 */

import { TouchableOpacity, View, TextStyle, ViewStyle } from 'react-native';
import { Text } from '../../ui/Text';
import { colors } from '../../ui/tokens';

// ─── Types ──────────────────────────────────────────────────────────

export interface BookingStaff {
  id: number;
  display_name: string;
  bio: string;
  avatar_url: string;
}

export interface BookingStepBarberProps {
  staff: BookingStaff[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  loading?: boolean;
  errorMessage?: string;
}

// ─── Nail Technician Card Component ─────────────────────────────────

function BarberCard({
  staff,
  selected,
  onSelect,
}: {
  staff: BookingStaff;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <TouchableOpacity
      accessibilityRole="button"
      accessibilityState={{ selected }}
      accessibilityLabel={`Seleccionar técnica ${staff.display_name}`}
      onPress={onSelect}
      style={[styles.card, selected && styles.cardSelected]}
    >
      {/* Avatar circle */}
      <View style={[styles.avatar, selected && styles.avatarSelected]}>
        <Text style={styles.avatarText}>
          {staff.display_name.charAt(0).toUpperCase()}
        </Text>
      </View>

      <View style={styles.cardContent}>
        <Text style={styles.barberName}>{staff.display_name}</Text>
        {staff.bio ? (
          <Text style={styles.barberBio} numberOfLines={2}>
            {staff.bio}
          </Text>
        ) : null}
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

// ─── Loading State Component ────────────────────────────────────────

function LoadingState() {
  return (
    <View style={styles.loadingContainer}>
      <Text style={styles.loadingText}>Cargando técnicas…</Text>
    </View>
  );
}

// ─── Empty State Component ──────────────────────────────────────────

function EmptyBarberList() {
  return (
    <View style={styles.emptyState}>
      <Text style={styles.emptyTitle}>No hay técnicas disponibles</Text>
      <Text style={styles.emptySubtitle}>
        No encontramos técnicas disponibles para este servicio y sede.
      </Text>
    </View>
  );
}

// ─── Error State Component ──────────────────────────────────────────

function ErrorState({ message }: { message: string }) {
  return (
    <View style={styles.errorContainer}>
      <Text style={styles.errorTitle}>No se pudieron cargar las técnicas</Text>
      <Text style={styles.errorMessage}>{message}</Text>
    </View>
  );
}

// ─── Component ──────────────────────────────────────────────────────

export function BookingStepBarber({
  staff,
  selectedId,
  onSelect,
  loading = false,
  errorMessage,
}: BookingStepBarberProps) {
  return (
    <View style={styles.container}>
      <Text style={styles.title}>Elige tu técnica</Text>

      {loading ? (
        <LoadingState />
      ) : errorMessage ? (
        <ErrorState message={errorMessage} />
      ) : staff.length === 0 ? (
        <EmptyBarberList />
      ) : (
        staff.map((member) => (
          <BarberCard
            key={member.id}
            staff={member}
            selected={selectedId === member.id}
            onSelect={() => onSelect(member.id)}
          />
        ))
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
  title: {
    fontSize: 28,
    fontWeight: '700' as const,
    color: colors.text,
    lineHeight: 36,
    marginBottom: 20,
  } as TextStyle,
  card: {
    flexDirection: 'row',
    alignItems: 'center' as const,
    backgroundColor: colors.surface,
    borderRadius: 20,
    borderWidth: 1.5,
    borderColor: colors.border,
    minHeight: 72,
    marginBottom: 16,
    paddingHorizontal: 16,
    paddingVertical: 16,
  } as ViewStyle,
  cardSelected: {
    borderColor: colors.primary,
    backgroundColor: colors.blush,
  } as ViewStyle,
  avatar: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: colors.border,
    alignItems: 'center' as const,
    justifyContent: 'center' as const,
    marginRight: 14,
  } as ViewStyle,
  avatarSelected: {
    backgroundColor: colors.primary,
  } as ViewStyle,
  avatarText: {
    fontSize: 18,
    fontWeight: '700' as const,
    color: colors.secondaryText,
  } as TextStyle,
  cardContent: {
    flex: 1,
  } as ViewStyle,
  barberName: {
    fontSize: 17,
    fontWeight: '600' as const,
    color: colors.text,
    marginBottom: 4,
  } as TextStyle,
  barberBio: {
    fontSize: 14,
    color: colors.secondaryText,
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
    color: '#FFFFFF',
    fontSize: 14,
    fontWeight: '700' as const,
  } as TextStyle,
  loadingContainer: {
    flex: 1,
    justifyContent: 'center' as const,
    alignItems: 'center' as const,
    paddingVertical: 60,
  } as ViewStyle,
  loadingText: {
    fontSize: 14,
    color: colors.secondaryText,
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
  errorContainer: {
    flex: 1,
    justifyContent: 'center' as const,
    alignItems: 'center' as const,
    paddingVertical: 60,
    backgroundColor: colors.errorBg,
    borderRadius: 12,
    paddingHorizontal: 24,
  } as ViewStyle,
  errorTitle: {
    fontSize: 17,
    fontWeight: '700' as const,
    color: colors.errorText,
    marginBottom: 8,
  } as TextStyle,
  errorMessage: {
    fontSize: 14,
    color: colors.text,
    textAlign: 'center' as const,
    lineHeight: 20,
    marginBottom: 16,
  } as TextStyle,
};
