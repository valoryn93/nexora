import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "dist",
    sourcemap: false,
    // Keine Inline-Skripte, damit die strikte CSP (script-src 'self') greift.
    modulePreload: { polyfill: false },
  },
  server: {
    // Entwicklung: API-Aufrufe an das lokal laufende Backend weiterreichen.
    proxy: { "/api": "http://127.0.0.1:8100" },
  },
  test: {
    environment: "jsdom",
    // HTTPS-Ursprung, damit jsdom __Host--Cookies (nur Secure) zulässt.
    environmentOptions: { jsdom: { url: "https://localhost/" } },
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
  },
});
