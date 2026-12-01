<template>
  <main class="video-workspace">
    <header class="page-heading">
      <div>
        <h1>发布视频</h1>
        <p>选择账号分组，同一份视频可依次发布到多个平台。</p>
      </div>
      <router-link class="account-link" to="/accounts">管理账号分组 <el-icon><ArrowRight /></el-icon></router-link>
    </header>

    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <form v-loading="loading" @submit.prevent="submit">
      <section class="surface targeting" aria-label="发布范围">
        <div class="target-fields">
          <label for="video-platforms">发布平台</label>
          <label for="video-groups">账号分组</label>
          <el-select id="video-platforms" v-model="platforms" multiple filterable clearable
            :disabled="!availablePlatforms.length" placeholder="选择一个或多个平台">
            <el-option v-for="item in availablePlatforms" :key="item.key" :label="item.label" :value="item.key" />
          </el-select>
          <el-select id="video-groups" v-model="groupIds" multiple filterable clearable
            :disabled="!availableGroups.length" placeholder="选择一个或多个分组">
            <el-option v-for="group in availableGroups" :key="group.id" :label="group.name" :value="group.id" />
          </el-select>
        </div>
        <p v-if="!loading && !loadError && !availablePlatforms.length" class="target-summary">
          暂无可发布视频的账号，请先在账号维护中添加。
        </p>
        <div v-else-if="platforms.length && groupIds.length" class="target-summary">
          <details v-if="targets.length">
            <summary>{{ targets.length }} 个发布账号</summary>
            <ul class="target-list">
              <li v-for="account in targets" :key="account.platform + '/' + account.alias">
                {{ platformLabel(account.platform) }} · {{ account.alias }}
                <span v-if="account.state === 'invalid'">登录已失效</span>
              </li>
            </ul>
          </details>
          <span v-if="missingPlatforms.length" class="missing">所选分组没有{{ missingPlatforms.map(platformLabel).join('、') }}账号</span>
        </div>
      </section>

      <div class="compose-grid">
        <section class="surface details-panel" aria-labelledby="description-heading">
          <div class="section-heading">
            <h2 id="description-heading">作品信息</h2>
          </div>
          <label class="field" for="video-title">
            <span>标题 <b>*</b></span>
            <el-input id="video-title" v-model="title" placeholder="填写作品标题" />
          </label>
          <label class="field" for="video-description">
            <span>简介 <b v-if="platforms.includes('bilibili')">*</b></span>
            <el-input id="video-description" v-model="description" type="textarea" :rows="5" resize="vertical" placeholder="介绍视频内容" />
          </label>
          <div class="secondary-fields">
            <label class="field" for="video-declaration">
              <span>创作声明</span>
              <el-input id="video-declaration" v-model="declaration" :disabled="!supports('declaration')" placeholder="按平台原文填写，留空则跳过" />
            </label>
            <label class="field" for="video-collection">
              <span>合集</span>
              <el-input id="video-collection" v-model="collection" :disabled="!supports('collection')" placeholder="输入已有合集名称" />
            </label>
          </div>
        </section>

        <section class="surface media-panel" aria-labelledby="media-heading">
          <div class="section-heading"><h2 id="media-heading">上传素材</h2></div>
          <div class="media-fields">
            <div class="media-field">
              <label for="video-file">视频 <b>*</b></label>
              <input id="video-file" class="file-input" type="file" accept="video/*,.mov,.mkv" @change="selectMedia('video', $event.target.files[0])" />
              <div v-if="videoUrl" class="preview video-preview">
                <video v-if="!videoPreviewError" :key="videoUrl" :src="videoUrl" controls preload="metadata" @loadedmetadata="readVideoDuration" @error="videoPreviewError = true" />
                <span v-else class="preview-message">浏览器无法预览此视频，文件仍可提交。</span>
              </div>
              <label v-else for="video-file" class="drop-zone video-zone" @dragover.prevent @drop.prevent="selectMedia('video', $event.dataTransfer.files[0])">
                <el-icon><UploadFilled /></el-icon>
                <strong>选择视频或拖到这里</strong>
                <span>MP4、MOV 等视频文件</span>
              </label>
              <div v-if="video" class="file-meta">
                <span :title="video.name">{{ video.name }} <small>{{ fileSize(video) }}</small></span>
                <label for="video-file" class="replace">更换</label>
              </div>
            </div>

            <div class="media-field">
              <label for="video-cover">封面 <b v-if="platforms.includes('dayu')">*</b></label>
              <input id="video-cover" class="file-input" type="file" accept="image/*" @change="selectMedia('cover', $event.target.files[0])" />
              <div v-if="coverUrl" class="preview cover-preview"><img :src="coverUrl" alt="封面预览" /></div>
              <label v-else for="video-cover" class="drop-zone cover-zone" @dragover.prevent @drop.prevent="selectMedia('cover', $event.dataTransfer.files[0])">
                <el-icon><Picture /></el-icon>
                <strong>选择封面</strong>
                <span>适用于支持自定义封面的平台</span>
              </label>
              <div v-if="cover" class="file-meta">
                <span :title="cover.name">{{ cover.name }}</span>
                <label for="video-cover" class="replace">更换</label>
                <button type="button" class="replace" @click="clearCover">移除</button>
              </div>
            </div>
          </div>
        </section>
      </div>

      <details v-if="platformSettings.length" class="surface advanced" :open="advancedOpen" @toggle="advancedOpen = $event.target.open">
        <summary>其他发布设置 <span v-if="hasRequiredSettings">有平台必填项</span></summary>
        <section v-for="item in platformSettings" :key="item.key" class="platform-settings">
          <h3>{{ item.label }}</h3>
          <div class="settings-grid">
            <label v-for="field in item.fields" :key="field.key" class="field" :for="`${item.key}-${field.key}`">
              <span>{{ fieldLabels[field.key] || field.flag }} <b v-if="field.required">*</b></span>
              <el-checkbox v-if="field.kind === 'checkbox'" :id="`${item.key}-${field.key}`" v-model="settings[item.key][field.key]" />
              <el-select v-else-if="field.kind === 'select' || field.kind === 'browser'" :id="`${item.key}-${field.key}`"
                v-model="settings[item.key][field.key]" clearable>
                <template v-if="field.kind === 'browser'">
                  <el-option label="后台运行" value="headless" />
                  <el-option label="显示浏览器" value="headed" />
                </template>
                <el-option v-for="choice in field.choices" :key="choice" :label="String(choice)" :value="choice" />
              </el-select>
              <input v-else-if="field.kind === 'file'" type="file" accept="image/*" class="setting-file" :id="`${item.key}-${field.key}`"
                @change="setPlatformFile(item.key, field.key, $event.target.files[0])" />
              <input v-else-if="field.kind === 'schedule'" type="datetime-local" class="datetime" :id="`${item.key}-${field.key}`"
                v-model="settings[item.key][field.key]" />
              <el-input v-else :id="`${item.key}-${field.key}`" v-model="settings[item.key][field.key]"
                :type="field.kind === 'number' ? 'number' : 'text'" :show-password="field.key === 'proxy'" />
            </label>
          </div>
        </section>
      </details>

      <div class="publish-bar">
        <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
        <span v-if="progress" role="status">{{ progress }}</span>
        <span v-else-if="busy">{{ queueCount ? `有 ${queueCount} 个任务排队，新任务将排在队尾` : '新任务会在当前任务结束后开始' }}</span>
        <span v-else>{{ targets.length ? `将处理 ${targets.length} 个账号` : '请先选择平台和账号分组' }}</span>
        <el-button type="primary" size="large" native-type="submit" :loading="submitting" :disabled="submitting || !availablePlatforms.length">
          {{ busy ? '加入队列' : '批量发布' }}
        </el-button>
      </div>
    </form>

    <section v-if="history.length" class="surface history" aria-labelledby="video-jobs-heading">
      <div class="section-heading"><h2 id="video-jobs-heading">视频任务</h2><el-button text @click="refresh">刷新</el-button></div>
      <el-alert v-if="queueError" :title="queueError" type="error" show-icon :closable="false" />
      <div class="history-list">
        <div v-for="job in orderedHistory" :key="job.id" class="history-item">
          <button type="button" :aria-pressed="selected?.id === job.id" @click="selectedId = job.id">
            <span>{{ job.title || (job.targets ? '批量发布' : platformLabel(job.platform)) }}</span>
            <small v-if="job.duration">{{ formatDuration(job.duration) }}</small>
            <small>{{ states[job.state] }}</small>
          </button>
          <el-button v-if="job.state === 'queued'" type="danger" text size="small"
            :loading="cancelling === job.id" @click="cancelJob(job)">取消排队</el-button>
        </div>
      </div>
      <div v-if="selected?.title" class="task-media">
        <video v-if="selected.has_video" :key="selected.id"
          :src="`${api}/video-batches/${selected.id}/video`" controls preload="none"
          :aria-label="`${selected.title}的视频预览`" />
        <div>
          <h3>{{ selected.title }}</h3>
          <p>{{ selected.video_name }} · {{ formatDuration(selected.duration) }}</p>
        </div>
      </div>
      <ul v-if="selected?.targets" class="batch-results">
        <li v-for="target in selected.targets" :key="target.platform + '/' + target.alias">
          {{ platformLabel(target.platform) }} · {{ target.alias }}
          <el-tag size="small" :type="target.state === 'failed' ? 'danger' : target.state === 'finished' ? 'success' : 'info'">
            {{ states[target.state] }}
          </el-tag>
        </li>
      </ul>
      <pre v-if="detail?.log" class="job-log">{{ detail.log }}</pre>
    </section>
  </main>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import axios from 'axios'
import { ArrowRight, Picture, UploadFilled } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const options = ref([])
const accounts = ref([])
const groups = ref([])
const platforms = ref([])
const groupIds = ref([])
const title = ref('')
const description = ref('')
const declaration = ref('')
const collection = ref('')
const video = ref(null)
const cover = ref(null)
const videoUrl = ref('')
const coverUrl = ref('')
const videoPreviewError = ref(false)
const duration = ref(null)
const settings = reactive({})
const extraFiles = reactive({})
const jobs = ref([])
const selectedId = ref('')
const detail = ref(null)
const loading = ref(true)
const submitting = ref(false)
const advancedOpen = ref(false)
const progress = ref('')
const error = ref('')
const loadError = ref('')
const checking = ref(false)
const cancelling = ref('')
const queueError = ref('')
let timer
let refreshing = false
let revision = 0
let disposed = false

const states = { queued: '排队中', running: '运行中', finished: '命令完成', failed: '失败', cancelled: '已取消' }
const common = new Set(['account', 'file', 'thumbnail', 'title', 'desc', 'declaration', 'collection'])
const fieldLabels = {
  schedule: '定时发布', tags: '标签（逗号分隔）', thumbnail_landscape: '横版封面', thumbnail_portrait: '竖版封面',
  category: '分类 / 领域', tid: '分区 ID', source: '来源', source_url: '原文链接', originality: '原创声明',
  product_link: '商品链接', product_title: '商品标题', short_title: '短标题', draft: '保存为草稿',
  page: '公共主页', visibility: '可见范围', playlist: '播放列表', video_mark: '视频标记',
  prepare_only: '仅准备', show_options: '查看平台选项', upload_timeout: '上传等待时间（秒）',
  proxy: '代理地址', headless: '浏览器模式', debug: '调试模式',
}
const availablePlatforms = computed(() => options.value.filter(item => accounts.value.some(row => row.platform === item.key)))
const availableGroups = computed(() => {
  const keys = platforms.value.length ? platforms.value : availablePlatforms.value.map(item => item.key)
  const occupied = new Set(accounts.value.filter(row => keys.includes(row.platform)).map(row => row.group_id))
  return groups.value.filter(group => occupied.has(group.id))
})
watch(availablePlatforms, available => {
  const selected = platforms.value.filter(key => available.some(item => item.key === key))
  if (selected.length !== platforms.value.length) platforms.value = selected
})
watch(availableGroups, available => {
  const selected = groupIds.value.filter(id => available.some(group => group.id === id))
  if (selected.length !== groupIds.value.length) groupIds.value = selected
})
const targets = computed(() => accounts.value.filter(row => platforms.value.includes(row.platform) && groupIds.value.includes(row.group_id)))
const missingPlatforms = computed(() => platforms.value.filter(key => !targets.value.some(row => row.platform === key)))
const platformSettings = computed(() => options.value.filter(item => platforms.value.includes(item.key)).map(item => ({
  ...item, fields: item.video.fields.filter(field => !common.has(field.key) && field.kind !== 'output'),
})).filter(item => item.fields.length))
const hasRequiredSettings = computed(() => platformSettings.value.some(item => item.fields.some(field => field.required)))
const history = computed(() => jobs.value.filter(job => job.action === 'upload-video'))
const orderedHistory = computed(() => [
  ...history.value.filter(job => job.state === 'running'),
  ...history.value.filter(job => job.state === 'queued').reverse(),
  ...history.value.filter(job => !['running', 'queued'].includes(job.state)),
])
const queueCount = computed(() => history.value.filter(job => job.state === 'queued').length)
const selected = computed(() => history.value.find(job => job.id === selectedId.value) || orderedHistory.value[0])
const busy = computed(() => checking.value || jobs.value.some(job => ['running', 'queued'].includes(job.state)))

function platformLabel(key) { return options.value.find(item => item.key === key)?.label || key }
function supports(key) { return options.value.some(item => platforms.value.includes(item.key) && item.video.fields.some(field => field.key === key)) }
function fileSize(file) { return (file.size / 1024 ** 2).toFixed(1) + ' MiB' }

watch(platforms, keys => {
  for (const key of keys) {
    if (settings[key]) continue
    const fields = options.value.find(item => item.key === key)?.video.fields || []
    settings[key] = Object.fromEntries(fields.map(field => [
      field.key, field.kind === 'browser' ? (field.default === false ? 'headed' : 'headless') : field.default ?? '',
    ]))
  }
}, { flush: 'sync' })

function selectMedia(kind, file) {
  if (!file) return
  const selected = kind === 'video' ? video : cover
  const url = kind === 'video' ? videoUrl : coverUrl
  if (url.value) URL.revokeObjectURL(url.value)
  if (kind === 'video') {
    videoPreviewError.value = false
    duration.value = null
  }
  selected.value = file
  url.value = URL.createObjectURL(file)
}

function readVideoDuration(event) {
  const seconds = event.target.duration
  duration.value = Number.isFinite(seconds) && seconds > 0 ? seconds : null
}

function formatDuration(seconds) {
  if (!seconds) return '时长未知'
  const total = Math.floor(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor(total / 60) % 60
  const remainder = String(total % 60).padStart(2, '0')
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remainder}` : `${minutes}:${remainder}`
}

function clearCover() {
  if (coverUrl.value) URL.revokeObjectURL(coverUrl.value)
  cover.value = null
  coverUrl.value = ''
  document.getElementById('video-cover').value = ''
}

function setPlatformFile(platform, key, file) {
  extraFiles[`file.${platform}.${key}`] = file
}

async function refreshDetail() {
  const id = selected.value?.id
  if (!id) return
  const { data } = await axios.get(`${api}/jobs/${id}`)
  if (selected.value?.id === id) detail.value = data
}

async function refresh() {
  if (refreshing) return
  refreshing = true
  const current = revision
  try {
    const [{ data: list }, { data: maintenance }] = await Promise.all([
      axios.get(api + '/jobs'), axios.get(api + '/account-maintenance'),
    ])
    accounts.value = maintenance.accounts
    checking.value = maintenance.checking
    groups.value = [{ id: 0, name: '未分组' }, ...maintenance.groups]
    if (current === revision) jobs.value = list
    await refreshDetail()
    loadError.value = ''
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法加载账号或任务状态'
  } finally {
    refreshing = false
  }
}

watch(() => selected.value?.id, () => {
  if (detail.value?.id !== selected.value?.id) detail.value = null
  refreshDetail().catch(() => {})
})

async function cancelJob(job) {
  if (cancelling.value) return
  cancelling.value = job.id
  queueError.value = ''
  try {
    await ElMessageBox.confirm(`取消排队中的「${job.title}」？`, '取消排队', {
      confirmButtonText: '取消任务', cancelButtonText: '保留任务', type: 'warning',
    })
    const { data } = await axios.post(`${api}/video-batches/${job.id}/cancel`, null, {
      headers: { 'X-SAU-Web': '1' },
    })
    revision++
    jobs.value = jobs.value.map(item => item.id === data.id ? data : item)
    if (selected.value?.id === data.id) detail.value = data
  } catch (cause) {
    if (cause instanceof Error) {
      queueError.value = cause.response?.data?.error || cause.message
      await refresh()
    }
  } finally {
    cancelling.value = ''
  }
}

async function submit() {
  if (submitting.value) return
  error.value = ''
  if (!platforms.value.length || !groupIds.value.length || missingPlatforms.value.length) {
    error.value = '请选择发布平台，以及每个平台都有账号的分组'
    return
  }
  if (!video.value || !title.value.trim()) {
    error.value = '请上传视频并填写标题'
    return
  }
  if (platforms.value.includes('bilibili') && !description.value.trim()) {
    error.value = '哔哩哔哩需要填写简介'
    return
  }
  if (platforms.value.includes('dayu') && !cover.value) {
    error.value = '大鱼号需要上传封面'
    return
  }
  const advanced = {}
  for (const item of platformSettings.value) {
    advanced[item.key] = {}
    for (const field of item.fields) {
      const value = settings[item.key][field.key]
      if (field.required && !value && value !== 0) {
        advancedOpen.value = true
        error.value = `${item.label}需要填写${fieldLabels[field.key] || field.flag}`
        return
      }
      advanced[item.key][field.key] = field.kind === 'schedule' && value ? value.replace('T', ' ') : value
    }
  }
  const data = new FormData()
  data.append('config', JSON.stringify({
    platforms: platforms.value,
    groups: groupIds.value,
    duration: duration.value,
    targets: targets.value.map(({ platform, alias }) => [platform, alias]),
    shared: { title: title.value.trim(), desc: description.value, declaration: declaration.value.trim(), collection: collection.value.trim() },
    advanced,
  }))
  data.append('video', video.value)
  if (cover.value) data.append('cover', cover.value)
  for (const [key, file] of Object.entries(extraFiles)) {
    if (file && platforms.value.includes(key.split('.')[1])) data.append(key, file)
  }
  submitting.value = true
  try {
    await ElMessageBox.confirm(
      `将把「${title.value.trim()}」提交到 ${targets.value.length} 个账号。请确认发布范围。`,
      '确认批量发布', { type: 'warning', confirmButtonText: '确认提交', cancelButtonText: '取消' },
    )
    data.append('confirmed', '1')
    progress.value = '正在上传素材…'
    const { data: job } = await axios.post(api + '/video-batches', data, {
      headers: { 'X-SAU-Web': '1' },
      onUploadProgress: ({ progress: ratio }) => {
        if (ratio != null) progress.value = ratio >= 1 ? '素材已传输，等待服务器接收…' : `正在上传素材 ${Math.floor(ratio * 100)}%`
      },
    })
    revision++
    jobs.value = [job, ...jobs.value.filter(item => item.id !== job.id)]
    selectedId.value = job.id
    detail.value = job
  } catch (cause) {
    if (cause instanceof Error) error.value = cause.response?.data?.error || cause.message
  } finally {
    submitting.value = false
    progress.value = ''
  }
}

onMounted(async () => {
  try {
    const { data } = await axios.get(api + '/catalog')
    options.value = data.flatMap(item => {
      const configuration = item.actions.find(action => action.key === 'upload-video')
      return configuration ? [{ key: item.key, label: item.label, video: configuration }] : []
    })
    await refresh()
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法加载发布平台'
  } finally {
    loading.value = false
  }
  if (!disposed) timer = setInterval(refresh, 3000)
})
onUnmounted(() => {
  disposed = true
  clearInterval(timer)
  for (const url of [videoUrl.value, coverUrl.value]) if (url) URL.revokeObjectURL(url)
})
</script>

<style scoped>
.video-workspace { max-width: 1540px; margin: 0 auto; color: #182433; --line: #e0e7ed; --accent: #155965; --muted: #526677; }
.page-heading { display: flex; justify-content: space-between; align-items: end; gap: 16px; margin: 2px 0 24px; }
h1 { font-size: clamp(28px, 3vw, 42px); font-weight: 720; letter-spacing: -.045em; margin: 0 0 6px; }
.page-heading p, .drop-zone span, .file-meta small { color: var(--muted); font-size: 13px; }
.account-link, .replace { color: var(--accent); text-decoration: none; cursor: pointer; font-size: 13px; }
.account-link { display: inline-flex; gap: 4px; align-items: center; white-space: nowrap; }
.surface { background: white; border: 1px solid var(--line); border-radius: 16px; padding: clamp(16px, 2.5vw, 28px); box-shadow: 0 4px 16px #15294208; }
.targeting { margin-bottom: 16px; background: #f2f8f8; }
.target-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 20px; }
.target-fields label, .field > span, .media-field > label:first-child { font-weight: 650; font-size: 13px; }
.target-fields :deep(.el-select__wrapper) { min-height: 42px; background: #fff; }
.target-summary { display: flex; gap: 14px; margin-top: 13px; color: var(--accent); font-size: 13px; }
.target-summary summary { cursor: pointer; }
.target-list, .batch-results { list-style: none; padding: 0; display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 0; }
.target-list li, .batch-results li { background: #edf4f4; padding: 5px 9px; border-radius: 7px; }
.target-list span, .missing, b { color: #a03d35; }
.compose-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr); gap: 16px; align-items: start; }
.section-heading { display: flex; align-items: center; justify-content: space-between; margin-bottom: 15px; }
h2 { margin: 0; font-size: 18px; font-weight: 700; }
.field { display: grid; gap: 7px; min-width: 0; }
.details-panel > .field + .field { margin-top: 18px; }
.secondary-fields, .media-fields, .settings-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.secondary-fields { border-top: 1px solid var(--line); margin-top: 22px; padding-top: 17px; }
.media-field { min-width: 0; display: grid; align-content: start; gap: 7px; }
.file-input { position: absolute; width: 1px; height: 1px; opacity: 0; }
.file-input:focus-visible + :is(.drop-zone, .preview) { outline: 2px solid var(--accent); outline-offset: 2px; }
.drop-zone, .preview { position: relative; display: grid; place-content: center; justify-items: center; gap: 8px; box-sizing: border-box; width: 100%; min-height: 152px; aspect-ratio: 4 / 3; border-radius: 12px; overflow: hidden; }
.drop-zone { background: #f6f9fb; border: 1px dashed #9eb8c2; cursor: pointer; padding: 12px; text-align: center; }
.drop-zone:hover { border-color: var(--accent); background: #edf7f7; }
.drop-zone .el-icon { color: var(--accent); font-size: 24px; }
.drop-zone strong { font-size: 13px; }
.preview { background: #182433; }
.preview video, .preview img { position: absolute; inset: 0; display: block; width: 100%; height: 100%; object-fit: contain; }
.preview-message { padding: 0 12px; color: #e5edf3; font-size: 13px; text-align: center; }
.file-meta { display: flex; min-width: 0; gap: 7px; align-items: center; font-size: 12px; }
.file-meta > span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.replace { border: 0; background: none; padding: 0; white-space: nowrap; }
.advanced { margin-top: 16px; }
.advanced > summary { font-weight: 650; cursor: pointer; }
.advanced > summary span { font-weight: 400; color: var(--muted); margin-left: 8px; font-size: 12px; }
.platform-settings { border-top: 1px solid var(--line); margin-top: 14px; padding-top: 11px; }
h3 { font-size: 14px; margin: 0 0 10px; }
.datetime, .setting-file { width: 100%; min-height: 30px; font: inherit; }
.publish-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; justify-content: space-between; margin: 18px 0 22px; color: var(--muted); font-size: 13px; }
.publish-bar :deep(.el-alert) { flex-basis: 100%; }
.publish-bar :deep(.el-button--primary) { --el-button-bg-color: #155965; --el-button-border-color: #155965; --el-button-hover-bg-color: #1a6c77; }
.history-list { display: flex; flex-wrap: wrap; gap: 8px; }
.history-item { display: flex; align-items: center; gap: 5px; min-width: 0; }
.history-item button { display: inline-flex; flex-wrap: wrap; gap: 6px; align-items: center; text-align: left; min-width: 0; }
.history-item small { color: var(--muted); }
.task-media { display: flex; flex-wrap: wrap; align-items: start; gap: 14px; margin-top: 14px; }
.task-media video { display: block; width: min(260px, 100%); aspect-ratio: 16 / 9; object-fit: contain; border-radius: 8px; background: #182433; }
.task-media p { color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.history-list button { padding: 7px 10px; background: white; border: 1px solid var(--line); border-radius: 8px; color: inherit; cursor: pointer; }
.history-list button[aria-pressed=true] { background: #edf7f7; border-color: var(--accent); }
.batch-results { font-size: 13px; }
.job-log { margin-bottom: 0; max-height: 340px; overflow: auto; padding: 14px; border-radius: 8px; background: #182433; color: #f2f7fa; white-space: pre-wrap; }
@media (max-width: 900px) { .compose-grid { grid-template-columns: 1fr; } .media-panel { grid-row: 1; } }
@media (max-width: 535px) {
  .page-heading { align-items: start; flex-direction: column; gap: 8px; }
  .target-fields, .secondary-fields, .settings-grid { grid-template-columns: 1fr; }
  .target-fields label:nth-child(2) { grid-row: 3; }
  .media-fields { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .drop-zone, .preview { min-height: 114px; }
}
</style>
