import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The browser never sees service keys: this dev server (the local "gateway") adds them.
const AI = process.env.AI_SERVICE_URL || 'http://localhost:8080'
const PLATFORM = process.env.MOCK_API_URL || 'http://localhost:8081'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: AI, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, ''),
        headers: { 'X-Concierge-Key': process.env.CONCIERGE_API_KEY || '' },
      },
      '/platform': {
        target: PLATFORM, changeOrigin: true, rewrite: (p) => p.replace(/^\/platform/, ''),
        headers: { 'X-Internal-Key': process.env.MOCK_API_KEY || '' },
      },
    },
  },
})
