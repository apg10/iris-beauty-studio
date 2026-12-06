import { useState } from 'react';
import {
  ActivityIndicator,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from 'react-native';
import { UseCustomerAuthReturn } from '../hooks/useCustomerAuth';

interface CustomerAuthPanelProps {
  auth: UseCustomerAuthReturn;
}

export function CustomerAuthPanel({ auth }: CustomerAuthPanelProps) {
  const [email, setEmail] = useState(auth.email);
  const [code, setCode] = useState('');
  const busy = auth.status === 'requesting_code' || auth.status === 'signing_in';

  if (auth.status === 'loading') {
    return (
      <View style={styles.card}>
        <ActivityIndicator color={COLORS.copper} />
        <Text style={styles.muted}>Comprobando tu sesión…</Text>
      </View>
    );
  }

  if (auth.status === 'signed_in') {
    return (
      <View style={styles.card}>
        <Text style={styles.cardTitle}>Sesión iniciada</Text>
        <Text style={styles.cardText}>
          {auth.email || 'Cliente autenticado'}. Tus próximas reservas quedarán asociadas a tu perfil.
        </Text>
        {auth.message ? <Text style={styles.message}>{auth.message}</Text> : null}
        <TouchableOpacity
          accessibilityRole="button"
          accessibilityLabel="Cerrar sesión"
          onPress={auth.signOut}
          style={styles.secondaryButton}
        >
          <Text style={styles.secondaryButtonText}>Cerrar sesión</Text>
        </TouchableOpacity>
      </View>
    );
  }

  const codeRequested = auth.status === 'code_requested' || auth.status === 'signing_in';

  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>Inicia sesión para guardar tus reservas</Text>
      <Text style={styles.cardText}>
        Usaremos un código de un solo uso enviado a tu correo. También puedes reservar como invitado.
      </Text>
      <TextInput
        accessibilityLabel="Correo electrónico"
        autoCapitalize="none"
        autoComplete="email"
        editable={!busy && !codeRequested}
        keyboardType="email-address"
        onChangeText={setEmail}
        placeholder="tu@correo.com"
        style={styles.input}
        value={email}
      />
      {codeRequested ? (
        <>
          <TextInput
            accessibilityLabel="Código de acceso"
            autoCapitalize="none"
            editable={!busy}
            onChangeText={setCode}
            placeholder="Código de acceso"
            style={styles.input}
            value={code}
          />
          <TouchableOpacity
            accessibilityRole="button"
            accessibilityLabel="Confirmar código"
            disabled={busy}
            onPress={() => void auth.signInWithCode(code)}
            style={[styles.primaryButton, busy && styles.disabledButton]}
          >
            <Text style={styles.primaryButtonText}>
              {busy ? 'Validando…' : 'Confirmar código'}
            </Text>
          </TouchableOpacity>
          <TouchableOpacity
            accessibilityRole="button"
            accessibilityLabel="Usar otro correo"
            disabled={busy}
            onPress={() => {
              setCode('');
              setEmail('');
              auth.signOut();
            }}
            style={styles.linkButton}
          >
            <Text style={styles.linkText}>Usar otro correo</Text>
          </TouchableOpacity>
        </>
      ) : (
        <TouchableOpacity
          accessibilityRole="button"
          accessibilityLabel="Enviar código de acceso"
          disabled={busy}
          onPress={() => void auth.requestCode(email)}
          style={[styles.primaryButton, busy && styles.disabledButton]}
        >
          <Text style={styles.primaryButtonText}>
            {busy ? 'Enviando…' : 'Enviar código de acceso'}
          </Text>
        </TouchableOpacity>
      )}
      {auth.message ? <Text style={styles.message}>{auth.message}</Text> : null}
    </View>
  );
}

const COLORS = {
  surface: '#FFFFFF',
  text: '#1C1A17',
  secondaryText: '#57534E',
  copper: '#B8734F',
  border: '#E8E2D8',
  sageLight: '#E8F0E6',
};

const styles = StyleSheet.create({
  card: {
    backgroundColor: COLORS.surface,
    borderColor: COLORS.border,
    borderRadius: 16,
    borderWidth: 1,
    marginTop: 20,
    padding: 20,
  },
  cardTitle: {
    color: COLORS.text,
    fontSize: 18,
    fontWeight: '700',
    marginBottom: 8,
  },
  cardText: {
    color: COLORS.secondaryText,
    fontSize: 14,
    lineHeight: 21,
    marginBottom: 16,
  },
  input: {
    borderColor: COLORS.border,
    borderRadius: 10,
    borderWidth: 1,
    color: COLORS.text,
    fontSize: 16,
    marginBottom: 12,
    paddingHorizontal: 14,
    paddingVertical: 12,
  },
  primaryButton: {
    alignItems: 'center',
    backgroundColor: COLORS.copper,
    borderRadius: 10,
    paddingHorizontal: 16,
    paddingVertical: 13,
  },
  primaryButtonText: {
    color: '#FFFFFF',
    fontSize: 15,
    fontWeight: '700',
  },
  secondaryButton: {
    alignItems: 'center',
    backgroundColor: COLORS.sageLight,
    borderRadius: 10,
    paddingHorizontal: 16,
    paddingVertical: 13,
  },
  secondaryButtonText: {
    color: COLORS.text,
    fontSize: 15,
    fontWeight: '700',
  },
  disabledButton: {
    opacity: 0.55,
  },
  linkButton: {
    alignItems: 'center',
    paddingVertical: 12,
  },
  linkText: {
    color: COLORS.copper,
    fontSize: 14,
    fontWeight: '600',
  },
  message: {
    color: COLORS.secondaryText,
    fontSize: 13,
    lineHeight: 19,
    marginTop: 14,
  },
  muted: {
    color: COLORS.secondaryText,
    fontSize: 14,
    marginTop: 10,
    textAlign: 'center',
  },
});
