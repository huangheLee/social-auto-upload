<template>
  <section class="browser-view">
    <el-button @click="open = !open">{{ open ? '收起登录窗口' : '打开浏览器登录窗口' }}</el-button>
    <div v-if="open">
      <p v-if="frame">请扫描画面里的二维码，或点击画面操作登录页面。</p>
      <p v-else role="status">正在等待服务器浏览器画面…</p>
      <img v-if="frame" :src="frame" alt="当前视频号登录页面" @click="sendClick">
      <div v-if="frame && keyboard" class="login-input">
        <input v-model="text" type="password" autocomplete="off" aria-label="发送到浏览器的文字"
          placeholder="先点击页面输入框，再在这里输入" maxlength="512" @keydown.enter.prevent="sendText" />
        <el-button :disabled="sending || !text" @click="sendText">发送文字</el-button>
        <el-button :disabled="sending" @click="sendInput({ key: 'Backspace' })">退格</el-button>
        <el-button :disabled="sending" @click="sendInput({ key: 'Tab' })">切换输入框</el-button>
        <el-button :disabled="sending" @click="sendInput({ key: 'Enter' })">回车</el-button>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
  </section>
</template>

<script setup>
import { onUnmounted, ref, watch } from 'vue'

const props = defineProps({ endpoint: { type: String, required: true }, keyboard: Boolean })
const open = ref(true)
const frame = ref('')
const error = ref('')
const text = ref('')
const sending = ref(false)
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
  text.value = ''
  if (viewing) poll(generation)
}, { immediate: true })

function sendClick(event) {
  const bounds = event.currentTarget.getBoundingClientRect()
  return sendInput({ x: (event.clientX - bounds.left) / bounds.width,
    y: (event.clientY - bounds.top) / bounds.height })
}

async function sendText() {
  if (text.value && await sendInput({ text: text.value })) text.value = ''
}

async function sendInput(input) {
  if (!route || sending.value || /^\/platform\/?$/.test(route)) return false
  error.value = ''
  sending.value = true
  try {
    const response = await fetch(props.endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-SAU-Web': '1' },
      body: JSON.stringify({ ...input, route }),
    })
    if (response.ok) return true
    const body = await response.json().catch(() => ({}))
    error.value = body.error || '操作未发送，请等待画面刷新'
  } catch {
    error.value = '暂时无法连接服务器浏览器'
  } finally {
    sending.value = false
  }
  return false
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
.login-input { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.login-input input { flex: 1 1 220px; padding: 6px 8px; }
</style>
