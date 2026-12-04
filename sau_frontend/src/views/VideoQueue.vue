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
      <el-tab-pane v-if="canOpenWorkspaceMenu('/publish-video')" label="视频" name="video" />
      <el-tab-pane v-if="canOpenWorkspaceMenu('/publish-note')" label="图文" name="note" />
    </el-tabs>
    <div v-if="publishingPlatforms.length" class="queue-warning" role="status" tabindex="0">
      <span>本地登录{{ publishingPlatforms.join('、') }}的创作者平台，可能导致批量发布失败。</span>
    </div>
    <p v-if="!taskCount && !loading && !loadError" class="queue-empty">暂无发布任务</p>
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <el-alert v-if="queueError" :title="queueError" type="error" show-icon :closable="false" />
    <article v-for="job in orderedHistory" :key="job.id" class="published-video-row video-columns"
      :aria-label="job.title || '发布任务'">
      <section class="video-info" aria-label="作品信息">
        <p><strong>标题：</strong>{{ job.title || '未填写' }}</p>
        <p v-if="job.author"><strong>作者：</strong>{{ job.author }}</p>
        <p v-if="job.description" class="published-video-description"><strong>介绍：</strong>{{ job.description }}</p>
        <p v-if="job.video_name"><strong>文件：</strong>{{ job.video_name }}</p>
        <p v-if="job.duration"><strong>时长：</strong>{{ formatDuration(job.duration) }}</p>
        <p v-if="job.has_video">
          <strong>视频链接：</strong><a :href="`${api}/video-batches/${job.id}/video`"
            target="_blank" rel="noopener noreferrer">打开视频</a>
        </p>
        <p v-if="kind === 'note' && ['queued', 'running'].includes(job.state)">
          <el-button size="small" type="danger" plain :loading="stopping === job.id || job.stopping"
            @click="stopNote(job)">强制停止</el-button>
        </p>
        <p v-for="name in job.artifacts || []" :key="name">
          <a :href="`${api}/jobs/${job.id}/files/${name}`" download>下载任务结果</a>
        </p>
        <ul class="video-job-targets" aria-label="发布账号">
          <li v-for="target in job.targets?.length ? job.targets : [job]" :key="`${target.platform}/${target.alias || ''}`">
            <span>{{ platformLabel(target.platform) }}{{ target.alias ? ` · ${target.alias}` : '' }}</span>
            <small>{{ states[target.state] }}</small>
            <el-button v-if="kind === 'video' && target.state === 'queued' && target.alias" type="danger" text size="small"
              :loading="cancelling === cancelTargetKey(job, target)"
              :aria-label="`取消${platformLabel(target.platform)} · ${target.alias}的排队任务`"
              @click="cancelTarget(job, target)">取消排队</el-button>
          </li>
        </ul>
      </section>
      <section class="video-job-log" aria-label="发布日志">
        <div class="log-toolbar"><h3>发布日志</h3><CopyLogButton :text="jobDetails[job.id]?.log" /></div>
        <pre class="job-log">{{ jobDetails[job.id]?.log || '正在读取任务日志…' }}</pre>
      </section>
      <TaskBrowser :endpoint="job.state === 'running' ? `${api}/jobs/${job.id}/task-browser` : undefined"
        :placeholder="job.state === 'queued' ? '排队中，开始后显示画面' : '任务已结束'" />
    </article>
  </section>
</template>

<script setup>
import { computed, onActivated, onDeactivated, reactive, ref } from 'vue'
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
const route = useRoute()
const router = useRouter()
const kind = computed({
  get: () => (route.query.kind === 'note' && canOpenWorkspaceMenu('/publish-note')) || !canOpenWorkspaceMenu('/publish-video')
    ? 'note' : 'video',
  set: value => router.replace({ name: 'VideoQueue', query: value === 'note' ? { kind: 'note' } : {} }),
})
let timer
let refreshing = false
let active = false
let revision = 0

const states = { queued: '排队中', running: '运行中', finished: '命令完成', failed: '失败', cancelled: '已取消' }
const history = computed(() => jobs.value.filter(job => kind.value === 'video'
  ? job.action === 'upload-video' : ['publish-note', 'upload-note', 'upload-article'].includes(job.action)))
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

onActivated(() => {
  active = true
  if (!Object.keys(labels.value).length) {
    axios.get(api + '/catalog').then(({ data }) => {
      labels.value = Object.fromEntries(data.map(item => [item.key, item.label]))
    }).catch(() => {})
  }
  refresh()
  timer = setInterval(refresh, 3000)
})

onDeactivated(() => {
  active = false
  clearInterval(timer)
})
</script>

<style scoped>
.video-queue { max-width: 1540px; margin: 0 auto; color: #182433; --line: #e0e7ed; --accent: #155965; --muted: #526677; }
.surface { background: white; border: 1px solid var(--line); border-radius: 16px; padding: clamp(16px, 2.5vw, 28px); box-shadow: 0 4px 16px #15294208; }
.section-heading, .log-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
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
.video-columns { display: grid; grid-template-columns: minmax(0, .5fr) minmax(0, 1.4fr) minmax(0, 1.4fr); gap: 16px; align-items: start; }
.video-columns > * { min-width: 0; }
.published-video-row { margin: 12px 0; padding: 16px; border: 1px solid var(--line); border-radius: 12px; }
.video-info p, .video-job-targets small { color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.video-info p { margin: 0 0 6px; }
.video-info a { color: var(--accent); }
.published-video-description { white-space: pre-wrap; }
.video-job-targets { display: grid; gap: 6px; list-style: none; margin: 10px 0 0; padding: 8px 0 0; border-top: 1px solid var(--line); }
.video-job-targets li { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 8px; font-size: 13px; }
.video-job-targets span { overflow-wrap: anywhere; }
.job-log { margin: 0; padding: 14px; border-radius: 8px; max-height: 340px; overflow: auto; background: #182433; color: #f2f7fa; white-space: pre-wrap; overflow-wrap: anywhere; }
@container (max-width: 820px) {
  .video-columns { grid-template-columns: minmax(0, 1fr); }
}
</style>
