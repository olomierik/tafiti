import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Self-hosted only. No CDN, no analytics, no external font: governance B3 forbids
// third-party tooling touching this corpus, and a font request leaks every
// annotator's IP address to a third party.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: true,
    // Everything is bundled locally; nothing is fetched at runtime.
    rollupOptions: { output: { manualChunks: undefined } },
  },
});
