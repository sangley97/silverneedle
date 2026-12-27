import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "node:path";

// Chỉ nghe trên 127.0.0.1, không mở ra mạng LAN.
const API_TARGET = `http://127.0.0.1:${process.env.SILVERNEEDLE_PORT ?? "8765"}`;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  // /api đi tới API cục bộ (apps/api). Chỉ 127.0.0.1, như API.
  server: { host: "127.0.0.1", port: 5173, strictPort: true, proxy: { "/api": API_TARGET } },
  preview: { host: "127.0.0.1", port: 4173, strictPort: true, proxy: { "/api": API_TARGET } },
});
