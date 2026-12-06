/**
 * BookingStepDate — Date selection screen component.
 *
 * Renders a scrollable week view of dates for booking, using the selected
 * Location IANA timezone (never the device timezone) for all customer-visible
 * date generation and "Today" detection.
 */

import { TouchableOpacity, View, TextStyle, ViewStyle } from 'react-native';
import { Text } from '../../ui/Text';
import {
  calendarDateFromInstant,
  addCalendarDays,
  isValidIanaTimeZone,
} from '../../utils/bookingDateTime';

// ─── Types ──────────────────────────────────────────────────────────

export interface BookingStepDateProps {
  selectedDate: string | null; // YYYY-MM-DD
  onSelect: (date: string) => void;
  timeZone: string | null; // IANA timezone for the selected Location; null means "choose a location first"
}

// ─── Helpers ────────────────────────────────────────────────────────

const DAYS_OF_WEEK = ['Dom', 'Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb'];
const MONTHS_OF_YEAR = [
  'ene', 'feb', 'mar', 'abr', 'may', 'jun',
  'jul', 'ago', 'sep', 'oct', 'nov', 'dic',
];

/**
 * Generate the next 14 calendar dates starting from the given YYYY-MM-DD.
 * Uses only location-authoritative helpers — never device-local date getters.
 */
function generateDateOptions(
  baseCalendarDate: string,
): { dateStr: string; dayName: string; dayNum: number; month: string }[] {
  const options: { dateStr: string; dayName: string; dayNum: number; month: string }[] = [];

  for (let i = 0; i < 14; i++) {
    const dateStr = addCalendarDays(baseCalendarDate, i);

    // Reconstruct a UTC-based Date from the generated YYYY-MM-DD to read day-of-week / day-num.
    const [y, m, d] = dateStr.split('-').map(Number);
    const utcDate = new Date(Date.UTC(y, m - 1, d));

    options.push({
      dateStr,
      dayName: DAYS_OF_WEEK[utcDate.getUTCDay()],
      dayNum: utcDate.getUTCDate(),
      month: MONTHS_OF_YEAR[utcDate.getUTCMonth()],
    });
  }

  return options;
}

// ─── Component ──────────────────────────────────────────────────────

export function BookingStepDate({
  selectedDate,
  onSelect,
  timeZone,
}: BookingStepDateProps) {
  // When timeZone is null, show a clear explanatory state instead of an empty grid.
  if (timeZone == null || timeZone.trim().length === 0 || !isValidIanaTimeZone(timeZone)) {
    return (
      <View style={styles.container}>
        <Text style={styles.title}>Elige una fecha</Text>
        <Text style={styles.guardMessage}>
          {timeZone == null || timeZone.trim().length === 0
            ? 'Elige una sede antes de seleccionar una fecha.'
            : 'Se necesita una zona horaria válida para seleccionar una fecha.'}
        </Text>
      </View>
    );
  }

  // Compute the location calendar date exactly once per render.
  const locationToday = calendarDateFromInstant(new Date(), timeZone);

  return (
    <View style={styles.container}>
      <Text style={styles.title}>Elige una fecha</Text>

      <View style={styles.dateRow}>
        {generateDateOptions(locationToday).map((option) => {
          const isSelected = selectedDate === option.dateStr;
          const isToday = option.dateStr === locationToday;

          return (
            <TouchableOpacity
              key={option.dateStr}
              accessibilityRole="button"
              accessibilityState={{ selected: isSelected }}
              accessibilityLabel={`${option.dayName} ${option.dayNum} de ${option.month}`}
              onPress={() => onSelect(option.dateStr)}
              style={[
                styles.dateCard,
                isSelected && styles.dateCardSelected,
                !isSelected && isToday && styles.dateCardToday,
              ]}
            >
              <Text
                style={[
                  styles.dayName,
                  isSelected && styles.dayNameSelected,
                  !isSelected && isToday && styles.dayNameToday,
                ]}
              >
                {option.dayName}
              </Text>
              <Text
                style={[
                  styles.dayNum,
                  isSelected && styles.dayNumSelected,
                  !isSelected && isToday && styles.dayNumToday,
                ]}
              >
                {option.dayNum}
              </Text>
              {isToday && (
                <Text
                  style={[
                    styles.monthLabel,
                    !isSelected && styles.monthLabelToday,
                    isSelected && styles.monthLabelSelected,
                  ]}
                >
                  Hoy
                </Text>
              )}
            </TouchableOpacity>
          );
        })}
      </View>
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
  dateRow: {
    flexDirection: 'row' as const,
    flexWrap: 'wrap' as const,
    gap: 8,
  } as ViewStyle,
  dateCard: {
    width: 56,
    height: 72,
    borderRadius: 16,
    backgroundColor: '#FFFFFF',
    borderWidth: 1.5,
    borderColor: '#F0DDE0',
    alignItems: 'center' as const,
    justifyContent: 'center' as const,
    marginBottom: 8,
  } as ViewStyle,
  dateCardSelected: {
    borderColor: '#B04A66',
    backgroundColor: '#B04A66',
  } as ViewStyle,
  dateCardToday: {
    borderColor: '#8A6B7D',
  } as ViewStyle,
  dayName: {
    fontSize: 11,
    fontWeight: '500' as const,
    color: '#6E5B62',
    marginBottom: 4,
  } as TextStyle,
  dayNum: {
    fontSize: 20,
    fontWeight: '700' as const,
    color: '#2B1E23',
  } as TextStyle,
  monthLabel: {
    fontSize: 9,
    fontWeight: '600' as const,
    color: '#6E5B62',
    textTransform: 'uppercase' as const,
    marginTop: 2,
  } as TextStyle,
  dayNameSelected: {
    color: '#FFFFFF',
  } as TextStyle,
  dayNumSelected: {
    color: '#FFFFFF',
  } as TextStyle,
  monthLabelSelected: {
    color: '#FFFFFF',
  } as TextStyle,
  dayNameToday: {
    color: '#8A6B7D',
  } as TextStyle,
  dayNumToday: {
    color: '#8A6B7D',
  } as TextStyle,
  monthLabelToday: {
    color: '#8A6B7D',
  } as TextStyle,
  guardMessage: {
    fontSize: 15,
    fontWeight: '500' as const,
    color: '#B7A5AB',
    textAlign: 'center' as const,
    marginTop: 24,
  } as TextStyle,
};
