import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: false } },
    allowedHosts: ["localhost", "127.0.0.1"],
  },
  test: { include: ["src/**/*.test.ts"] },
});
