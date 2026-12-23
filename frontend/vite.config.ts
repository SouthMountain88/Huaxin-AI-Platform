import { defineConfig } from 'vitest/config'
import type { ProxyOptions } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig(({ mode }) => {
  const trial = mode === 'phase5-real'
  const isolated = mode === 'isolated'
  const gateway: ProxyOptions = {
    target: trial ? 'http://127.0.0.1:18581' : 'http://127.0.0.1:18280',
    changeOrigin: false,
    configure(proxy) {
      proxy.on('proxyReq', (out, _req, res) => {
        res.once('close', () => {
          if (!res.writableFinished) out.destroy()
        })
      })
    },
  }
  return {
    plugins: [vue()],
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            framework: ['vue', 'pinia', 'vue-router', 'axios'],
            tables: ['element-plus/es/components/table/index.mjs'],
          },
        },
      },
    },
    server: {
      host: '127.0.0.1',
      port: trial ? 18583 : isolated ? 18283 : 15173,
      strictPort: true,
      proxy: {
        ...(isolated || trial
          ? { '/api/v1/playground/': gateway, '^/api/v1/admin/models/[^/]+/probe$': gateway }
          : {}),
        '/api': {
          target: trial ? 'http://127.0.0.1:18581' : isolated ? 'http://127.0.0.1:18282' : 'http://127.0.0.1:18100',
          changeOrigin: false,
        },
      },
    },
    test: { include: ['tests/unit/**/*.test.ts'] },
  }
})
