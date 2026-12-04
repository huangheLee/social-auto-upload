<template>
  <main class="operations" aria-label="运维管理">
    <el-button type="danger" :loading="submitting === 'restart'" :disabled="running || !!submitting"
      @click="startOperation('restart')">重启容器</el-button>
    <el-button type="danger" plain :loading="submitting === 'stop-browsers'" :disabled="running || !!submitting"
      @click="confirmBrowserCleanup">清理所有浏览器</el-button>
    <p v-if="status" role="status">{{ status }}</p>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <div v-if="log" class="log-toolbar"><CopyLogButton :text="log" /></div>
    <pre v-if="log" ref="logPanel" aria-label="运维日志">{{ log }}</pre>
  </main>
</template>

<script setup>
import CopyLogButton from '../components/CopyLogButton.vue'
import { nextTick, onActivated, onDeactivated, ref } from 'vue'
import { ElMessageBox } from 'element-plus'

const endpoint = (import.meta.env.VITE_API_BASE_URL || '') + '/web/operations/'
const submitting = ref('')
const running = ref(false)
const status = ref('')
const error = ref('')
const log = ref('')
const logPanel = ref(null)
let timer
let active = false
let generation = 0

async function request(method = 'GET', operation = 'restart') {
  const response = await fetch(endpoint + operation, {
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
    const cleanup = result.operation === 'stop-browsers'
    status.value = {
      running: cleanup ? '正在清理浏览器…' : '正在更新并重启容器…',
      finished: cleanup ? '浏览器清理完成' : '更新完成',
      failed: `${cleanup ? '浏览器清理失败' : '更新失败'}（退出码 ${result.code}）`,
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

async function confirmBrowserCleanup() {
  try {
    await ElMessageBox.confirm('清理浏览器会中断正在进行的浏览器任务。确定继续？', '清理所有浏览器', {
      confirmButtonText: '清理', cancelButtonText: '取消', type: 'warning',
    })
  } catch {
    return
  }
  await startOperation('stop-browsers')
}

async function startOperation(operation) {
  if (submitting.value || running.value) return
  submitting.value = operation
  error.value = ''
  const version = ++generation
  clearTimeout(timer)
  try {
    const result = await request('POST', operation)
    if (!result) return
    log.value = ''
    running.value = true
    status.value = result.operation === 'stop-browsers' ? '已提交浏览器清理任务…' : '已提交重启任务…'
    if (active) await poll(generation)
  } catch (cause) {
    if (version === generation) error.value = cause.message
  } finally {
    submitting.value = ''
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
.log-toolbar { display: flex; justify-content: flex-end; align-items: center; gap: 8px; }
.operations { max-width: 960px; margin: 0 auto; padding: 20px; background: white; border: 1px solid #e0e7ed; border-radius: 12px; }
.operations p { color: #526174; }
.operations .el-alert { margin-top: 12px; }
.operations pre { max-height: 65vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: #182232; color: #eef3f8; padding: 16px; border-radius: 8px; }
</style>
