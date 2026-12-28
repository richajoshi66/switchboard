import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  build: { assetsInlineLimit: 0 },
  // The results page shows the committed measurements themselves, not a copy.
  server: { fs: { allow: ["..", "."] } },
  test: {
    environment: "jsdom",
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/main.tsx", "src/line.ts"],
      thresholds: { statements: 85, branches: 80, functions: 85, lines: 85 },
    },
  },
});
