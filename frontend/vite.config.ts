import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  // In development the browser talks only to this dev server; "/api" is forwarded to the FastAPI backend.
  // That way no CORS setup is needed locally, and it works for http://localhost and http://127.0.0.1.
  const apiTarget = env.VITE_DEV_API_PROXY || 'http://127.0.0.1:8000';
  const proxy = { '/api': { target: apiTarget, changeOrigin: true } };
  return {
    plugins: [react()],
    server: { port: 5173, proxy },
    preview: { port: 4173, proxy },
  };
});
