import { describe, expect, it } from 'vitest';
import { applicationUrl, resolveApiBase } from '../api/destination';

describe('API destination enforcement', () => {
  it.each(['', '/api', 'http://api.example.test', 'https://api.example.test/path', 'https://user:pass@api.example.test'])(
    'rejects invalid production base %s', (base) => expect(() => resolveApiBase(base, true)).toThrow()
  );
  it('preserves the local proxy', () => expect(resolveApiBase('', false)).toBe(''));
  it.each(['//evil.test/api/data', 'https://evil.test/api/data', '/api/../private', '/other'])(
    'rejects an untrusted destination %s', (path) => expect(() => applicationUrl('https://api.example.test', path)).toThrow()
  );
  it('routes requests to the configured API', () =>
    expect(applicationUrl('https://api.example.test', '/api/usage')).toBe('https://api.example.test/api/usage'));
});

describe('Mandatory CAPTCHA configuration', () => {
  it('requires a token when CAPTCHA is mandatory', async () => {
    const { vi } = await import('vitest');
    vi.stubEnv('VITE_CAPTCHA_REQUIRED', 'true');
    const { captchaMissing, isCaptchaEnabled } = await import('../components/auth/captchaUtils');
    expect(isCaptchaEnabled()).toBe(true);
    expect(captchaMissing()).toBe(true);
    expect(captchaMissing('')).toBe(true);
    expect(captchaMissing('challenge-token')).toBe(false);
    vi.unstubAllEnvs();
  });

  it('disables CAPTCHA when neither site key nor required flag is set', async () => {
    const { vi } = await import('vitest');
    vi.stubEnv('VITE_CAPTCHA_REQUIRED', 'false');
    vi.stubEnv('VITE_TURNSTILE_SITE_KEY', '');
    const { captchaMissing, isCaptchaEnabled } = await import('../components/auth/captchaUtils');
    expect(isCaptchaEnabled()).toBe(false);
    expect(captchaMissing()).toBe(false);
    vi.unstubAllEnvs();
  });

  it('requires a token when a site key is configured', async () => {
    const { vi } = await import('vitest');
    vi.stubEnv('VITE_CAPTCHA_REQUIRED', 'false');
    vi.stubEnv('VITE_TURNSTILE_SITE_KEY', '0x4AAAAAA_test_site_key');
    const { captchaMissing, turnstileSiteKey } = await import('../components/auth/captchaUtils');
    expect(turnstileSiteKey()).toBe('0x4AAAAAA_test_site_key');
    expect(captchaMissing()).toBe(true);
    expect(captchaMissing('valid-turnstile-token')).toBe(false);
    vi.unstubAllEnvs();
  });
});
