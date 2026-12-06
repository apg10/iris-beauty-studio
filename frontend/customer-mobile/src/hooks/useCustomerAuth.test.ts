import { act, renderHook, waitFor } from '@testing-library/react-native';
import {
  consumeCustomerMagicLink,
  probeCustomerSession,
  requestCustomerMagicLink,
} from '../api/customerAuth';
import { useCustomerAuth } from './useCustomerAuth';

jest.mock('../api/customerAuth', () => ({
  consumeCustomerMagicLink: jest.fn(),
  probeCustomerSession: jest.fn(),
  requestCustomerMagicLink: jest.fn(),
}));

const mockConsumeCustomerMagicLink = consumeCustomerMagicLink as jest.MockedFunction<typeof consumeCustomerMagicLink>;
const mockProbeCustomerSession = probeCustomerSession as jest.MockedFunction<typeof probeCustomerSession>;
const mockRequestCustomerMagicLink = requestCustomerMagicLink as jest.MockedFunction<typeof requestCustomerMagicLink>;

function createSessionStorage() {
  const values = new Map<string, string>();
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
    clear: () => values.clear(),
    key: (index: number) => Array.from(values.keys())[index] ?? null,
    get length() {
      return values.size;
    },
  } as Storage;
}

const EXPIRY = '2099-01-01T00:00:00.000Z';
const SESSION_KEY = 'iris-customer-session:https://api.example.test:demo-shop';

describe('useCustomerAuth local browser session controller', () => {
  const originalOrigin = process.env.EXPO_PUBLIC_API_ORIGIN;
  const originalTenant = process.env.EXPO_PUBLIC_TENANT_SLUG;
  let storage: Storage;

  beforeEach(() => {
    process.env.EXPO_PUBLIC_API_ORIGIN = 'https://api.example.test';
    process.env.EXPO_PUBLIC_TENANT_SLUG = 'demo-shop';
    storage = createSessionStorage();
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: storage },
    });
    jest.clearAllMocks();
    mockProbeCustomerSession.mockResolvedValue({
      data: { authenticated: true, expires_at: EXPIRY },
    });
    mockRequestCustomerMagicLink.mockResolvedValue({ data: { status: 'accepted' } });
  });

  afterEach(() => {
    delete (globalThis as { window?: unknown }).window;
  });

  afterAll(() => {
    process.env.EXPO_PUBLIC_API_ORIGIN = originalOrigin;
    process.env.EXPO_PUBLIC_TENANT_SLUG = originalTenant;
  });

  function seedSession(token = 'opaque-session') {
    storage.setItem(SESSION_KEY, JSON.stringify({
      token,
      expiresAt: EXPIRY,
      email: 'demo@example.test',
      origin: 'https://api.example.test',
      tenant: 'demo-shop',
    }));
  }

  it('restores only the session keyed to the current API origin and tenant', async () => {
    seedSession();
    const { result } = await renderHook(() => useCustomerAuth());

    await waitFor(() => expect(result.current.status).toBe('signed_in'));
    expect(result.current.sessionToken).toBe('opaque-session');
    expect(mockProbeCustomerSession).toHaveBeenCalledWith('opaque-session');

    process.env.EXPO_PUBLIC_TENANT_SLUG = 'other-shop';
    const other = await renderHook(() => useCustomerAuth());
    await waitFor(() => expect(other.result.current.status).toBe('signed_out'));
    expect(other.result.current.sessionToken).toBeNull();
    expect(storage.getItem(SESSION_KEY)).toBeTruthy();
  });

  it('keeps a stored session during a transient probe failure', async () => {
    seedSession();
    mockProbeCustomerSession.mockResolvedValue({
      error: { kind: 'NETWORK', message: 'temporary outage' },
    });
    const { result } = await renderHook(() => useCustomerAuth());

    await waitFor(() => expect(result.current.status).toBe('signed_in'));
    expect(result.current.sessionToken).toBe('opaque-session');
    expect(storage.getItem(SESSION_KEY)).toBeTruthy();
    expect(result.current.message).toContain('No pudimos comprobar');
  });

  it('clears the stored session only for a definitive 401', async () => {
    seedSession();
    mockProbeCustomerSession.mockResolvedValue({
      error: { kind: 'HTTP', status: 401, message: 'expired' },
    });
    const { result } = await renderHook(() => useCustomerAuth());

    await waitFor(() => expect(result.current.status).toBe('signed_out'));
    expect(result.current.sessionToken).toBeNull();
    expect(storage.getItem(SESSION_KEY)).toBeNull();
  });

  it('rejects malformed stored sessions instead of probing blank or invalid credentials', async () => {
    storage.setItem(SESSION_KEY, JSON.stringify({
      token: ' ',
      expiresAt: 'not-a-date',
      email: 'demo@example.test',
      origin: 'https://api.example.test',
      tenant: 'demo-shop',
    }));
    const { result } = await renderHook(() => useCustomerAuth());

    await waitFor(() => expect(result.current.status).toBe('signed_out'));
    expect(mockProbeCustomerSession).not.toHaveBeenCalled();
    expect(storage.getItem(SESSION_KEY)).toBeNull();
  });

  it('stores a consumed session without putting the code or token in a URL', async () => {
    mockConsumeCustomerMagicLink.mockResolvedValue({
      data: {
        authenticated: true,
        session_token: 'new-opaque-session',
        expires_at: EXPIRY,
      },
    });
    const { result } = await renderHook(() => useCustomerAuth());

    await waitFor(() => expect(result.current.status).toBe('signed_out'));
    await act(async () => {
      await result.current.requestCode(' Demo@Example.Test ');
    });
    expect(result.current.status).toBe('code_requested');
    await act(async () => {
      await result.current.signInWithCode('one-time-code');
    });

    expect(result.current.status).toBe('signed_in');
    expect(result.current.sessionToken).toBe('new-opaque-session');
    expect(JSON.parse(storage.getItem(SESSION_KEY) as string)).toMatchObject({
      token: 'new-opaque-session',
      email: 'demo@example.test',
    });
    expect(mockConsumeCustomerMagicLink).toHaveBeenCalledWith('one-time-code');
  });
});
