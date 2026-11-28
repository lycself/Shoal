import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const api = `http://127.0.0.1:${process.env.SHOAL_API_PORT || "8765"}`;

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api/events": { target: api.replace("http", "ws"), ws: true },
      "/api": { target: api, changeOrigin: false },
      // server mode: OAuth for the CLI and MCP clients, install scripts, CLI packages
      "/oauth": { target: api, changeOrigin: false },
      "/.well-known": { target: api, changeOrigin: false },
      "/install.sh": { target: api, changeOrigin: false },
      "/install.ps1": { target: api, changeOrigin: false },
      "/downloads": { target: api, changeOrigin: false },
    },
  },
  build: { outDir: "dist", chunkSizeWarningLimit: 6000 },
});
