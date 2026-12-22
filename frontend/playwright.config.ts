import { defineConfig } from "@playwright/test";
// Requires: backend on :8000 (bootstrapped with AETHER_SEED_PASSWORD) and `npm run build && npm start` on :3000.
export default defineConfig({ testDir: "./e2e", timeout: 60_000, workers: 1, reporter: "list", use: { baseURL: process.env.E2E_BASE_URL || "http://localhost:3000", launchOptions: { executablePath: process.env.CHROMIUM_PATH || undefined, args: ["--no-sandbox"] } } });
