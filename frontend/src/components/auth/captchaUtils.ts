export const turnstileSiteKey = () => (import.meta.env.VITE_TURNSTILE_SITE_KEY || '').trim();

export const isCaptchaEnabled = () =>
  Boolean(turnstileSiteKey() || import.meta.env.VITE_CAPTCHA_REQUIRED === 'true');

export const captchaMissing = (token?: string) => isCaptchaEnabled() && !token;

export const challengeError = {
  ok: false as const,
  error: 'Complete the verification challenge and try again.',
};
