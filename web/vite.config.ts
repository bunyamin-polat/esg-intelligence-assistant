import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The API runs on :8000 (`make api`); in development Vite forwards /api to it, so the app and
// the API share one origin as they do in the Docker image.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://localhost:8000' } },
  test: { environment: 'jsdom', setupFiles: './src/test/setup.ts' },
})
