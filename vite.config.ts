/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The Python package owns the repo-root `app/` directory, so the web UI lives in web/.
export default defineConfig({
  root: "web",
  plugins: [react()],
  build: { outDir: "../dist", emptyOutDir: true },
  server: {
    // Local dev: `uvicorn api.index:app --port 8000` serves the API that Vercel runs as a function.
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: { root: ".", include: ["web/src/**/*.test.ts"], environment: "node" },
});
