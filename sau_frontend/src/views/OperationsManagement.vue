<template>
  <main class="operations" aria-label="运维管理">
    <el-button type="danger" :loading="submitting" :disabled="running" @click="restart">重启容器</el-button>
    <p v-if="status" role="status">{{ status }}</p>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <pre v-if="log" ref="logPanel" aria-label="重启日志">{{ log }}</pre>
  </main>
</template>

<script setup>
import { nextTick, onActivated, onDeactivated, ref } from 'vue'

const endpoint = (import.meta.env.VITE_API_BASE_URL || '') + '/web/operations/restart'
const submitting = ref(false)
const running = ref(false)
const status = ref('')
const error = ref('')
const log = ref('')
const logPanel = ref(null)
let timer
let active = false
let generation = 0

async function request(method = 'GET') {
  const response = await fetch(endpoint, {
    method, headers: { 'X-SAU-Web': '1' }, cache: 'no-store', signal: AbortSignal.timeout(6000),
  })
  if (response.status === 401) {
    window.location.replace('/sign-in')
    return null
  }
  const body = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(body.error || '暂时无法连接服务器')
  return body
}

async function poll(version) {
  try {
    const result = await request()
    if (version !== generation || !result) return
    error.value = ''
    log.value = result.log || ''
    running.value = result.state === 'running'
    status.value = {
      running: '正在更新并重启容器…',
      finished: '更新完成',
      failed: `更新失败（退出码 ${result.code}）`,
    }[result.state] || ''
    await nextTick()
    if (logPanel.value) logPanel.value.scrollTop = logPanel.value.scrollHeight
  } catch (cause) {
    if (version !== generation) return
    if (running.value) status.value = '等待服务器恢复连接…'
    else error.value = cause.message
  } finally {
    if (version === generation && active && running.value) timer = setTimeout(() => poll(version), 1000)
  }
}

async function restart() {
  if (submitting.value || running.value) return
  submitting.value = true
  error.value = ''
  const version = ++generation
  clearTimeout(timer)
  try {
    const result = await request('POST')
    if (!result) return
    log.value = ''
    running.value = true
    status.value = '已提交重启任务…'
    if (active) await poll(generation)
  } catch (cause) {
    if (version === generation) error.value = cause.message
  } finally {
    submitting.value = false
  }
}

onActivated(() => {
  active = true
  if (!submitting.value) poll(++generation)
})
onDeactivated(() => {
  active = false
  generation++
  clearTimeout(timer)
})
</script>

<style scoped>
.operations { max-width: 960px; margin: 0 auto; padding: 20px; background: white; border: 1px solid #e0e7ed; border-radius: 12px; }
.operations p { color: #526174; }
.operations .el-alert { margin-top: 12px; }
.operations pre { max-height: 65vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: #182232; color: #eef3f8; padding: 16px; border-radius: 8px; }
</style>
