import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import pkg from "./package.json" with { type: "json" };

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Programmversion für die Fußzeile (aus package.json, gleich der Release-Version)
  define: { __APP_VERSION__: JSON.stringify(pkg.version) },
  build: {
    outDir: "dist",
    sourcemap: false,
    // Keine Inline-Skripte, damit die strikte CSP (script-src 'self') greift.
    modulePreload: { polyfill: false },
  },
  server: {
    // Entwicklung: API-Aufrufe an das lokal laufende Backend weiterreichen.
    // Host unverändert lassen: die API prüft, ob Origin und Host zusammenpassen.
    proxy: { "/api": { target: "http://127.0.0.1:8100", changeOrigin: false } },
  },
  test: {
    environment: "jsdom",
    // HTTPS-Ursprung, damit jsdom __Host--Cookies (nur Secure) zulässt.
    environmentOptions: { jsdom: { url: "https://localhost/" } },
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    testTimeout: 30000,
  },
});
