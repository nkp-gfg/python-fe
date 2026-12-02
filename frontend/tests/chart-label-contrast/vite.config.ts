import path from "node:path";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const here = path.dirname(fileURLToPath(import.meta.url));
const frontend = path.resolve(here, "../..");

export default defineConfig({
  root: here,
  plugins: [react()],
  resolve: {
    alias: {
      "@": frontend,
      "next/navigation": path.join(here, "shims/next-navigation.tsx"),
      "next/link": path.join(here, "shims/next-link.tsx"),
      "next/dynamic": path.join(here, "shims/next-dynamic.tsx"),
    },
  },
  define: {
    "process.env.NODE_ENV": JSON.stringify("development"),
    "process.env.NEXT_PUBLIC_API_URL": JSON.stringify("http://127.0.0.1:8000"),
  },
  css: {
    postcss: path.join(frontend, "postcss.config.mjs"),
  },
  server: {
    host: "127.0.0.1",
    port: 4178,
    strictPort: true,
    fs: { allow: [frontend] },
  },
});
