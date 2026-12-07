/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server's API target; MONICOMM_DEV_API picks another one (no Node types in this project).
const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env;
const devApi = env?.MONICOMM_DEV_API ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    // In dev, forward API calls to the local api service
    proxy: { "/api": devApi },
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
