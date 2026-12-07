import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Polling: file events from a Windows folder mounted into Docker do not reach the container.
export default defineConfig({ plugins: [react()], server: { port: 3000, watch: { usePolling: true, interval: 300 } } });
