import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Ports modifiables pour lancer une seconde instance (démo) à côté de celle de travail.
const port = Number(process.env.SAHIA_FRONT_PORT ?? 5173)
const api = process.env.SAHIA_API_URL ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port,
    strictPort: true,
    proxy: {
      // Le backend FastAPI tourne sur le port 8000.
      '/api': api,
    },
  },
})
