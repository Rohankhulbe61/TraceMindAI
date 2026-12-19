import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vitest/config';

import { loadEnv } from 'vite';
import { resolveApiBase } from './src/api/destination.js';

export default defineConfig(({ command, mode }) => {
  if (command === 'build') {
    const env = loadEnv(mode, process.cwd(), 'VITE_');
    resolveApiBase(env.VITE_API_BASE || '', true);
    if (env.VITE_CAPTCHA_REQUIRED === 'true' && !env.VITE_TURNSTILE_SITE_KEY?.trim()) {
      throw new Error('VITE_TURNSTILE_SITE_KEY is required for CAPTCHA.');
    }
  }
  return {
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    globals: true,
  },
  };
});
