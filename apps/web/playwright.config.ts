import { defineConfig, devices } from "@playwright/test";
import path from "node:path";

// Self-contained stack on private ports: mock LLM -> API (real Postgres+pgvector) -> production Next build.
const ROOT = path.resolve(__dirname, "../..");
const API_DIR = path.join(ROOT, "apps/api");
const PY = process.env.PY ?? (process.platform === "win32" ? path.join(API_DIR, ".venv/Scripts/python.exe") : "python");
export const PORTS = { mock: 9100, api: 8789, web: 3199 };

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: true,
  workers: process.env.CI ? 2 : 3,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : [["list"]],
  use: { baseURL: `http://localhost:${PORTS.web}`, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [
    { name: "chromium", testIgnore: /outage\.spec/, use: { ...devices["Desktop Chrome"] } },
    // these flip global state of the shared mock LLM (everything down), so they run alone, after the rest
    { name: "outage", testMatch: /outage\.spec/, dependencies: ["chromium"], use: { ...devices["Desktop Chrome"] } },
  ],
  webServer: [
    {
      command: `"${PY}" -m uvicorn tools.mock_llm.server:app --port ${PORTS.mock} --log-level warning`,
      cwd: ROOT, url: `http://127.0.0.1:${PORTS.mock}/healthz`, reuseExistingServer: !process.env.CI, timeout: 60_000,
    },
    {
      command: `"${PY}" -m app.serve`,
      cwd: API_DIR, url: `http://127.0.0.1:${PORTS.api}/readyz`, reuseExistingServer: !process.env.CI, timeout: 120_000,
      env: {
        PORT: String(PORTS.api), LLM_BASE_URL_OVERRIDE: `http://127.0.0.1:${PORTS.mock}/v1`, TOOL_LATENCY_SCALE: "0.15", RATE_CHAT_PER_MIN: "0", RATE_SESSION_PER_MIN: "0", DAILY_TURN_BUDGET: "0",
        ALLOWED_ORIGINS: `http://localhost:${PORTS.web}`, STREAM_GRACE_S: "1", SESSION_SECRET: "e2e-secret", LOG_LEVEL: "warning",
        DATABASE_URL: process.env.DATABASE_URL ?? "postgresql://postgres:postgres@localhost:5432/support",
      },
    },
    {
      command: `npm run build && npm run start -- -p ${PORTS.web}`,
      cwd: __dirname, url: `http://localhost:${PORTS.web}`, reuseExistingServer: !process.env.CI, timeout: 300_000,
      env: { NEXT_PUBLIC_API_URL: `http://localhost:${PORTS.api}`, NEXT_PUBLIC_BOOT_MAX_WAIT_MS: "12000" },
    },
  ],
});
