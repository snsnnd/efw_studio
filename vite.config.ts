import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { efwBridge } from './tools/bridge.mjs';

export default defineConfig({
  plugins: [react(), efwBridge()],
  // Electron 打包后用 loadFile 加载 dist/，相对路径必需。
  base: './',
  // 预先发现懒加载的编辑器依赖，避免首次打开源码时 Vite 触发整页重载。
  optimizeDeps: {
    include: [
      '@monaco-editor/react',
      'monaco-editor/esm/vs/editor/editor.api',
      'monaco-editor/esm/vs/basic-languages/cpp/cpp.js',
    ],
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    // 项目放在 Windows 挂载盘（/mnt/d）上时 inotify 收不到事件，热更新会静默失效；
    // 用轮询兜底，但必须排除大目录，否则每轮 stat 上万个 node_modules 文件拖垮磁盘。
    watch: {
      usePolling: true,
      interval: 1200,
      ignored: ['**/node_modules/**', '**/dist/**', '**/.venv/**', '**/__pycache__/**', '**/.git/**'],
    },
  },
  build: { outDir: 'dist', chunkSizeWarningLimit: 4200 },
});
