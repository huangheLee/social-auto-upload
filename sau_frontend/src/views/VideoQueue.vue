<template>
  <section class="surface video-queue" aria-labelledby="video-queue-heading">
    <div class="section-heading">
      <div class="publish-account-heading">
        <h2 id="video-queue-heading">发布队列</h2>
        <span v-if="taskCount" class="account-count">{{ taskCount }} 个任务</span>
      </div>
      <el-button v-if="taskCount" text @click="refresh">刷新</el-button>
    </div>
    <el-tabs v-model="kind" aria-label="任务类型">
      <el-tab-pane v-if="canOpenWorkspaceMenu('/publish-video')" :label="`视频（${runningCounts.video}）`" name="video" />
      <el-tab-pane v-if="canOpenWorkspaceMenu('/publish-note')" :label="`图文（${runningCounts.note}）`" name="note" />
    </el-tabs>
    <div v-if="publishingPlatforms.length" class="queue-warning" role="status" tabindex="0">
      <span>本地登录{{ publishingPlatforms.join('、') }}的创作者平台，可能导致批量发布失败。</span>
    </div>
    <p v-if="!taskCount && !loading && !loadError" class="queue-empty">暂无发布任务</p>
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <el-alert v-if="queueError" :title="queueError" type="error" show-icon :closable="false" />
    <article v-for="job in orderedHistory" :key="job.id" class="queue-card"
      :aria-label="job.title || '发布任务'">
      <header class="queue-card-header">
        <h3 class="queue-card-title">{{ job.title || '未填写标题' }}</h3>
        <ul class="queue-card-accounts" aria-label="发布账号">
          <li v-for="target in job.targets?.length ? job.targets : [job]" :key="`${target.platform}/${target.alias || target.account || ''}`">
            <span>{{ platformLabel(target.platform) }}{{ target.alias || target.account ? ` · ${target.alias || target.account}` : '' }}</span>
            <small v-if="job.targets?.length > 1">{{ states[target.state] }}</small>
          </li>
        </ul>
        <time v-if="job.created_at" class="queue-card-time" :datetime="new Date(job.created_at * 1000).toISOString()"
          aria-label="发起时间">{{ formatStartedAt(job.created_at) }}</time>
        <span v-else class="queue-card-time">时间未知</span>
        <div class="queue-card-actions">
          <template v-if="kind === 'video'">
            <el-button v-for="target in job.targets?.filter(item => item.state === 'queued' && item.alias) || []"
              :key="cancelTargetKey(job, target)" type="danger" text size="small"
              :loading="cancelling === cancelTargetKey(job, target)"
              :aria-label="`取消${platformLabel(target.platform)} · ${target.alias}的排队任务`"
              @click="cancelTarget(job, target)">
              {{ job.targets.length > 1 ? `取消 ${platformLabel(target.platform)} · ${target.alias}` : '取消排队' }}
            </el-button>
          </template>
          <el-button v-if="kind === 'note' && ['queued', 'running'].includes(job.state)" size="small" type="danger" plain
            :loading="stopping === job.id || job.stopping" @click="stopNote(job)">强制停止</el-button>
          <CopyLogButton :text="jobDetails[job.id]?.log" />
        </div>
        <div class="queue-card-status">
          <el-button v-if="job.state === 'failed'" type="primary" size="small" text
            :loading="retrying.has(job.id)" :disabled="!job.can_retry"
            :title="job.can_retry ? '重新加入发布队列' : '此任务没有可重试的发布参数'"
            @click="retryJob(job)">重试</el-button>
          <el-tag :type="stateColors[job.state] || 'info'" size="small" effect="light">
            {{ job.stopping ? '正在停止' : states[job.state] }}
          </el-tag>
        </div>
      </header>
      <div class="queue-card-content" :class="{ 'with-browser': ['queued', 'running'].includes(job.state) }">
        <section class="video-job-log" aria-label="发布日志">
          <pre class="job-log">{{ jobDetails[job.id]?.log || '正在读取任务日志…' }}</pre>
          <details v-if="job.author || job.description || job.video_name || job.duration || job.has_video || job.artifacts?.length"
            class="job-materials">
            <summary>作品信息与文件</summary>
            <p v-if="job.author"><strong>作者：</strong>{{ job.author }}</p>
            <p v-if="job.description" class="published-video-description"><strong>介绍：</strong>{{ job.description }}</p>
            <p v-if="job.video_name"><strong>文件：</strong>{{ job.video_name }}</p>
            <p v-if="job.duration"><strong>时长：</strong>{{ formatDuration(job.duration) }}</p>
            <p v-if="job.has_video"><a :href="`${api}/video-batches/${job.id}/video`" target="_blank" rel="noopener noreferrer">打开视频</a></p>
            <p v-for="name in job.artifacts || []" :key="name">
              <a :href="`${api}/jobs/${job.id}/files/${name}`" download>下载任务结果</a>
            </p>
          </details>
        </section>
        <TaskBrowser v-if="['queued', 'running'].includes(job.state)"
          :endpoint="job.state === 'running' ? `${api}/jobs/${job.id}/task-browser` : undefined"
          placeholder="排队中，开始后显示画面" />
      </div>
    </article>
  </section>
</template>

<script setup>
import { computed, onActivated, onDeactivated, reactive, ref, watch } from 'vue'
import axios from 'axios'
import { useRoute, useRouter } from 'vue-router'
import { canOpenWorkspaceMenu } from '../stores/workspaceAccess'
import { ElMessageBox } from 'element-plus'
import CopyLogButton from '../components/CopyLogButton.vue'
import TaskBrowser from '../components/TaskBrowser.vue'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const jobs = ref([])
const labels = ref({})
const jobDetails = reactive({})
const loading = ref(true)
const loadError = ref('')
const queueError = ref('')
const cancelling = ref('')
const stopping = ref('')
const retrying = reactive(new Set())
const route = useRoute()
const router = useRouter()
const menuKind = ref('video')
const kind = computed({
  get: () => {
    if (!canOpenWorkspaceMenu('/publish-video')) return 'note'
    if (!canOpenWorkspaceMenu('/publish-note')) return 'video'
    return explicitKind() || menuKind.value
  },
  set: value => router.replace({ name: 'VideoQueue', query: { ...route.query, kind: value } }),
})
let timer
let refreshing = false
let active = false
let revision = 0
let chooseMenuKind = false

function explicitKind() {
  return ['video', 'note'].includes(route.query.kind) ? route.query.kind : undefined
}

const states = { queued: '排队中', running: '运行中', finished: '命令完成', failed: '失败', cancelled: '已取消' }
const stateColors = { queued: 'info', running: 'warning', finished: 'success', failed: 'danger', cancelled: 'info' }
const startedAtFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
function formatStartedAt(timestamp) {
  return startedAtFormatter.format(timestamp * 1000)
}
const historyByKind = computed(() => ({
  video: jobs.value.filter(job => job.action === 'upload-video'),
  note: jobs.value.filter(job => ['publish-note', 'upload-note', 'upload-article'].includes(job.action)),
}))
const runningCounts = computed(() => ({
  video: historyByKind.value.video.filter(job => job.state === 'running').length,
  note: historyByKind.value.note.filter(job => job.state === 'running').length,
}))
const history = computed(() => historyByKind.value[kind.value])
const orderedHistory = computed(() => [
  ...history.value.filter(job => job.state === 'running'),
  ...history.value.filter(job => job.state === 'queued').reverse(),
  ...history.value.filter(job => !['running', 'queued'].includes(job.state)),
])
const taskCount = computed(() => history.value.reduce((sum, job) => sum + (job.targets?.length || 1), 0))

const publishingPlatforms = computed(() => kind.value === 'note' ? [] : [...new Set(history.value
  .filter(job => job.state === 'running')
  .flatMap(job => job.targets?.length ? job.targets.filter(target => target.state === 'running') : [job])
  .map(target => target.platform)
  .filter(platform => platform && platform !== 'batch'))].map(platformLabel))

function platformLabel(key) { return labels.value[key] || key }

function formatDuration(seconds) {
  if (!seconds) return '时长未知'
  const total = Math.floor(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor(total / 60) % 60
  const remainder = String(total % 60).padStart(2, '0')
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remainder}` : `${minutes}:${remainder}`
}

async function refreshJobDetails(current) {
  const visibleIds = new Set(history.value.map(job => job.id))
  for (const id of Object.keys(jobDetails)) {
    if (!visibleIds.has(id)) delete jobDetails[id]
  }
  await Promise.allSettled(history.value
    .filter(job => job.state === 'running' || jobDetails[job.id]?.state !== job.state)
    .map(async job => {
      const { data } = await axios.get(`${api}/jobs/${job.id}`)
      if (current === revision && active) jobDetails[job.id] = data
    }))
}

async function refresh() {
  if (refreshing) return
  refreshing = true
  const current = revision
  try {
    const { data } = await axios.get(api + '/jobs')
    if (current !== revision) return
    jobs.value = data
    loadError.value = ''
    if (chooseMenuKind && active && route.name === 'VideoQueue') {
      chooseMenuKind = false
      if (!explicitKind()) {
        const { video, note } = runningCounts.value
        if (Boolean(video) !== Boolean(note)) menuKind.value = video ? 'video' : 'note'
      }
    }
    await refreshJobDetails(current)
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法加载发布任务'
  } finally {
    loading.value = false
    refreshing = false
  }
}

function cancelTargetKey(job, target) {
  return JSON.stringify([job.id, target.platform, target.alias])
}

async function cancelTarget(job, target) {
  if (cancelling.value) return
  cancelling.value = cancelTargetKey(job, target)
  queueError.value = ''
  try {
    await ElMessageBox.confirm(`取消「${job.title}」在${platformLabel(target.platform)} · ${target.alias}的排队任务？`, '取消排队', {
      confirmButtonText: '取消任务', cancelButtonText: '保留任务', type: 'warning',
    })
    const { data } = await axios.post(`${api}/video-batches/${job.id}/cancel-target`, { platform: target.platform, alias: target.alias }, {
      headers: { 'X-SAU-Web': '1' },
    })
    revision++
    jobs.value = jobs.value.map(item => item.id === data.id ? data : item)
    jobDetails[data.id] = data
  } catch (cause) {
    if (cause instanceof Error) {
      queueError.value = cause.response?.data?.error || cause.message
      await refresh()
    }
  } finally {
    cancelling.value = ''
  }
}

async function stopNote(job) {
  if (stopping.value || job.stopping) return
  try {
    await ElMessageBox.confirm('停止后，尚未执行的发布将取消。已提交到平台的内容仍可能发表。', '强制停止图文任务', {
      confirmButtonText: '停止任务', cancelButtonText: '继续发布', type: 'warning',
    })
  } catch {
    return
  }
  stopping.value = job.id
  queueError.value = ''
  try {
    const { data } = await axios.post(`${api}/note-batches/${job.id}/stop`, null, {
      headers: { 'X-SAU-Web': '1' },
    })
    revision++
    jobs.value = jobs.value.map(item => item.id === data.id ? data : item)
    jobDetails[data.id] = data
  } catch (cause) {
    queueError.value = cause.response?.data?.error || '停止图文任务失败'
  } finally {
    stopping.value = ''
  }
}

async function retryJob(job) {
  if (!job.can_retry || retrying.has(job.id)) return
  retrying.add(job.id)
  queueError.value = ''
  try {
    const { data } = await axios.post(`${api}/jobs/${job.id}/retry`, null, {
      headers: { 'X-SAU-Web': '1' },
    })
    revision++
    jobs.value = [data, ...jobs.value.filter(item => item.id !== job.id)]
    jobDetails[job.id] = data
  } catch (cause) {
    queueError.value = cause.response?.data?.error || '重新加入发布队列失败'
  } finally {
    retrying.delete(job.id)
  }
}

onActivated(() => {
  active = true
  chooseMenuKind = !explicitKind()
  if (!Object.keys(labels.value).length) {
    axios.get(api + '/catalog').then(({ data }) => {
      labels.value = Object.fromEntries(data.map(item => [item.key, item.label]))
    }).catch(() => {})
  }
  refresh()
  timer = setInterval(refresh, 3000)
})

watch(() => route.fullPath, () => {
  if (!active || route.name !== 'VideoQueue') return
  chooseMenuKind = !explicitKind()
  refresh()
})

onDeactivated(() => {
  active = false
  clearInterval(timer)
})
</script>

<style scoped>
.video-queue { max-width: 1540px; margin: 0 auto; color: #182433; --line: #e0e7ed; --accent: #155965; --muted: #526677; }
.surface { background: #eef3f7; border: 1px solid var(--line); border-radius: 16px; padding: clamp(16px, 2.5vw, 28px); box-shadow: 0 4px 16px #15294208; }
.section-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.section-heading { margin-bottom: 15px; }
h2 { margin: 0; font-size: 18px; }
h3 { margin: 0 0 10px; font-size: 14px; }
.publish-account-heading { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 10px; }
.account-count { color: var(--muted); font-size: 13px; }
.queue-warning { overflow: hidden; padding: 8px 12px; border-radius: 8px; background: #fff5df; color: #785007; font-size: 14px; }
.queue-warning span { display: inline-block; white-space: nowrap; animation: queue-warning-scroll 16s linear infinite; }
.queue-warning:hover span, .queue-warning:focus span { animation-play-state: paused; }
@keyframes queue-warning-scroll { 0%, 100% { transform: translateX(0); } 50% { transform: translateX(calc(100cqw - 100% - 24px)); } }
@media (prefers-reduced-motion: reduce) { .queue-warning span { white-space: normal; animation: none; } }
.video-queue { container-type: inline-size; }
.queue-empty { margin: 0; color: var(--muted); font-size: 13px; }
.queue-card { margin: 12px 0; border: 1px solid #d8e2ea; border-radius: 12px; background: #fff; overflow: hidden; }
.queue-card-header {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr) minmax(max-content, 0.65fr) minmax(0, 1fr) 120px;
  column-gap: clamp(10px, 1.8cqw, 24px);
  align-items: center;
  padding: 14px 16px;
  background: #f7f9fc;
  border-bottom: 1px solid var(--line);
}
.queue-card-title { margin: 0; font-size: 15px; line-height: 1.45; overflow-wrap: anywhere; }
.queue-card-time { color: var(--muted); font-size: 13px; font-variant-numeric: tabular-nums; white-space: nowrap; text-align: center; }
.queue-card-accounts { display: grid; gap: 3px; min-width: 0; list-style: none; padding: 0; margin: 0; font-size: 13px; text-align: center; }
.queue-card-accounts li { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 4px 8px; }
.queue-card-accounts span { overflow-wrap: anywhere; }
.queue-card-accounts small { color: var(--muted); }
.queue-card-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px; }
.queue-card-actions :deep(.el-button + .el-button) { margin-left: 0; }
.queue-card-status { display: flex; align-items: center; justify-content: flex-end; gap: 6px; }
.queue-card-content { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; padding: 16px; align-items: start; }
.queue-card-content.with-browser { grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); }
.job-materials { margin-top: 10px; color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.job-materials summary { cursor: pointer; }
.job-materials p { margin: 5px 0 0; }
.job-materials a { color: var(--accent); }
.published-video-description { white-space: pre-wrap; }
.job-log { margin: 0; padding: 14px; border-radius: 8px; max-height: 340px; overflow: auto; background: #182433; color: #f2f7fa; white-space: pre-wrap; overflow-wrap: anywhere; }
@container (max-width: 700px) {
  .queue-card-header { grid-template-columns: minmax(0, 1fr) max-content; gap: 6px 16px; }
  .queue-card-title { grid-column: 1 / -1; }
  .queue-card-content.with-browser { grid-template-columns: minmax(0, 1fr); }
}
</style>
