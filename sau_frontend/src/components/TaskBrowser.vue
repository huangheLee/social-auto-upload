<template>
  <section class="task-browser" aria-label="浏览器画面">
    <div class="task-browser-heading">
      <h3>浏览器画面</h3>
      <strong v-if="adminConfirmation" class="admin-confirmation" role="status">请勿走开，发布需要管理员确认</strong>
      <el-button v-if="endpoint" class="expand-browser" text size="small" :icon="FullScreen" aria-label="放大浏览器画面"
        title="放大浏览器画面" @click="expanded = true" />
    </div>
    <img v-if="frame" :src="frame" alt="任务浏览器当前画面" />
    <p v-else>{{ endpoint ? '等待浏览器画面…' : placeholder }}</p>
    <el-dialog v-model="expanded" title="浏览器画面" width="min(1100px, 94vw)" top="5vh" append-to-body>
      <img v-if="frame" class="expanded-task-frame" :src="frame" alt="放大的任务浏览器画面" />
      <p v-else>{{ endpoint ? '等待浏览器画面…' : placeholder }}</p>
    </el-dialog>
  </section>
</template>

<script setup>
import { onActivated, onDeactivated, ref, watch } from 'vue'
import { FullScreen } from '@element-plus/icons-vue'

const props = defineProps({
  endpoint: String,
  placeholder: { type: String, default: '暂无浏览器画面' },
  adminConfirmation: Boolean,
})
const frame = ref('')
const expanded = ref(false)
const active = ref(true)
onActivated(() => { active.value = true })
onDeactivated(() => { active.value = false })
const refreshIntervalMs = 500

function setFrame(url = '') {
  if (frame.value) URL.revokeObjectURL(frame.value)
  frame.value = url
}

watch(() => active.value ? props.endpoint : undefined, (endpoint, _, onCleanup) => {
  setFrame()
  if (!endpoint) {
    expanded.value = false
    return
  }
  const controller = new AbortController()
  let timer
  async function poll() {
    const started = performance.now()
    try {
      const response = await fetch(endpoint, {
        cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
      })
      const blob = response.status === 200 && response.headers.get('Content-Type')?.startsWith('image/')
        ? await response.blob() : null
      if (!controller.signal.aborted && blob?.size) setFrame(URL.createObjectURL(blob))
    } catch {
      // Keep displaying the last frame while the stream reconnects.
    } finally {
      if (!controller.signal.aborted) {
        timer = setTimeout(poll, Math.max(0, refreshIntervalMs - (performance.now() - started)))
      }
    }
  }
  onCleanup(() => {
    controller.abort()
    clearTimeout(timer)
    setFrame()
  })
  poll()
}, { immediate: true })
</script>

<style scoped>
.task-browser { min-width: 0; padding: 10px; border: 1px solid #dfe7f0; border-radius: 8px; background: #f7f9fc; }
.task-browser-heading { display: grid; grid-template-columns: minmax(65px, 1fr) minmax(0, auto) minmax(65px, 1fr); align-items: center; gap: 8px; min-height: 24px; margin-bottom: 8px; }
.task-browser h3 { margin: 0; font-size: 13px; }
.admin-confirmation { grid-column: 2; color: #b42318; font-size: 14px; font-weight: 700; text-align: center; }
.expand-browser { grid-column: 3; justify-self: end; }
.expanded-task-frame { display: block; width: 100%; max-height: 80vh; object-fit: contain; background: #182433; border-radius: 5px; }
.task-browser img, .task-browser p { display: block; width: 100%; aspect-ratio: 16 / 10; border-radius: 5px; margin: 0; background: #182433; color: #e7f0fc; }
.task-browser img { object-fit: contain; }
.task-browser p { display: grid; place-items: center; font-size: 13px; }
</style>
