import { defineConfig } from 'vite';
import { resolve } from 'path';

export default defineConfig({
  root: '.',
  plugins: [
    {
      name: 'clean-urls-rewrite',
      configureServer(server) {
        server.middlewares.use((req, _res, next) => {
          if (req.url === '/wrapped2026' || req.url === '/wrapped2026/') {
            req.url = '/wrapped2026.html';
          } else if (req.url === '/permisosdeobra' || req.url === '/permisosdeobra/') {
            req.url = '/permisosdeobra.html';
          }
          next();
        });
      }
    }
  ],
  server: {
    port: 3000,
    open: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false
      }
    }
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: resolve(__dirname, 'index.html'),
        permisosdeobra: resolve(__dirname, 'permisosdeobra.html'),
        wrapped2026: resolve(__dirname, 'wrapped2026.html')
      }
    }
  }
});

