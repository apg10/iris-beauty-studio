/**
 * BookingStepReview — presentational, non-interactive booking summary.
 *
 * Renders a calm review card with labelled rows for service, location,
 * nail technician, date, and time, plus a visually distinct total/price section.
 *
 * The CTA is injected by the flow owner; this component does not calculate
 * prices or decide booking/payment state.
 */

import { StyleSheet, TouchableOpacity, View } from 'react-native';
import { Text } from '../../ui/Text';
import { formatMoney } from '../../utils/currency';

// ─── Iris Beauty Studio Stitch Light Palette (mirrored for standalone use)

const COLORS = {
  bg: '#FFF8F6',          // warm cream background
  surface: '#FFFFFF',     // card surface
  text: '#2B1E23',        // primary text
  secondaryText: '#6E5B62', // row labels
  primary: '#B04A66',      // accent / total line
  mauve: '#8A6B7D',        // supporting accent
  border: '#F0DDE0',      // card border
};

// ─── Props ──────────────────────────────────────────────────────────

export interface BookingStepReviewProps {
  serviceName: string;
  durationMinutes: number;
  price: number;
  currency: string;
  locationName: string;
  staffName: string;
  dateLabel: string;
  timeLabel: string;
  dueNow?: number;
  remaining?: number;
  onBookNow?: () => void;
  isBooking?: boolean;
}

// ─── Component ──────────────────────────────────────────────────────

export function BookingStepReview({
  serviceName,
  durationMinutes,
  price,
  currency,
  locationName,
  staffName,
  dateLabel,
  timeLabel,
  dueNow,
  remaining,
  onBookNow,
  isBooking = false,
}: BookingStepReviewProps) {
  return (
    <View style={styles.screen}>
      {/* Screen title */}
      <Text
        accessibilityLabel="Revisar tu reserva"
        style={styles.title}
      >
        Revisa tu reserva
      </Text>

      {/* Summary card */}
      <View
        accessibilityLabel={`Detalles de la reserva: ${serviceName} en ${locationName} con ${staffName}`}
        style={styles.card}
      >
        {/* Service row */}
        <View style={styles.row}>
          <Text accessibilityLabel="Service name" style={styles.label}>
            Servicio
          </Text>
          <Text accessibilityLabel="Service value" style={styles.value}>
            {serviceName} — {durationMinutes} min
          </Text>
        </View>

        {/* Location row */}
        <View style={styles.row}>
          <Text accessibilityLabel="Location name" style={styles.label}>
            Sede
          </Text>
          <Text accessibilityLabel="Location value" style={styles.value}>
            {locationName}
          </Text>
        </View>

        {/* Nail technician row */}
        <View style={styles.row}>
          <Text accessibilityLabel="Nail technician name" style={styles.label}>
            Técnica
          </Text>
          <Text accessibilityLabel="Nail technician value" style={styles.value}>
            {staffName}
          </Text>
        </View>

        {/* Date row */}
        <View style={styles.row}>
          <Text accessibilityLabel="Date" style={styles.label}>
            Fecha
          </Text>
          <Text accessibilityLabel="Date value" style={styles.value}>
            {dateLabel}
          </Text>
        </View>

        {/* Time row */}
        <View style={styles.row}>
          <Text accessibilityLabel="Time" style={styles.label}>
            Horario
          </Text>
          <Text accessibilityLabel="Time value" style={styles.value}>
            {timeLabel}
          </Text>
        </View>

        {/* Total / price section */}
        <View style={[styles.row, styles.totalRow]}>
          <Text accessibilityLabel="Total price label" style={styles.totalLabel}>
            Total
          </Text>
          <Text
            accessibilityLabel={`Precio total ${formatMoney(price, currency)}`}
            style={styles.totalValue}
          >
            {formatMoney(price, currency)}
          </Text>
        </View>
        {dueNow != null && (
          <View style={styles.row}>
            <Text accessibilityLabel="Pago de hoy" style={styles.label}>Pago de hoy</Text>
            <Text accessibilityLabel={`Pago de hoy ${formatMoney(dueNow, currency)}`} style={styles.value}>
              {formatMoney(dueNow, currency)}
            </Text>
          </View>
        )}
        {remaining != null && (
          <View style={styles.row}>
            <Text accessibilityLabel="Saldo pendiente" style={styles.label}>Saldo pendiente</Text>
            <Text accessibilityLabel={`Saldo pendiente ${formatMoney(remaining, currency)}`} style={styles.value}>
              {formatMoney(remaining, currency)}
            </Text>
          </View>
        )}
        {onBookNow ? (
          <TouchableOpacity
            accessibilityRole="button"
            accessibilityLabel="Reservar ahora"
            disabled={isBooking}
            onPress={onBookNow}
            style={[styles.bookButton, isBooking && styles.bookButtonDisabled]}
          >
            <Text style={styles.bookButtonText}>{isBooking ? 'Preparando reserva…' : 'Reservar ahora'}</Text>
          </TouchableOpacity>
        ) : null}
      </View>
    </View>
  );
}

// ─── Styles ─────────────────────────────────────────────────────────

const styles = StyleSheet.create({
  screen: {
    backgroundColor: COLORS.bg,
    paddingHorizontal: 24,
    paddingTop: 12,
  },
  title: {
    fontSize: 28,
    fontWeight: '700',
    color: COLORS.text,
    lineHeight: 36,
    marginBottom: 24,
  },
  card: {
    backgroundColor: COLORS.surface,
    borderRadius: 24,
    borderWidth: 1,
    borderColor: COLORS.border,
    boxShadow: '0 2px 12px rgba(176, 74, 102, 0.08)',
    paddingHorizontal: 20,
    paddingVertical: 16,
  },
  row: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingVertical: 8,
  },
  label: {
    fontSize: 15,
    fontWeight: '500',
    color: COLORS.secondaryText,
  },
  value: {
    fontSize: 15,
    fontWeight: '600',
    color: COLORS.text,
  },
  totalRow: {
    borderTopWidth: 0.5,
    borderTopColor: COLORS.border,
    marginTop: 8,
    paddingTop: 16,
  },
  totalLabel: {
    fontSize: 17,
    fontWeight: '700',
    color: COLORS.primary,
  },
  totalValue: {
    fontSize: 17,
    fontWeight: '700',
    color: COLORS.primary,
  },
  bookButton: {
    backgroundColor: COLORS.primary,
    borderRadius: 999,
    marginTop: 18,
    paddingVertical: 14,
    alignItems: 'center',
  },
  bookButtonDisabled: { opacity: 0.6 },
  bookButtonText: { color: COLORS.surface, fontSize: 16, fontWeight: '700' },
});
