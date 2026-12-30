import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api/control": { target: "http://localhost:8084", rewrite: (path) => path.replace("/api/control", "") },
      "/api/search": { target: "http://localhost:8083", rewrite: (path) => path.replace("/api/search", "") },
    },
  },
  test: { environment: "jsdom" },
});
