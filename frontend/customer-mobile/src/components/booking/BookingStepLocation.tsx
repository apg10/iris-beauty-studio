/**
 * BookingStepLocation — Location selection screen component.
 *
 * Renders a list of available locations with selection support.
 */

import { TouchableOpacity, View } from 'react-native';
import { Text } from '../../ui/Text';
import type { CatalogLocation } from '../../api/customerCatalog';
import { isValidIanaTimeZone } from '../../utils/bookingDateTime';

// ─── Types ──────────────────────────────────────────────────────────

export interface BookingStepLocationProps {
  locations: CatalogLocation[];
  selectedId: number | null;
  onSelect: (id: number) => void;
}

function locationTimeLabel(timezone: unknown) {
  if (typeof timezone !== 'string' || !isValidIanaTimeZone(timezone)) {
    return 'Zona horaria no disponible';
  }

  const place = timezone.split('/').at(-1)?.replaceAll('_', ' ').trim();

  return place ? `Hora local · ${place}` : 'Zona horaria no disponible';
}

// ─── Location Card Component ────────────────────────────────────────

function LocationCard({
  location,
  selected,
  onSelect,
}: {
  location: CatalogLocation;
  selected: boolean;
  onSelect: (id: number) => void;
}) {
  const friendlyTimeLabel = locationTimeLabel(location.timezone);
  const validTimezone = isValidIanaTimeZone(location.timezone);

  return (
    <TouchableOpacity
      accessibilityRole="button"
      accessibilityState={{ selected, disabled: !validTimezone }}
      accessibilityLabel={`Seleccionar sede ${location.name} — ${friendlyTimeLabel}`}
      disabled={!validTimezone}
      onPress={() => {
        if (validTimezone) onSelect(location.id);
      }}
      style={[styles.card, selected && styles.cardSelected]}
    >
      {/* Location icon */}
      <View style={[styles.iconCircle, selected && styles.iconCircleSelected]}>
        <Text style={styles.iconText}>📍</Text>
      </View>

      <View style={styles.cardContent}>
        <Text style={styles.locationName}>{location.name}</Text>
        <Text style={styles.locationTimezone}>{friendlyTimeLabel}</Text>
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

// ─── Component ──────────────────────────────────────────────────────

export function BookingStepLocation({
  locations,
  selectedId,
  onSelect,
}: BookingStepLocationProps) {
  return (
    <View style={styles.container}>
      <Text style={styles.title}>Elige una sede</Text>

      {locations.map((location) => (
        <LocationCard
          key={location.id}
          location={location}
          selected={selectedId === location.id}
          onSelect={() => onSelect(location.id)}
        />
      ))}
    </View>
  );
}

// ─── Styles ─────────────────────────────────────────────────────────

import { ViewStyle, TextStyle } from 'react-native';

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
  card: {
    flexDirection: 'row' as const,
    alignItems: 'center' as const,
    backgroundColor: '#FFFFFF',
    borderRadius: 20,
    borderWidth: 1.5,
    borderColor: '#F0DDE0',
    minHeight: 72,
    marginBottom: 16,
    paddingHorizontal: 16,
    paddingVertical: 16,
  } as ViewStyle,
  cardSelected: {
    borderColor: '#B04A66',
    backgroundColor: '#FCE8EC',
  } as ViewStyle,
  iconCircle: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: '#F0DDE0',
    alignItems: 'center' as const,
    justifyContent: 'center' as const,
    marginRight: 14,
  } as ViewStyle,
  iconCircleSelected: {
    backgroundColor: '#B04A66',
  } as ViewStyle,
  iconText: {
    fontSize: 20,
  } as TextStyle,
  cardContent: {
    flex: 1,
  } as ViewStyle,
  locationName: {
    fontSize: 17,
    fontWeight: '600' as const,
    color: '#2B1E23',
    marginBottom: 4,
  } as TextStyle,
  locationTimezone: {
    fontSize: 14,
    color: '#6E5B62',
  } as TextStyle,
  checkCircle: {
    width: 28,
    height: 28,
    borderRadius: 14,
    borderWidth: 2,
    borderColor: '#F0DDE0',
    alignItems: 'center' as const,
    justifyContent: 'center' as const,
    marginLeft: 12,
  } as ViewStyle,
  checkCircleSelected: {
    borderColor: '#B04A66',
    backgroundColor: '#B04A66',
  } as ViewStyle,
  checkIcon: {
    color: '#FFFFFF',
    fontSize: 14,
    fontWeight: '700' as const,
  } as TextStyle,
};
