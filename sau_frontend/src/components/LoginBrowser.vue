<template>
  <section class="browser-view">
    <el-button @click="open = !open">{{ open ? '收起登录窗口' : '打开浏览器登录窗口' }}</el-button>
    <div v-if="open">
      <p v-if="frame">请用微信扫画面里的二维码。页面需要选择账号或确认时，可直接点击画面。</p>
      <p v-else role="status">正在等待服务器浏览器画面…</p>
      <img v-if="frame" :src="frame" alt="当前视频号登录页面" @click="sendClick">
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
  </section>
</template>

<script setup>
import { onUnmounted, ref, watch } from 'vue'

const props = defineProps({ endpoint: { type: String, required: true } })
const open = ref(true)
const frame = ref('')
const error = ref('')
let route = ''
let timer
let generation = 0

function clearFrame() {
  if (frame.value) URL.revokeObjectURL(frame.value)
  frame.value = ''
}

async function poll(version) {
  try {
    const response = await fetch(props.endpoint, { cache: 'no-store', signal: AbortSignal.timeout(6000) })
    if (response.status === 200) {
      const blob = await response.blob()
      if (version !== generation) return
      clearFrame()
      frame.value = URL.createObjectURL(blob)
      route = response.headers.get('X-SAU-Browser-Route') || ''
    } else if (version === generation) {
      clearFrame()
    }
  } catch {
    if (version === generation) clearFrame()
  } finally {
    if (version === generation) timer = setTimeout(() => poll(version), 1500)
  }
}

watch(open, viewing => {
  generation++
  clearTimeout(timer)
  clearFrame()
  error.value = ''
  if (viewing) poll(generation)
}, { immediate: true })

async function sendClick(event) {
  if (!route || /^\/platform\/?$/.test(route)) return
  const bounds = event.currentTarget.getBoundingClientRect()
  error.value = ''
  try {
    const response = await fetch(props.endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-SAU-Web': '1' },
      body: JSON.stringify({ x: (event.clientX - bounds.left) / bounds.width,
        y: (event.clientY - bounds.top) / bounds.height, route }),
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      error.value = body.error || '点击未发送，请等待画面刷新'
    }
  } catch {
    error.value = '暂时无法连接服务器浏览器'
  }
}

onUnmounted(() => {
  generation++
  clearTimeout(timer)
  clearFrame()
})
</script>

<style scoped>
.browser-view { margin: 14px 0; }
.browser-view p { color: #526477; font-size: 14px; }
.browser-view img { display: block; width: 100%; height: auto; cursor: pointer; border: 1px solid #dfe7f0; border-radius: 8px; }
</style>
