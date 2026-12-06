import {
  consumeCustomerMagicLink,
  probeCustomerSession,
  requestCustomerMagicLink,
} from './customerAuth';

describe('customer browser authentication transport', () => {
  const originalOrigin = process.env.EXPO_PUBLIC_API_ORIGIN;
  const originalSlug = process.env.EXPO_PUBLIC_TENANT_SLUG;

  beforeEach(() => {
    process.env.EXPO_PUBLIC_API_ORIGIN = 'https://api.example.test';
    process.env.EXPO_PUBLIC_TENANT_SLUG = 'demo-shop';
    globalThis.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'accepted' }),
    }) as unknown as typeof fetch;
  });

  afterAll(() => {
    process.env.EXPO_PUBLIC_API_ORIGIN = originalOrigin;
    process.env.EXPO_PUBLIC_TENANT_SLUG = originalSlug;
  });

  it('requests a magic link without sending credentials', async () => {
    await requestCustomerMagicLink('demo@example.com');
    const [url, init] = (globalThis.fetch as jest.Mock).mock.calls[0];
    expect(url).toBe('https://api.example.test/api/customer/shops/demo-shop/auth/magic-link/');
    expect(init.credentials).toBe('omit');
    expect(JSON.parse(init.body as string)).toEqual({ email: 'demo@example.com' });
  });

  it('consumes a code without putting the code in the URL', async () => {
    await consumeCustomerMagicLink('one-time-code');
    const [url, init] = (globalThis.fetch as jest.Mock).mock.calls[0];
    expect(url).not.toContain('one-time-code');
    expect(init.credentials).toBe('omit');
    expect(JSON.parse(init.body as string)).toEqual({ code: 'one-time-code' });
  });

  it('probes with Bearer authorization and never exposes the token in the URL', async () => {
    await probeCustomerSession('opaque-session');
    const [url, init] = (globalThis.fetch as jest.Mock).mock.calls[0];
    expect(url).not.toContain('opaque-session');
    expect(init.headers.Authorization).toBe('Bearer opaque-session');
    expect(init.credentials).toBe('omit');
  });
});
