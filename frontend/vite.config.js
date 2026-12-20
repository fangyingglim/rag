import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // while developing, the page runs on its own port, so pass its questions on to the API
  server: { proxy: { "/ask": "http://127.0.0.1:8000" } },
});
