import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'path'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'

export default defineConfig({
  plugins: [
    vue(),
    AutoImport({
      resolvers: [ElementPlusResolver()],
      imports: ['vue', 'vue-router', 'pinia'],
      dts: 'src/auto-imports.d.ts',
    }),
    Components({
      resolvers: [ElementPlusResolver()],
      dts: 'src/components.d.ts',
    }),
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  server: {
    host: '0.0.0.0',
    port: 3000,
    // Docker 绑定挂载（Windows 主机 -> 容器）下 inotify 不可靠，
    // 改为轮询以便热更新能捕获宿主机上的文件改动。
    watch: {
      usePolling: true,
      interval: 1000,
    },
    proxy: {
      '/cluster-health': {
        target: process.env.CLUSTER_URL || 'http://127.0.0.1:8000',
        rewrite: () => '/api/v1/system/health',
      },
      '/api': {
        // 控制面后端由 8000 迁移到 8010（契约第 1 节）。
        // 本机 Vite 使用 localhost；Docker Compose 通过 BACKEND_URL 覆盖为 backend:8010。
        target: process.env.BACKEND_URL || 'http://localhost:8010',
        changeOrigin: true,
      },
      '/ws': {
        target: process.env.WS_URL || 'ws://localhost:8010',
        ws: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1500,
  },
})
