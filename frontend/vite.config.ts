import process from "node:process";
import { defineConfig } from "vite";

const apiPort = process.env.PAYRECOVER_API_PORT ?? "8000";

export default defineConfig({
  server: {
    port: Number(process.env.PAYRECOVER_FRONTEND_PORT ?? "5173"),
    strictPort: true,
    proxy: { "/api": `http://127.0.0.1:${apiPort}` },
  },
});
