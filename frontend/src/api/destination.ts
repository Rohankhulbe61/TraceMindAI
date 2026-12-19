export function resolveApiBase(value: string, production: boolean): string {
  const base = value.trim().replace(/\/+$/, '');
  if (!base && !production) return '';
  try {
    const url = new URL(base);
    const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
    if ((url.protocol === 'https:' || (!production && local && url.protocol === 'http:'))
        && url.origin === base) return base;
  } catch {
    // Show a configuration error before requesting an access token.
  }
  throw new Error('Set VITE_API_BASE to the HTTPS origin of the Azure API.');
}

export function applicationUrl(base: string, path: string): string {
  const route = path.startsWith('/') ? path : '/' + path;
  const origin = base || window.location.origin;
  const url = new URL(route, origin);
  if (url.origin !== origin || !url.pathname.startsWith('/api/')) {
    throw new Error('Invalid TraceMind API destination.');
  }
  return base ? url.href : url.pathname + url.search;
}
