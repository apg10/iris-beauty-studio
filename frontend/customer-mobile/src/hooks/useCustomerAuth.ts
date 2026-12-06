import { useCallback, useEffect, useRef, useState } from 'react';
import {
  consumeCustomerMagicLink,
  probeCustomerSession,
  requestCustomerMagicLink,
  CustomerAuthError,
} from '../api/customerAuth';

type AuthStatus =
  | 'loading'
  | 'signed_out'
  | 'requesting_code'
  | 'code_requested'
  | 'signing_in'
  | 'signed_in'
  | 'error';

export interface CustomerAuthState {
  status: AuthStatus;
  sessionToken: string | null;
  expiresAt: string | null;
  email: string;
  message: string | null;
}

export interface UseCustomerAuthReturn extends CustomerAuthState {
  requestCode: (email: string) => Promise<void>;
  signInWithCode: (code: string) => Promise<void>;
  signOut: () => void;
}

interface StoredSession {
  token: string;
  expiresAt: string;
  email: string;
  origin: string;
  tenant: string;
}

function storageKey(): string | null {
  const origin = process.env.EXPO_PUBLIC_API_ORIGIN?.trim();
  const tenant = process.env.EXPO_PUBLIC_TENANT_SLUG?.trim();
  if (!origin || !tenant) return null;
  return `iris-customer-session:${origin}:${tenant}`;
}

function browserSessionStorage(): Storage | null {
  if (typeof window === 'undefined') return null;
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

function readStoredSession(): StoredSession | null {
  const key = storageKey();
  const storage = browserSessionStorage();
  if (!key || !storage) return null;
  const currentOrigin = process.env.EXPO_PUBLIC_API_ORIGIN?.trim() ?? '';
  const currentTenant = process.env.EXPO_PUBLIC_TENANT_SLUG?.trim() ?? '';
  try {
    const raw = storage.getItem(key);
    if (!raw) return null;
    const value = JSON.parse(raw) as Partial<StoredSession>;
    if (
      typeof value.token !== 'string' ||
      value.token.trim() === '' ||
      typeof value.expiresAt !== 'string' ||
      typeof value.email !== 'string' ||
      typeof value.origin !== 'string' ||
      typeof value.tenant !== 'string'
    ) {
      storage.removeItem(key);
      return null;
    }
    if (value.origin !== currentOrigin || value.tenant !== currentTenant) {
      storage.removeItem(key);
      return null;
    }
    const expiresAt = Date.parse(value.expiresAt);
    if (!Number.isFinite(expiresAt) || expiresAt <= Date.now()) {
      storage.removeItem(key);
      return null;
    }
    return value as StoredSession;
  } catch {
    storage.removeItem(key);
    return null;
  }
}

function writeStoredSession(session: StoredSession): void {
  const key = storageKey();
  const storage = browserSessionStorage();
  if (!key || !storage) return;
  storage.setItem(key, JSON.stringify(session));
}

function clearStoredSession(): void {
  const key = storageKey();
  const storage = browserSessionStorage();
  if (!key || !storage) return;
  storage.removeItem(key);
}

function errorMessage(error: CustomerAuthError): string {
  return error.message;
}

export function useCustomerAuth(): UseCustomerAuthReturn {
  const [state, setState] = useState<CustomerAuthState>({
    status: 'loading',
    sessionToken: null,
    expiresAt: null,
    email: '',
    message: null,
  });
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    const stored = readStoredSession();
    if (!stored) {
      setState((current) => ({ ...current, status: 'signed_out' }));
      return () => {
        mountedRef.current = false;
      };
    }

    void probeCustomerSession(stored.token).then((result) => {
      if (!mountedRef.current) return;
      if ('error' in result) {
        if (result.error.status === 401) {
          clearStoredSession();
          setState({
            status: 'signed_out',
            sessionToken: null,
            expiresAt: null,
            email: '',
            message: 'Tu sesión expiró. Puedes iniciar sesión nuevamente.',
          });
        } else {
          setState({
            status: 'signed_in',
            sessionToken: stored.token,
            expiresAt: stored.expiresAt,
            email: stored.email,
            message: 'No pudimos comprobar la sesión. Puedes continuar y reintentar.',
          });
        }
        return;
      }
      setState({
        status: 'signed_in',
        sessionToken: stored.token,
        expiresAt: result.data.expires_at,
        email: stored.email,
        message: null,
      });
    });

    return () => {
      mountedRef.current = false;
    };
  }, []);

  const requestCode = useCallback(async (email: string) => {
    const normalizedEmail = email.trim().toLowerCase();
    if (!normalizedEmail) {
      setState((current) => ({
        ...current,
        status: 'error',
        message: 'Escribe tu correo electrónico.',
      }));
      return;
    }
    setState((current) => ({
      ...current,
      status: 'requesting_code',
      email: normalizedEmail,
      message: null,
    }));
    const result = await requestCustomerMagicLink(normalizedEmail);
    if ('error' in result) {
      setState((current) => ({
        ...current,
        status: 'error',
        message: errorMessage(result.error),
      }));
      return;
    }
    setState((current) => ({
      ...current,
      status: 'code_requested',
      message: 'Revisa tu correo e ingresa el código de acceso.',
    }));
  }, []);

  const signInWithCode = useCallback(async (code: string) => {
    const normalizedCode = code.trim();
    if (!normalizedCode) {
      setState((current) => ({
        ...current,
        status: 'error',
        message: 'Escribe el código de acceso.',
      }));
      return;
    }
    setState((current) => ({ ...current, status: 'signing_in', message: null }));
    const result = await consumeCustomerMagicLink(normalizedCode);
    if ('error' in result) {
      setState((current) => ({
        ...current,
        status: 'code_requested',
        message: errorMessage(result.error),
      }));
      return;
    }
    const email = state.email;
    const stored: StoredSession = {
      token: result.data.session_token,
      expiresAt: result.data.expires_at,
      email,
      origin: process.env.EXPO_PUBLIC_API_ORIGIN?.trim() ?? '',
      tenant: process.env.EXPO_PUBLIC_TENANT_SLUG?.trim() ?? '',
    };
    writeStoredSession(stored);
    setState({
      status: 'signed_in',
      sessionToken: result.data.session_token,
      expiresAt: result.data.expires_at,
      email,
      message: 'Sesión iniciada. Tus reservas quedarán asociadas a tu perfil.',
    });
  }, [state.email]);

  const signOut = useCallback(() => {
    clearStoredSession();
    setState({
      status: 'signed_out',
      sessionToken: null,
      expiresAt: null,
      email: '',
      message: 'Sesión cerrada en este navegador.',
    });
  }, []);

  return {
    ...state,
    requestCode,
    signInWithCode,
    signOut,
  };
}
