import path from "node:path"
import { fileURLToPath } from "node:url"

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..")

export default {
  resolve: {
    alias: {
      "@": frontendRoot,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: [path.join(frontendRoot, "components/dashboard/light-theme-chart-labels.setup.ts")],
    include: [
      "components/dashboard/light-theme-chart-labels.test.tsx",
      "components/dashboard/analytics-light-theme-labels.test.tsx",
    ],
  },
}
