<template>
  <Teleport :to="actionsTarget">
    <el-button size="small" :aria-expanded="open" @click="open = !open">{{ open ? '收起登录窗口' : '打开登录窗口' }}</el-button>
    <el-button size="small" type="danger" plain :disabled="ending" @click="endAuthentication">{{ ending ? '正在结束…' : '结束认证' }}</el-button>
  </Teleport>
  <section v-if="open || endError" class="browser-view">
    <p v-if="endError" role="alert">{{ endError }}</p>
    <div v-if="open">
      <p v-if="browserNotice || !frame" role="status">{{ browserNotice || '正在等待服务器浏览器画面…' }}</p>
      <img v-if="frame" :src="frame" :class="{ 'large-preview': largePreview }"
        alt="当前账号登录页面" @load="markFrameLoaded" @click="sendClick">
      <div v-if="frame && keyboard" class="login-input">
        <input v-model="text" type="password" autocomplete="off" aria-label="发送到浏览器的文字"
          placeholder="先点击页面输入框，再在这里输入" maxlength="512" @keydown.enter.prevent="sendText" />
        <el-button :disabled="sending || !text" @click="sendText">发送文字</el-button>
        <el-button :disabled="sending" @click="sendInput({ key: 'Backspace' })">退格</el-button>
        <el-button :disabled="sending" @click="sendInput({ key: 'Tab' })">切换输入框</el-button>
        <el-button :disabled="sending" @click="sendInput({ key: 'Enter' })">回车</el-button>
      </div>
      <p v-if="inputStatus" role="status">{{ inputStatus }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
  </section>
</template>

<script setup>
import { onUnmounted, ref, watch } from 'vue'

const props = defineProps({
  actionsTarget: { type: String, required: true },
  endpoint: { type: String, required: true },
  cancelEndpoint: { type: String, required: true },
  keyboard: Boolean,
  largePreview: Boolean,
})
const open = ref(true)
const frame = ref('')
const error = ref('')
const text = ref('')
const sending = ref(false)
const inputStatus = ref('')
const browserNotice = ref('')
const ending = ref(false)
const endError = ref('')
let route = ''
let loadedFrame = ''
let timer
let generation = 0
let lastResult
let pendingResult

function clearFrame() {
  if (frame.value) URL.revokeObjectURL(frame.value)
  frame.value = ''
  route = ''
  loadedFrame = ''
}

async function poll(version) {
  try {
    const response = await fetch(props.endpoint, { cache: 'no-store', signal: AbortSignal.timeout(6000) })
    if (version !== generation) return
    const unavailable = response.headers.get('X-SAU-Browser-Unavailable')
    browserNotice.value = {
      'external-page': '浏览器已打开工作台无法显示的页面。若这是实名认证页面，请在抖音 App 或桌面浏览器完成认证后重试。',
      'screen-unavailable': '暂未取得抖音的完整屏幕画面，正在重试。可使用任务记录中的二维码扫码。',
    }[unavailable] || ''
    if (browserNotice.value) {
      route = ''
      inputStatus.value = ''
      pendingResult?.finish(false)
      return
    }
    if (response.status === 200 && response.headers.get('Content-Type')?.startsWith('image/')) {
      route = ''
      const blob = await response.blob()
      if (version !== generation) return
      if (!blob.size) return
      const previous = frame.value
      frame.value = URL.createObjectURL(blob)
      route = response.headers.get('X-SAU-Browser-Route') || ''
      if (previous) URL.revokeObjectURL(previous)
      const receipt = response.headers.get('X-SAU-Browser-Input-Result')
      if (receipt) {
        lastResult = JSON.parse(receipt)
        if (lastResult.id === pendingResult?.id) pendingResult.finish(lastResult.delivered)
      }
    } else {
      route = ''
    }
  } catch {
    if (version === generation) route = ''
  } finally {
    if (version === generation) timer = setTimeout(() => poll(version), 1500)
  }
}

watch(open, viewing => {
  generation++
  clearTimeout(timer)
  clearFrame()
  error.value = ''
  inputStatus.value = ''
  browserNotice.value = ''
  pendingResult?.finish(false)
  text.value = ''
  if (viewing) poll(generation)
}, { immediate: true })

function sendClick(event) {
  if (loadedFrame !== frame.value) return
  const image = event.currentTarget
  const bounds = image.getBoundingClientRect()
  const x = (event.clientX - bounds.left - image.clientLeft) / image.clientWidth
  const y = (event.clientY - bounds.top - image.clientTop) / image.clientHeight
  if (x >= 0 && x <= 1 && y >= 0 && y <= 1) return sendInput({ x, y })
}

function markFrameLoaded(event) {
  loadedFrame = event.currentTarget.currentSrc
}

async function sendText() {
  if (text.value && await sendInput({ text: text.value })) text.value = ''
}

function waitForDelivery(id) {
  if (lastResult?.id === id) return Promise.resolve(lastResult.delivered)
  return new Promise(resolve => {
    const finish = delivered => {
      clearTimeout(timeout)
      pendingResult = undefined
      resolve(delivered)
    }
    const timeout = setTimeout(() => finish(false), 9000)
    pendingResult = { id, finish }
  })
}

async function endAuthentication() {
  if (ending.value) return
  ending.value = true
  endError.value = ''
  try {
    const response = await fetch(props.cancelEndpoint, {
      method: 'POST',
      headers: { 'X-SAU-Web': '1' },
      signal: AbortSignal.timeout(6000),
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.error || '无法结束认证，请重试')
    }
  } catch (cause) {
    endError.value = cause.message || '无法结束认证，请重试'
    ending.value = false
  }
}

async function sendInput(input) {
  if (!route || sending.value || ending.value || /^\/platform\/?$/.test(route)) return false
  error.value = ''
  inputStatus.value = '正在发送操作…'
  sending.value = true
  try {
    const response = await fetch(props.endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-SAU-Web': '1' },
      body: JSON.stringify({ ...input, route }),
      signal: AbortSignal.timeout(6000),
    })
    if (response.ok) {
      const { id } = await response.json()
      const delivered = await waitForDelivery(id)
      inputStatus.value = delivered
        ? (lastResult?.input_mode === 'x11' ? '已通过容器鼠标点击，请查看页面反馈' : '浏览器已执行操作，请查看页面反馈')
        : ''
      if (!delivered && !browserNotice.value) error.value = '浏览器未确认收到操作，请等待画面刷新后重试'
      return delivered
    }
    const body = await response.json().catch(() => ({}))
    error.value = body.error || '操作未发送，请等待画面刷新'
  } catch {
    error.value = '暂时无法连接服务器浏览器'
  } finally {
    sending.value = false
    if (error.value) inputStatus.value = ''
  }
  return false
}

onUnmounted(() => {
  generation++
  clearTimeout(timer)
  pendingResult?.finish(false)
  clearFrame()
})
</script>

<style scoped>
.browser-view { margin: 14px 0; }
.browser-view p { color: #526477; font-size: 14px; }
.browser-view img { display: block; width: auto; height: auto; max-width: 100%; max-height: 72vh; margin-inline: auto; cursor: pointer; border: 1px solid #dfe7f0; border-radius: 8px; }
.browser-view img.large-preview { max-height: 85vh; }
.login-input { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.login-input input { flex: 1 1 220px; padding: 6px 8px; }
</style>
