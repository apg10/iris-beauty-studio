/**
 * BookingStepSlot — Slot selection screen component.
 *
 * Renders available time slots from the availability API response.
 */

import { FlatList, TouchableOpacity, View, TextStyle, ViewStyle } from 'react-native';
import { Text } from '../../ui/Text';
import { formatCustomerTime, isValidIanaTimeZone } from '../../utils/bookingDateTime';

// ─── Types ──────────────────────────────────────────────────────────

export interface BookingSlot {
  start_at: string; // ISO datetime
  end_at: string;   // ISO datetime
  staff_member_id: number;
  staff_display_name?: string;
}

export interface BookingStepSlotProps {
  slots: BookingSlot[];
  selectedStart: string | null;
  timeZone: string | null;
  onSelect: (start: string, end: string) => void;
  loading?: boolean;
  errorMessage?: string;
  emptyMessage?: string;
}

// ─── Slot Card Component ────────────────────────────────────────────

function SlotCard({
  slot,
  selected,
  timeZone,
  onSelect,
}: {
  slot: BookingSlot;
  selected: boolean;
  timeZone: string;
  onSelect: () => void;
}) {
  const slotTime = formatCustomerTime(slot.start_at, timeZone);

  return (
    <TouchableOpacity
      accessibilityRole="button"
      accessibilityState={{ selected }}
      accessibilityLabel={`${slotTime} con ${slot.staff_display_name || 'la técnica disponible'}`}
      onPress={onSelect}
      style={[styles.card, selected && styles.cardSelected]}
    >
      <View style={styles.cardContent}>
        <Text style={styles.slotTime}>{slotTime}</Text>
        {slot.staff_display_name ? (
          <Text style={styles.slotBarber}>{slot.staff_display_name}</Text>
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
      <Text style={styles.loadingText}>Cargando horarios disponibles…</Text>
    </View>
  );
}

// ─── Empty State Component ──────────────────────────────────────────

function EmptySlotList({ message }: { message?: string }) {
  return (
    <View style={styles.emptyState}>
      <Text style={styles.emptyTitle}>No hay horarios disponibles</Text>
      <Text style={styles.emptySubtitle}>{message ?? 'Esta técnica no tiene horarios disponibles para la fecha seleccionada.'}</Text>
    </View>
  );
}

// ─── Error State Component ──────────────────────────────────────────

function ErrorState({ message }: { message: string }) {
  return (
    <View style={styles.errorContainer}>
      <Text style={styles.errorTitle}>No se pudieron cargar los horarios</Text>
      <Text style={styles.errorMessage}>{message}</Text>
    </View>
  );
}

// ─── Component ──────────────────────────────────────────────────────

export function BookingStepSlot({
  slots,
  selectedStart,
  timeZone,
  onSelect,
  loading = false,
  errorMessage,
  emptyMessage,
}: BookingStepSlotProps) {
  return (
    <View style={styles.container}>
      <Text style={styles.title}>Elige un horario</Text>

      {timeZone == null || timeZone.trim().length === 0 || !isValidIanaTimeZone(timeZone) ? (
        <View style={styles.timeZoneGuard}>
          <Text style={styles.timeZoneGuardText}>
            {timeZone == null || timeZone.trim().length === 0
              ? 'Elige una sede antes de consultar los horarios disponibles.'
              : 'Se necesita una zona horaria válida para consultar los horarios disponibles.'}
          </Text>
        </View>
      ) : loading ? (
        <LoadingState />
      ) : errorMessage ? (
        <ErrorState message={errorMessage} />
      ) : slots.length === 0 ? (
        <EmptySlotList message={emptyMessage} />
      ) : (
        <FlatList
          data={slots}
          numColumns={2}
          keyExtractor={(slot) => `${slot.start_at}-${slot.staff_member_id}`}
          renderItem={({ item: slot }) => (
            <SlotCard
              slot={slot}
              selected={selectedStart === slot.start_at}
              timeZone={timeZone}
              onSelect={() => onSelect(slot.start_at, slot.end_at)}
            />
          )}
          style={styles.slotGrid}
          columnWrapperStyle={styles.slotRow}
          contentContainerStyle={styles.slotGridContent}
        />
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
    color: '#2B1E23',
    lineHeight: 36,
    marginBottom: 20,
  } as TextStyle,
  slotGrid: {
    flex: 1,
  } as ViewStyle,
  slotRow: {
    gap: 8,
  } as ViewStyle,
  slotGridContent: {
    paddingBottom: 8,
  } as ViewStyle,
  card: {
    width: '48%', // Two columns
    flexDirection: 'row' as const,
    alignItems: 'center' as const,
    backgroundColor: '#FFFFFF',
    borderRadius: 16,
    borderWidth: 1.5,
    borderColor: '#F0DDE0',
    minHeight: 48,
    marginBottom: 8,
    paddingHorizontal: 12,
    paddingVertical: 10,
  } as ViewStyle,
  cardSelected: {
    borderColor: '#B04A66',
    backgroundColor: '#FCE8EC',
  } as ViewStyle,
  cardContent: {
    flex: 1,
  } as ViewStyle,
  slotTime: {
    fontSize: 15,
    fontWeight: '600' as const,
    color: '#2B1E23',
  } as TextStyle,
  slotBarber: {
    fontSize: 12,
    color: '#6E5B62',
    marginTop: 2,
  } as TextStyle,
  checkCircle: {
    width: 24,
    height: 24,
    borderRadius: 12,
    borderWidth: 2,
    borderColor: '#F0DDE0',
    alignItems: 'center' as const,
    justifyContent: 'center' as const,
    marginLeft: 8,
  } as ViewStyle,
  checkCircleSelected: {
    borderColor: '#B04A66',
    backgroundColor: '#B04A66',
  } as ViewStyle,
  checkIcon: {
    color: '#FFFFFF',
    fontSize: 12,
    fontWeight: '700' as const,
  } as TextStyle,
  loadingContainer: {
    flex: 1,
    justifyContent: 'center' as const,
    alignItems: 'center' as const,
    paddingVertical: 60,
  } as ViewStyle,
  timeZoneGuard: {
    flex: 1,
    justifyContent: 'center' as const,
    alignItems: 'center' as const,
    paddingVertical: 60,
    paddingHorizontal: 24,
  } as ViewStyle,
  timeZoneGuardText: {
    fontSize: 14,
    color: '#6E5B62',
    textAlign: 'center' as const,
    lineHeight: 20,
  } as TextStyle,
  loadingText: {
    fontSize: 14,
    color: '#6E5B62',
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
    color: '#2B1E23',
    marginBottom: 8,
  } as TextStyle,
  emptySubtitle: {
    fontSize: 14,
    color: '#6E5B62',
    textAlign: 'center' as const,
    lineHeight: 20,
  } as TextStyle,
  errorContainer: {
    flex: 1,
    justifyContent: 'center' as const,
    alignItems: 'center' as const,
    paddingVertical: 60,
    backgroundColor: '#FDECEA',
    borderRadius: 12,
    paddingHorizontal: 24,
  } as ViewStyle,
  errorTitle: {
    fontSize: 17,
    fontWeight: '700' as const,
    color: '#C0392B',
    marginBottom: 8,
  } as TextStyle,
  errorMessage: {
    fontSize: 14,
    color: '#2B1E23',
    textAlign: 'center' as const,
    lineHeight: 20,
    marginBottom: 16,
  } as TextStyle,
};
