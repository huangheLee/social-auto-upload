import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'
import { request as httpRequest } from 'node:http'

const publicHost = 'video.zijing.org.cn'
const backendOrigin = 'http://127.0.0.1:5409'

function webAccessGuard() {
  function protect(server) {
    server.middlewares.use((incoming, response, next) => {
      const pathname = incoming.url?.split('?')[0]
      if (pathname === '/sign-in' || pathname === '/sign-out') {
        next()
        return
      }
      const headers = {}
      for (const name of ['host', 'cookie', 'x-forwarded-proto', 'origin', 'sec-fetch-site']) {
        if (incoming.headers[name]) headers[name] = incoming.headers[name]
      }
      const check = httpRequest(backendOrigin + '/web/access', { headers }, upstream => {
        if (upstream.statusCode === 204) {
          upstream.resume()
          next()
          return
        }
        if (upstream.statusCode === 401 && pathname === '/') {
          upstream.resume()
          response.writeHead(302, { Location: '/sign-in', 'Cache-Control': 'no-store' })
          response.end()
          return
        }
        response.statusCode = upstream.statusCode || 503
        for (const name of ['content-type', 'cache-control']) {
          if (upstream.headers[name]) response.setHeader(name, upstream.headers[name])
        }
        upstream.pipe(response)
      })
      check.setTimeout(5000, () => check.destroy())
      check.on('error', () => {
        if (!response.headersSent) {
          response.statusCode = 503
          response.setHeader('Content-Type', 'text/plain; charset=utf-8')
          response.setHeader('Cache-Control', 'no-store')
          response.end('Web 登录服务暂不可用')
        }
      })
      check.end()
    })
  }

  return { name: 'sau-web-access', configureServer: protect, configurePreviewServer: protect }
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [webAccessGuard(), vue()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  css: {
    preprocessorOptions: {
      scss: {
        // 移除自动导入，改用@use语法
      }
    }
  },
  server: {
    port: 5173,
    open: false,
    allowedHosts: [publicHost],
    proxy: {
      '^/sign-(in|out)(?:\\?|$)': {
        target: backendOrigin,
        changeOrigin: false
      },
      '/api': {
        target: backendOrigin,
        changeOrigin: false,
        configure(proxy) {
          proxy.on('proxyReq', (proxyReq, request) => {
            if (request.headers.host?.split(':')[0] !== publicHost) {
              proxyReq.setHeader('Host', new URL(backendOrigin).host)
            }
          })
        },
        rewrite: (path) => path.replace(/^\/api/, '')
      }
    }
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1600,
    rollupOptions: {
      output: {
        manualChunks: {
          vue: ['vue', 'vue-router', 'pinia'],
          elementPlus: ['element-plus'],
          utils: ['axios']
        }
      }
    }
  }
})
