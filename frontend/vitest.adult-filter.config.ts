import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const frontendRoot = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  esbuild: {
    jsx: "automatic",
  },
  resolve: {
    alias: {
      "@": frontendRoot,
    },
  },
  test: {
    environment: "happy-dom",
    include: ["tests/adult-operations-filter.test.tsx"],
  },
});
