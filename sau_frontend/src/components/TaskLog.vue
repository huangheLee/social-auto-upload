<template>
  <div class="task-log">
    <div class="task-log-content" :class="{ 'with-preview': endpoint }">
      <slot />
      <section v-if="endpoint" class="task-browser" aria-label="浏览器画面">
        <h3>浏览器画面</h3>
        <img v-if="frame" :src="frame" alt="任务浏览器当前画面" />
        <p v-else>等待浏览器画面…</p>
      </section>
    </div>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'

const props = defineProps({ endpoint: String })
const frame = ref('')

function setFrame(url = '') {
  if (frame.value) URL.revokeObjectURL(frame.value)
  frame.value = url
}

watch(() => props.endpoint, (endpoint, _, onCleanup) => {
  setFrame()
  if (!endpoint) return
  const controller = new AbortController()
  let timer
  async function poll() {
    try {
      const response = await fetch(endpoint, {
        cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
      })
      const blob = response.status === 200 && response.headers.get('Content-Type')?.startsWith('image/')
        ? await response.blob() : null
      if (!controller.signal.aborted) setFrame(blob ? URL.createObjectURL(blob) : '')
    } catch {
      if (!controller.signal.aborted) setFrame()
    } finally {
      if (!controller.signal.aborted) timer = setTimeout(poll, 1500)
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
.task-log { container-type: inline-size; margin-top: 14px; }
.task-log-content { display: grid; gap: 12px; align-items: start; min-width: 0; }
.task-log-content :slotted(pre) { margin: 0; min-width: 0; }
.task-browser { min-width: 0; padding: 10px; border: 1px solid #dfe7f0; border-radius: 8px; background: #f7f9fc; }
.task-browser h3 { margin: 0 0 8px; font-size: 13px; }
.task-browser img, .task-browser p { display: block; width: 100%; aspect-ratio: 16 / 10; border-radius: 5px; margin: 0; background: #182433; color: #e7f0fc; }
.task-browser img { object-fit: contain; }
.task-browser p { display: grid; place-items: center; font-size: 13px; }
@container (min-width: 560px) {
  .task-log-content.with-preview { grid-template-columns: minmax(0, 1fr) minmax(200px, 34%); }
}
</style>
