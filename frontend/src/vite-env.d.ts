/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Public address of the API, e.g. https://your-service.onrender.com. Empty in development. */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
