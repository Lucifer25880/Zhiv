import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const backend = process.env.ZHIV_API_ORIGIN || 'http://127.0.0.1:8000'
const proxy = Object.fromEntries(['/api', '/docs', '/openapi.json'].map(path => [path, backend]))

export default defineConfig({
  plugins: [vue()],
  server: { port: 5173, strictPort: true, proxy },
  preview: { port: 4173, strictPort: true, proxy },
})
