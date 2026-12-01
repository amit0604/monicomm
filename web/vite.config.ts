/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    // In dev, forward API calls to the local api service
    proxy: { "/api": "http://localhost:8000" },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: true,
    // The first test in a file also pays for loading its modules, which takes several seconds on
    // slower Windows machines while all files start at once. No assertion depends on this limit.
    testTimeout: 15_000,
  },
});
