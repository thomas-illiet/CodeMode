import { defineConfig, devices } from "@playwright/test";

const demoUrl = process.env.CODEMODE_E2E_URL;
const preview = "http://127.0.0.1:4173";

export default defineConfig({
  testDir: "./tests",
  testMatch: demoUrl ? "**/demo.spec.ts" : ["**/portal.spec.ts", "**/portal-mobile.spec.ts"],
  use: { ...devices["Desktop Chrome"], baseURL: demoUrl || preview },
  webServer: demoUrl ? undefined : {
    command: "npm run build && npm exec vite preview -- --host 127.0.0.1 --port 4173 --strictPort",
    url: preview,
    reuseExistingServer: false,
  },
});
