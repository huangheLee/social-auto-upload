<template>
  <section class="surface video-queue" aria-label="发布队列">
    <div class="queue-toolbar">
      <el-tabs v-model="kind" aria-label="任务类型">
        <el-tab-pane v-if="canOpenWorkspaceMenu('/publish-video')" :label="`视频（${runningCounts.video}）`" name="video" />
        <el-tab-pane v-if="canOpenWorkspaceMenu('/publish-note')" :label="`图文（${runningCounts.note}）`" name="note" />
      </el-tabs>
      <el-button :loading="loading" @click="refresh">刷新</el-button>
    </div>
    <div v-if="publishingPlatforms.length" class="queue-warning" role="status" tabindex="0">
      <span>本地登录{{ publishingPlatforms.join('、') }}的创作者平台，可能导致批量发布失败。</span>
    </div>
    <p v-if="!history.length && !loading && !loadError" class="queue-empty">暂无发布任务</p>
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <el-alert v-if="queueError" :title="queueError" type="error" show-icon :closable="false" />
    <article v-for="job in orderedHistory" :key="job.id" class="queue-card"
      :aria-label="job.title || '发布任务'">
      <header class="queue-card-header">
        <div class="queue-card-metadata">
          <ul class="queue-card-accounts" aria-label="发布账号">
            <li v-for="target in job.targets?.length ? job.targets : [job]" :key="`${target.platform}/${target.alias || target.account || ''}`">
              <span>{{ target.alias || target.account || platformLabel(target.platform) }}</span>
              <small v-if="job.targets?.length > 1">{{ states[target.state] }}</small>
            </li>
          </ul>
          <time v-if="job.created_at" class="queue-card-time" :datetime="new Date(job.created_at * 1000).toISOString()"
            aria-label="发起时间">{{ formatStartedAt(job.created_at) }}</time>
          <span v-else class="queue-card-time">时间未知</span>
        </div>
        <div class="queue-card-title-row">
          <div class="queue-title-info">
            <h3 class="queue-card-title" tabindex="0"
              :aria-describedby="job.video_name || job.duration || job.has_video || job.author || job.description || job.artifacts?.length ? `queue-title-info-${job.id}` : undefined">
              {{ job.title || '未填写标题' }}
            </h3>
            <div v-if="job.video_name || job.duration || job.has_video || job.author || job.description || job.artifacts?.length"
              :id="`queue-title-info-${job.id}`" class="queue-title-info-panel" role="group" aria-label="作品信息与文件">
              <p v-if="job.author"><strong>作者：</strong>{{ job.author }}</p>
              <p v-if="job.description" class="published-video-description"><strong>介绍：</strong>{{ job.description }}</p>
              <p v-if="job.video_name"><strong>文件：</strong>{{ job.video_name }}</p>
              <p v-if="job.duration"><strong>时长：</strong>{{ formatDuration(job.duration) }}</p>
              <p v-if="job.has_video"><a :href="`${api}/video-batches/${job.id}/video`" target="_blank" rel="noopener noreferrer">打开视频</a></p>
              <p v-for="name in job.artifacts || []" :key="name">
                <a :href="`${api}/jobs/${job.id}/files/${name}`" download>下载任务结果</a>
              </p>
            </div>
          </div>
          <div v-if="job.admin_confirmation || job.wechat_originality" class="admin-confirmation-marquee" role="status"
            :aria-label="[job.admin_confirmation ? '请勿走开，发布需要管理员确认' : '',
              job.wechat_originality ? '原创校验失败时，将按非原创继续发布' : ''].filter(Boolean).join('；')">
            <div class="admin-confirmation-track">
              <span v-if="job.admin_confirmation">请勿走开，发布需要管理员确认</span>
              <span v-if="job.wechat_originality">原创校验失败时，将按非原创继续发布</span>
            </div>
          </div>
          <div class="queue-card-actions">
            <template v-if="kind === 'video'">
              <el-button v-for="target in job.targets?.filter(item => item.state === 'queued' && item.alias) || []"
                :key="cancelTargetKey(job, target)" type="danger" plain size="small"
                :loading="cancelling === cancelTargetKey(job, target)"
                :aria-label="`取消${platformLabel(target.platform)} · ${target.alias}的排队任务`"
                @click="cancelTarget(job, target)">
                {{ job.targets.length > 1 ? `取消 ${platformLabel(target.platform)} · ${target.alias}` : '取消排队' }}
              </el-button>
            </template>
            <el-button v-if="kind === 'note' && ['queued', 'running'].includes(job.state)" size="small" type="danger" plain
              :loading="stopping === job.id || job.stopping" @click="stopNote(job)">强制停止</el-button>
            <el-button size="small" plain @click="showPublishParameters(job)">查看参数</el-button>
            <el-button size="small" plain :loading="copyingCommands.has(job.id)"
              @click="copyPublishCommand(job)">复制发布命令</el-button>
            <CopyLogButton :text="jobDetails[job.id]?.log" />
            <el-button v-if="job.state === 'failed'" type="primary" size="small" plain
              :loading="retrying.has(job.id)" :disabled="!job.can_retry"
              :title="job.can_retry ? '重新加入发布队列' : '此任务没有可重试的发布参数'"
              @click="openRetry(job)">重试</el-button>
            <el-tag :type="stateColors[job.state] || 'info'" size="small" effect="light">
              {{ job.stopping ? '正在停止' : states[job.state] }}
            </el-tag>
          </div>
        </div>
      </header>
      <div class="queue-card-content" :class="{ 'with-browser': ['queued', 'running'].includes(job.state) }">
        <section class="video-job-log" aria-label="发布日志">
          <pre class="job-log">{{ jobDetails[job.id]?.log || '正在读取任务日志…' }}</pre>
        </section>
        <TaskBrowser v-if="['queued', 'running'].includes(job.state)"
          :endpoint="job.state === 'running' ? `${api}/jobs/${job.id}/task-browser` : undefined"
          placeholder="排队中，开始后显示画面" />
      </div>
    </article>
    <el-dialog v-model="parametersOpen" title="查看平台发布参数" width="min(760px, 94vw)" destroy-on-close>
      <div v-loading="parametersLoading" class="publish-parameter-panel">
        <el-alert v-if="parametersError" :title="parametersError" type="error" show-icon :closable="false" />
        <p v-else-if="!parametersLoading && !parameterPlans.length" class="queue-empty">此任务没有可查看的参数记录。</p>
        <section v-for="(plan, index) in parameterPlans" :key="index" class="publish-parameter-plan">
          <h3>{{ platformLabel(plan.platform) }}{{ plan.account ? ` · ${plan.account}` : '' }}</h3>
          <p v-if="plan.message" class="queue-empty">{{ plan.message }}</p>
          <el-table v-else :data="plan.fields" border>
            <el-table-column label="平台字段" min-width="150">
              <template #default="{ row }">
                <span>{{ row.label }}</span>
                <small class="publish-parameter-flag">{{ row.flag }}</small>
              </template>
            </el-table-column>
            <el-table-column label="参数值" min-width="200">
              <template #default="{ row }">
                <span class="publish-parameter-value">{{ formatParameterValue(row.value) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="取值来源" prop="source" min-width="115" />
          </el-table>
        </section>
      </div>
    </el-dialog>
    <el-dialog v-model="retryOpen" title="修改发布任务并重试" width="min(760px, 94vw)"
      :close-on-click-modal="!retrySubmitting" :close-on-press-escape="!retrySubmitting"
      :show-close="!retrySubmitting" destroy-on-close>
      <div v-loading="retryLoading" class="retry-settings">
        <el-alert v-if="retryError" :title="retryError" type="error" show-icon :closable="false" />
        <el-form v-if="retryDraft" label-position="top" @submit.prevent="retryJob">
          <el-form-item v-if="retryDraft.edit_author" label="作者" :for="'retry-author'">
            <el-input id="retry-author" v-model="retryDraft.author" :disabled="retrySubmitting" />
          </el-form-item>
          <fieldset v-for="(plan, index) in retryDraft.plans" :key="index" class="retry-plan" :disabled="retrySubmitting">
            <legend>{{ platformLabel(plan.platform) }}</legend>
            <el-form-item v-for="field in plan.fields" :key="field.key" :label="field.label"
              :required="field.required" :for="`retry-${index}-${field.key}`"
              :class="{ 'retry-wide': field.kind === 'file' || ['note', 'desc', 'digest'].includes(field.key) }">
              <template v-if="field.kind === 'file'">
                <small v-if="field.files.length">当前文件：{{ field.files.join('、') }}</small>
                <el-input v-if="typeof field.body === 'string' && !field.uploads.length"
                  v-model="field.body" type="textarea" :rows="6" aria-label="编辑原稿正文" />
                <input :id="`retry-${index}-${field.key}`" type="file" :multiple="field.multiple"
                  @change="field.uploads = [...$event.target.files]; field.remove = false">
                <el-checkbox v-if="!field.required && field.files.length" v-model="field.remove"
                  :disabled="!!field.uploads.length">移除当前文件</el-checkbox>
                <label v-if="field.key === 'content_file' && field.uploads.length" class="retry-attachments">
                  配图目录
                  <input type="file" webkitdirectory multiple @change="plan.attachments = [...$event.target.files]">
                </label>
              </template>
              <el-switch v-else-if="field.kind === 'checkbox'" :id="`retry-${index}-${field.key}`" v-model="field.draft" />
              <el-select v-else-if="field.kind === 'select' || field.kind === 'browser' || field.key === 'account'"
                :id="`retry-${index}-${field.key}`" v-model="field.draft" :clearable="!field.required && field.kind !== 'browser'">
                <el-option v-for="option in retryChoices(plan, field)" :key="option.value"
                  :label="option.label" :value="option.value" />
              </el-select>
              <input v-else-if="field.kind === 'schedule'" :id="`retry-${index}-${field.key}`" type="datetime-local" v-model="field.draft">
              <el-input v-else :id="`retry-${index}-${field.key}`" v-model="field.draft"
                :type="field.secret ? 'password' : ['note', 'desc', 'digest'].includes(field.key) ? 'textarea'
                  : field.kind === 'number' && !field.multiple ? 'number' : 'text'"
                :placeholder="field.secret && field.has_value ? '留空保留原设置' : undefined" />
              <el-checkbox v-if="field.secret && field.has_value" v-model="field.clearSecret">清空现有设置</el-checkbox>
              <small v-if="field.help" class="retry-help">{{ field.help }}</small>
            </el-form-item>
          </fieldset>
        </el-form>
      </div>
      <template #footer>
        <el-button :disabled="retrySubmitting" @click="retryOpen = false">取消</el-button>
        <el-button type="primary" :loading="retrySubmitting" :disabled="retryLoading || !retryDraft"
          @click="retryJob">确认重试</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, onActivated, onDeactivated, reactive, ref, watch } from 'vue'
import axios from 'axios'
import { useRoute, useRouter } from 'vue-router'
import { canOpenWorkspaceMenu } from '../stores/workspaceAccess'
import { ElMessage, ElMessageBox } from 'element-plus'
import CopyLogButton from '../components/CopyLogButton.vue'
import TaskBrowser from '../components/TaskBrowser.vue'
import { copyText } from '../utils/copyText'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const jobs = ref([])
const labels = ref({})
const jobDetails = reactive({})
const loading = ref(true)
const loadError = ref('')
const queueError = ref('')
const cancelling = ref('')
const stopping = ref('')
const parametersOpen = ref(false)
const parametersLoading = ref(false)
const parametersError = ref('')
const parameterPlans = ref([])
let parametersRequest = 0
const copyingCommands = reactive(new Set())
const retrying = reactive(new Set())
const retryOpen = ref(false)
const retryLoading = ref(false)
const retrySubmitting = ref(false)
const retryError = ref('')
const retryDraft = ref()
let retryRequest = 0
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

function retryChoices(plan, field) {
  if (field.kind === 'browser') return [{ value: 'headless', label: '后台运行' }, { value: 'headed', label: '显示浏览器' }]
  const choices = field.key === 'account' ? plan.accounts : field.choices
  return choices.map(value => ({ value, label: String(value) }))
}

function formatParameterValue(value) {
  if (typeof value === 'boolean') return value ? '是' : '否'
  return Array.isArray(value) ? value.join('\n') : String(value)
}

async function showPublishParameters(job) {
  const request = ++parametersRequest
  parametersOpen.value = true
  parametersLoading.value = true
  parametersError.value = ''
  parameterPlans.value = []
  try {
    const { data } = await axios.get(`${api}/jobs/${job.id}/publish-parameters`)
    if (request === parametersRequest) parameterPlans.value = data.plans
  } catch (cause) {
    if (request === parametersRequest) parametersError.value = cause.response?.data?.error || '无法读取平台发布参数'
  } finally {
    if (request === parametersRequest) parametersLoading.value = false
  }
}

async function copyPublishCommand(job) {
  if (copyingCommands.has(job.id)) return
  copyingCommands.add(job.id)
  try {
    const { data } = await axios.post(`${api}/jobs/${job.id}/publish-command`, null, {
      headers: { 'X-SAU-Web': '1' },
    })
    const url = new URL(`${api}/${data.endpoint}`, window.location.origin)
    const shellQuote = value => "'" + value.replaceAll("'", String.raw`'\''`) + "'"
    const command = [
      'curl --fail-with-body -sS',
      "-H 'X-SAU-Web: 1'",
      `-H ${shellQuote(`X-SAU-Publish-Token: ${data.token}`)}`,
      "--form-string 'confirmed=1'",
      `--form-string ${shellQuote(`config=${JSON.stringify(data.config)}`)}`,
      shellQuote(url.href),
    ].join(' ')
    await copyText(command)
    ElMessage.success('发布命令已复制，15 分钟内可执行一次')
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '无法复制发布命令')
  } finally {
    copyingCommands.delete(job.id)
  }
}

async function openRetry(job) {
  if (!job.can_retry || retrying.has(job.id) || retrySubmitting.value) return
  const request = ++retryRequest
  retrying.add(job.id)
  retryOpen.value = true
  retryLoading.value = true
  retryError.value = ''
  retryDraft.value = undefined
  try {
    const { data } = await axios.get(`${api}/jobs/${job.id}/retry`)
    if (!retryOpen.value || request !== retryRequest) return
    retryDraft.value = {
      ...data, id: job.id, author: data.author || '',
      plans: data.plans.map(plan => ({
        ...plan, attachments: [],
        fields: plan.fields.map(field => {
          const value = field.multiple && field.kind !== 'file'
            ? Array.isArray(field.value) ? field.value.join(', ') : field.value || ''
            : field.kind === 'schedule' ? (field.value || '').replace(' ', 'T') : field.value ?? ''
          return { ...field, draft: value, initial: value, initialBody: field.body, uploads: [], remove: false, clearSecret: false }
        }),
      })),
    }
  } catch (cause) {
    if (request === retryRequest) retryError.value = cause.response?.data?.error || '无法读取原任务的发布参数'
  } finally {
    if (request === retryRequest) retryLoading.value = false
    retrying.delete(job.id)
  }
}

async function retryJob() {
  if (!retryDraft.value || retrySubmitting.value) return
  const draft = retryDraft.value
  const form = new FormData()
  const plans = draft.plans.map((plan, index) => {
    const values = {}
    const remove = []
    for (const field of plan.fields) {
      if (field.kind === 'file') {
        if (field.remove) remove.push(field.key)
        for (const file of field.uploads) form.append(`file.${index}.${field.key}`, file)
      } else if (field.clearSecret) {
        values[field.key] = ''
      } else if (field.draft !== field.initial) {
        values[field.key] = field.multiple
          ? String(field.draft).split(/[\s,，]+/).filter(Boolean)
          : field.kind === 'schedule' ? field.draft.replace('T', ' ') : field.draft
      }
    }
    if (plan.fields.some(field => field.key === 'content_file' && field.uploads.length)) {
      for (const file of plan.attachments) form.append(`file.${index}.attachments`, file, file.webkitRelativePath)
    }
    const body = plan.fields.find(field => field.key === 'content_file' && !field.uploads.length
      && field.body !== field.initialBody)?.body
    return { values, remove, body }
  })
  form.append('config', JSON.stringify({ plans, author: draft.edit_author ? draft.author : undefined }))
  retrySubmitting.value = true
  retryError.value = ''
  try {
    const { data } = await axios.post(`${api}/jobs/${draft.id}/retry`, form, {
      headers: { 'X-SAU-Web': '1' },
    })
    revision++
    jobs.value = [data, ...jobs.value.filter(item => item.id !== draft.id)]
    jobDetails[draft.id] = data
    retryOpen.value = false
  } catch (cause) {
    retryError.value = cause.response?.data?.error || '重新加入发布队列失败'
  } finally {
    retrySubmitting.value = false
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
.queue-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.queue-toolbar :deep(.el-tabs) { min-width: 0; }
.queue-toolbar :deep(.el-tabs__header) { margin: 0; }
.queue-toolbar :deep(.el-tabs__item) { height: 46px; padding-inline: clamp(10px, 2vw, 22px); font-size: 16px; font-weight: 600; }
.queue-toolbar :deep(.el-tabs__item.is-active) { color: var(--accent); }
.queue-toolbar :deep(.el-tabs__active-bar) { height: 3px; background: var(--accent); }
h3 { margin: 0 0 10px; font-size: 14px; }
.queue-warning { overflow: hidden; padding: 8px 12px; border-radius: 8px; background: #fff5df; color: #785007; font-size: 14px; }
.queue-warning span { display: inline-block; white-space: nowrap; animation: queue-warning-scroll 16s linear infinite; }
.queue-warning:hover span, .queue-warning:focus span { animation-play-state: paused; }
@keyframes queue-warning-scroll { 0%, 100% { transform: translateX(0); } 50% { transform: translateX(calc(100cqw - 100% - 24px)); } }
@media (prefers-reduced-motion: reduce) { .queue-warning span { white-space: normal; animation: none; } }
.video-queue { container-type: inline-size; }
.queue-empty { margin: 0; color: var(--muted); font-size: 13px; }
.queue-card { margin: 12px 0; border: 1px solid #d8e2ea; border-radius: 12px; background: #fff; }
.queue-card-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
  padding: 14px 16px;
  background: #f7f9fc;
  border-bottom: 1px solid var(--line);
}
.queue-card-metadata { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-start; gap: 6px 12px; text-align: left; }
.queue-card-metadata > * { min-width: 0; max-width: 100%; }
.queue-card-title-row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(100px, 1.2fr) auto; gap: 12px; align-items: center; min-width: 0; }
.queue-title-info { position: relative; min-width: 0; max-width: 100%; }
.queue-card-title { display: inline; margin: 0; font-size: 13px; font-weight: 400; line-height: 1.45; overflow-wrap: anywhere; cursor: help; text-decoration: underline dotted; text-underline-offset: 3px; }
.queue-card-title:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; border-radius: 2px; }
.admin-confirmation-marquee { min-width: 0; height: 1.5em; overflow: hidden; color: #b42318; font-size: 13px; font-weight: 700; }
.admin-confirmation-track { display: flex; flex-direction: column; animation: admin-confirmation-scroll 12s linear infinite; }
.admin-confirmation-track span { display: block; line-height: 1.5; white-space: nowrap; }
.admin-confirmation-marquee:hover .admin-confirmation-track, .admin-confirmation-marquee:focus-within .admin-confirmation-track { animation-play-state: paused; }
@keyframes admin-confirmation-scroll { from { transform: translateY(1.5em); } to { transform: translateY(-100%); } }
@media (prefers-reduced-motion: reduce) {
  .admin-confirmation-marquee { height: auto; }
  .admin-confirmation-track { animation: none; }
  .admin-confirmation-track span { white-space: normal; }
}
.queue-title-info-panel { display: none; position: absolute; z-index: 20; top: calc(100% + 8px); left: 0; width: max-content; max-width: min(420px, calc(100vw - 40px)); max-height: 300px; overflow: auto; padding: 10px 12px; border: 1px solid #d8e2ea; border-radius: 8px; background: #fff; box-shadow: 0 8px 24px #15294226; color: #263746; font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.queue-title-info:hover .queue-title-info-panel, .queue-title-info:focus-within .queue-title-info-panel { display: block; }
.queue-title-info-panel p { margin: 3px 0; }
.queue-title-info-panel a { color: var(--accent); }
.queue-card-time { color: var(--muted); font-size: 13px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.queue-card-accounts { display: grid; gap: 3px; list-style: none; padding: 0; margin: 0; font-size: 13px; }
.queue-card-accounts li { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; }
.queue-card-accounts span { overflow-wrap: anywhere; }
.queue-card-accounts small { color: var(--muted); }
.queue-card-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; }
.queue-card-actions :deep(.el-button),
.queue-card-actions :deep(.el-tag) {
  min-width: 76px;
  max-width: 100%;
  min-height: 28px;
  height: auto;
  padding: 5px 8px;
  border-radius: 5px;
  box-sizing: border-box;
  font-size: 12px;
  line-height: 16px;
  text-align: center;
  white-space: normal;
  overflow-wrap: anywhere;
}
.queue-card-actions :deep(.el-button + .el-button) { margin-left: 0; }
.publish-parameter-panel { display: grid; gap: 16px; min-height: 52px; max-height: 62vh; overflow: auto; }
.publish-parameter-plan { min-width: 0; }
.publish-parameter-flag { display: block; color: var(--el-text-color-secondary); overflow-wrap: anywhere; }
.publish-parameter-value { white-space: pre-wrap; overflow-wrap: anywhere; }
.retry-settings { display: grid; gap: 12px; max-height: 60vh; min-height: 48px; overflow: auto; padding: 2px; }
.retry-plan { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 245px), 1fr)); gap: 0 16px; min-width: 0; border: 1px solid var(--el-border-color); border-radius: 8px; }
.retry-plan + .retry-plan { margin-top: 12px; }
.retry-wide { grid-column: 1 / -1; }
.retry-plan input[type='file'] { max-width: 100%; }
.retry-attachments, .retry-help { display: block; width: 100%; }
.retry-help { color: var(--el-text-color-secondary); }
.queue-card-content { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; padding: 16px; align-items: start; }
.queue-card-content.with-browser { grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); }
.published-video-description { white-space: pre-wrap; }
.job-log { margin: 0; padding: 14px; border-radius: 8px; max-height: 340px; overflow: auto; background: #182433; color: #f2f7fa; white-space: pre-wrap; overflow-wrap: anywhere; }
@container (max-width: 700px) {
  .queue-card-title-row { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .queue-card-actions { grid-column: 1 / -1; justify-content: flex-start; }
  .queue-card-content.with-browser { grid-template-columns: minmax(0, 1fr); }
}
</style>
