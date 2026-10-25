import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In dev, the FastAPI backend runs on :8000 and Vite proxies the API and login to it.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8000", "/login": "http://localhost:8000", "/logout": "http://localhost:8000" },
  },
});
