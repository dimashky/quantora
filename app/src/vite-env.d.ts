/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Dev-web harness only: JSON `{baseUrl, wsUrl, token}` for a locally started engine. */
  readonly VITE_QUANTORA_DEV_CONNECTION?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
