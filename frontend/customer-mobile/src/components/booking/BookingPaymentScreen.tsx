import { ActivityIndicator, StyleSheet, TouchableOpacity, View } from 'react-native';
import { Text } from '../../ui/Text';
import type { BookingStatusResponse } from '../../api/customerBooking';

export type PaymentScreenState =
  | 'redirecting'
  | 'processing'
  | 'confirmed'
  | 'cancelled'
  | 'expired'
  | 'refund_initiated'
  | 'refund_failed'
  | 'manual_review'
  | 'manual_pending'
  | 'error';

export function BookingPaymentScreen({ state, message, onRetry, reconciliation }: {
  state: PaymentScreenState;
  message?: string;
  onRetry?: () => void;
  reconciliation?: BookingStatusResponse['reconciliation'];
}) {
  const copy: Record<PaymentScreenState, { title: string; body: string }> = {
    redirecting: { title: 'Abriendo el pago seguro', body: 'Te estamos llevando al pago seguro.' },
    processing: { title: 'Procesando el pago', body: 'Regresa a esta app después de pagar. Estamos verificando tu reserva.' },
    confirmed: { title: 'Reserva confirmada', body: 'Tu cita está confirmada.' },
    cancelled: { title: 'Pago cancelado', body: 'Tu reserva no fue confirmada.' },
    expired: { title: 'La reserva temporal expiró', body: 'El tiempo para pagar esta reserva terminó.' },
    refund_initiated: { title: 'Reembolso iniciado', body: 'El pago llegó después de vencer la reserva temporal. Iniciamos un reembolso.' },
    refund_failed: { title: 'El reembolso requiere atención', body: 'El pago llegó después de vencer la reserva temporal, pero el reembolso automático requiere atención.' },
    manual_review: { title: 'Pago en revisión', body: 'El pago llegó después de vencer la reserva temporal y el salón lo está revisando.' },
    manual_pending: { title: 'Solicitud recibida', body: 'Tu reserva quedó registrada. El salón confirmará tu cita y el pago presencial.' },
    error: { title: 'Reserva no disponible', body: message ?? 'No pudimos iniciar la reserva. Inténtalo de nuevo.' },
  };
  const content = copy[state];
  return (
    <View style={styles.screen}>
      {(state === 'redirecting' || state === 'processing') && <ActivityIndicator size="large" color="#B04A66" />}
      <Text style={styles.title}>{content.title}</Text>
      <Text style={styles.body}>{content.body}</Text>
      {reconciliation && (
        <Text style={styles.body}>Estado de conciliación: {reconciliation.status}</Text>
      )}
      {state === 'error' && onRetry && (
        <TouchableOpacity accessibilityRole="button" accessibilityLabel="Intentar de nuevo" onPress={onRetry} style={styles.button}>
          <Text style={styles.buttonText}>Intentar de nuevo</Text>
        </TouchableOpacity>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: '#FFF8F6', alignItems: 'center', justifyContent: 'center', padding: 28 },
  title: { color: '#2B1E23', fontSize: 26, fontWeight: '700', marginTop: 18, textAlign: 'center' },
  body: { color: '#6E5B62', fontSize: 16, lineHeight: 24, marginTop: 12, textAlign: 'center' },
  button: { backgroundColor: '#B04A66', borderRadius: 12, marginTop: 24, paddingHorizontal: 28, paddingVertical: 14 },
  buttonText: { color: '#FFFFFF', fontSize: 16, fontWeight: '700' },
});
