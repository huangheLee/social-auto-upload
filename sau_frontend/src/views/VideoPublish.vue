<template>
  <main class="video-workspace" :class="{ 'portrait-preview': previewOrientation === 'portrait' }">
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <form v-loading="loading" @submit.prevent="submit">
      <div class="publish-layout">
        <section class="surface video-rows" aria-labelledby="add-videos-heading">
          <div class="section-heading video-list-heading">
            <h2 id="add-videos-heading">添加视频</h2>
            <div class="video-list-actions">
              <div v-if="targets.length" class="selected-accounts">
                <span class="account-count">已选 {{ targets.length }} 个账号</span>
                <ul class="target-list" aria-label="已选账号" tabindex="0">
                  <li v-for="account in targets" :key="account.platform + '/' + account.alias">
                    <span class="account-platform">{{ platformLabel(account.platform) }}</span>
                    <strong>{{ account.alias }}</strong>
                    <span v-if="account.state === 'invalid'" class="missing">登录已失效</span>
                  </li>
                </ul>
              </div>
              <el-radio-group v-model="previewOrientation" aria-label="预览方向">
                <el-radio-button value="landscape">横屏</el-radio-button>
                <el-radio-button value="portrait">竖屏</el-radio-button>
              </el-radio-group>
              <el-button class="batch-submit" type="primary" size="large" native-type="submit"
                :loading="submitting" :disabled="!canSubmit">
                {{ busy ? '加入队列' : '批量发布' }}
              </el-button>
              <span v-if="selectedRows.size" class="selected-video-count" role="status">已选 {{ selectedRows.size }} 条</span>
            </div>
          </div>
          <fieldset v-for="(row, index) in rows" :key="row.id" class="video-row"
            :class="{ 'video-row-selected': selectedRows.has(row.id) }" :disabled="submitting">
            <legend class="video-row-heading">
              <template v-if="rows.length > 1">
                <input class="video-row-checkbox" type="checkbox" :checked="selectedRows.has(row.id)"
                  :aria-label="`选中视频 ${index + 1}`" @change="selectRow(row.id, $event.target.checked)" />
                <OrderHandle v-if="!submitting" :data-order-key="row.id" :label="`拖动排序视频 ${index + 1}`"
                  @dragstart="videoOrder.start($event, row.id, 'video')" @dragend="videoOrder.end"
                  @keydown="reorderWithKeyboard($event, row.id)" />
              </template>
              <span>视频 {{ index + 1 }}</span>
            </legend>
            <div class="row-fields">
              <div class="row-copy">
                <label class="field" :for="`video-title-${row.id}`">
                  <span>标题 <b>*</b></span>
                  <el-input :id="`video-title-${row.id}`" v-model="row.title" placeholder="填写作品标题" />
                </label>
                <label class="field" :for="`video-author-${row.id}`">
                  <span>作者</span>
                  <el-input :id="`video-author-${row.id}`" v-model="row.author" placeholder="填写作者（选填）" />
                </label>
              </div>
              <label class="field row-description" :for="`video-description-${row.id}`">
                <span>介绍 <b v-if="platforms.includes('bilibili')">*</b></span>
                <el-input :id="`video-description-${row.id}`" v-model="row.description" type="textarea" :rows="3"
                  placeholder="填写视频介绍" />
              </label>

              <div class="field row-media" @dragover.prevent @drop.prevent="dropRowMedia(row, $event, 'video')">
                <div class="media-heading">
                  <label :for="`video-file-${row.id}`">视频 <b>*</b></label>
                  <el-radio-group v-model="row.source" size="small" :aria-label="`视频 ${index + 1} 来源`">
                    <el-radio-button value="upload">上传</el-radio-button>
                    <el-radio-button value="url">链接</el-radio-button>
                  </el-radio-group>
                </div>
                <template v-if="row.source === 'upload'">
                  <input :id="`video-file-${row.id}`" class="media-file" type="file"
                    accept="video/*,.mp4,.mov,.mkv,.webm,.m4v,.avi,.mpeg,.mpg"
                    :aria-label="`选择第 ${index + 1} 条视频文件`"
                    @change="selectRowVideo(row, $event.target.files[0])" />
                  <div v-if="row.preview && !row.previewError" class="media-preview">
                    <video class="row-preview" :src="row.preview" controls preload="metadata"
                      @loadedmetadata="readRowDuration(row, $event)" @error="row.previewError = true" />
                    <small class="media-filename">{{ row.file?.name }}</small>
                    <label class="media-replace" :for="`video-file-${row.id}`">更换视频</label>
                  </div>
                  <label v-else class="media-dropzone" :for="`video-file-${row.id}`">
                    <el-icon aria-hidden="true"><UploadFilled /></el-icon>
                    <strong v-if="row.file" class="media-filename">{{ row.file.name }}</strong>
                    <span>{{ row.file ? '无法预览，拖入或点击更换视频' : '拖入视频文件，或点击选择' }}</span>
                    <small>MP4、MOV、MKV、WebM 等视频格式</small>
                  </label>
                </template>
                <template v-else>
                  <el-input :id="`video-file-${row.id}`" v-model="row.url" class="media-url"
                    placeholder="粘贴视频文件直链" />
                  <video v-if="previewUrl(row.url)" class="row-preview" :src="previewUrl(row.url)" controls preload="none" />
                </template>
              </div>
              <div class="field row-media" @dragover.prevent @drop.prevent="dropRowMedia(row, $event, 'cover')">
                <div class="media-heading">
                  <label :for="`video-cover-${row.id}-${row.coverSource}`">封面 <b v-if="platforms.includes('dayu')">*</b></label>
                  <el-radio-group v-model="row.coverSource" size="small" :aria-label="`视频 ${index + 1} 封面来源`">
                    <el-radio-button value="upload">上传</el-radio-button>
                    <el-radio-button value="url">链接</el-radio-button>
                  </el-radio-group>
                </div>
                <template v-if="row.coverSource === 'upload'">
                  <input :id="`video-cover-${row.id}-upload`" class="media-file" type="file"
                    accept="image/*,.jpg,.jpeg,.png,.webp,.gif"
                    :aria-label="`选择第 ${index + 1} 条视频的封面文件`"
                    @change="selectRowCover(row, $event.target.files[0])" />
                  <div v-if="row.cover" class="media-preview">
                    <img :src="row.coverPreview" alt="封面预览" class="row-preview" @load="readCoverSize(row, $event)" />
                    <div class="media-preview-actions">
                      <label class="media-replace" :for="`video-cover-${row.id}-upload`">更换封面</label>
                      <el-button size="small" text @click="clearRowCover(row)">移除封面</el-button>
                    </div>
                  </div>
                  <label v-else class="media-dropzone" :for="`video-cover-${row.id}-upload`">
                    <el-icon aria-hidden="true"><UploadFilled /></el-icon>
                    <span>拖入封面图片，或点击选择</span>
                    <small>JPG、PNG、WEBP、GIF 等图片格式</small>
                  </label>
                </template>
                <template v-else>
                  <el-input :id="`video-cover-${row.id}-url`" v-model="row.coverUrl" class="media-url"
                    placeholder="粘贴封面图片直链" />
                  <img v-if="previewUrl(row.coverUrl)" :src="previewUrl(row.coverUrl)"
                    alt="封面预览" class="row-preview" loading="lazy" @load="readCoverSize(row, $event)" />
                </template>
                <small v-if="videoCoverError(row)" class="missing" role="status">{{ videoCoverError(row) }}</small>
                <small v-else class="field-note">{{ coverSizeRequirement }}</small>
              </div>
            </div>
            <div v-if="rows.length > 1" class="row-actions">
              <el-button text type="danger" @click="removeRow(index)">移除视频</el-button>
            </div>
          </fieldset>
          <el-button class="add-video" type="primary" plain :disabled="submitting || rows.length >= 12"
            aria-label="添加视频" title="添加视频" @click="addRow">
            <el-icon><Plus /></el-icon>
          </el-button>
        </section>
        <section class="surface targeting" aria-labelledby="video-settings-heading">
          <div class="section-heading">
            <h2 id="video-settings-heading">发布设置</h2>
          </div>
          <div class="target-fields">
            <label class="field" for="video-platforms">
              <span>发布平台</span>
              <el-select automatic-dropdown id="video-platforms" v-model="platforms" multiple filterable clearable
                :disabled="!availablePlatforms.length" placeholder="选择一个或多个平台">
                <el-option v-for="item in availablePlatforms" :key="item.key" :label="item.label" :value="item.key" />
              </el-select>
            </label>
            <label class="field" for="video-groups">
              <span>账号分组</span>
              <el-select automatic-dropdown id="video-groups" v-model="groupIds" multiple filterable clearable
                :disabled="!availableGroups.length" placeholder="选择一个或多个分组">
                <el-option v-for="group in availableGroups" :key="group.id" :label="group.name" :value="group.id" />
              </el-select>
            </label>
            <label class="field" for="video-declaration">
              <span>创作声明</span>
              <el-input id="video-declaration" v-model="declaration" placeholder="填写抖音的声明选项原文" />
              <small v-if="!supports('declaration')" class="field-note">创作声明适用于抖音。</small>
            </label>
            <div v-if="platforms.includes('tencent') || platforms.includes('zhihu')" class="field">
              <span>原创标识</span>
              <el-checkbox v-if="platforms.includes('tencent') && settings.tencent"
                v-model="settings.tencent.claim_original" :disabled="submitting">
                微信视频号：声明原创
              </el-checkbox>
              <el-select v-if="platforms.includes('zhihu') && settings.zhihu" v-model="settings.zhihu.originality"
                aria-label="知乎原创标识" placeholder="选择知乎作品来源" :disabled="submitting">
                <el-option label="知乎：原创" value="original" />
                <el-option label="知乎：转载" value="reprint" />
              </el-select>
            </div>
            <label class="field" for="video-collection">
              <span>合集</span>
              <el-select automatic-dropdown id="video-collection" v-model="collectionId" filterable clearable
                :disabled="submitting" placeholder="选择本地视频合集">
                <el-option v-for="item in collections" :key="item.id" :label="item.name" :value="item.id" />
              </el-select>
              <small v-if="collectionError" class="field-note missing">{{ collectionError }}</small>
              <small v-else-if="collectionId && platforms.length" class="field-note">{{ collectionSummary }}</small>
            </label>
          </div>
          <details v-if="advancedPlatformSettings.length" class="advanced" :open="advancedOpen" @toggle="advancedOpen = $event.target.open">
            <summary>其他发布设置 <span v-if="hasRequiredSettings">有平台必填项</span></summary>
            <section v-for="item in advancedPlatformSettings" :key="item.key" class="platform-settings">
              <h3>{{ item.label }}</h3>
              <div class="settings-grid">
                <label v-for="field in item.fields" :key="field.key" class="field" :for="`${item.key}-${field.key}`">
                  <span>{{ fieldLabels[field.key] || field.flag }} <b v-if="field.required">*</b></span>
                  <el-checkbox v-if="field.kind === 'checkbox'" :id="`${item.key}-${field.key}`" v-model="settings[item.key][field.key]" />
                  <el-select automatic-dropdown v-else-if="field.kind === 'select' || field.kind === 'browser'" :id="`${item.key}-${field.key}`"
                    v-model="settings[item.key][field.key]" clearable>
                    <template v-if="field.kind === 'browser'">
                      <el-option label="后台运行" value="headless" />
                      <el-option label="显示浏览器" value="headed" />
                    </template>
                    <el-option v-for="choice in field.choices" :key="choice" :label="String(choice)" :value="choice" />
                  </el-select>
                  <template v-else-if="field.kind === 'file'">
                    <input :key="rows[0].id" type="file" accept="image/*" class="setting-file" :id="`${item.key}-${field.key}`"
                      @change="setPlatformFile(item.key, field.key, $event.target.files[0])" />
                    <small v-if="extraCoverErrors[`file.${item.key}.${field.key}`]" class="missing" role="status">
                      {{ extraCoverErrors[`file.${item.key}.${field.key}`] }}
                    </small>
                  </template>
                  <input v-else-if="field.kind === 'schedule'" type="datetime-local" class="datetime" :id="`${item.key}-${field.key}`"
                    v-model="settings[item.key][field.key]" />
                  <el-input v-else :id="`${item.key}-${field.key}`" v-model="settings[item.key][field.key]"
                    :type="field.kind === 'number' ? 'number' : 'text'" :show-password="field.key === 'proxy'" />
                  <small v-if="field.key === 'short_title' && field.rule" class="field-note">{{ field.rule }}</small>
                </label>
              </div>
            </section>
          </details>
          <div v-if="error || progress || busy" class="publish-feedback">
            <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
            <span v-if="progress" role="status">{{ progress }}</span>
            <span v-else-if="busy">{{ queueCount ? `有 ${queueCount} 个任务排队，新任务将排在队尾` : '新任务会在当前任务结束后开始' }}</span>
          </div>
          <p v-if="!loading && !loadError && !availablePlatforms.length" class="account-note">
            暂无可发布视频的账号，请先在账号维护中添加。
          </p>
          <p v-else-if="!platforms.length || !groupIds.length" class="account-note">请选择发布平台和账号分组。</p>
          <p v-else-if="missingPlatforms.length" class="account-note missing">
            所选分组没有{{ missingPlatforms.map(platformLabel).join('、') }}账号。
          </p>
        </section>
      </div>
    </form>

    <section class="surface video-queue" aria-labelledby="video-queue-heading">
      <div class="section-heading">
        <div class="publish-account-heading">
          <h2 id="video-queue-heading">发布队列</h2>
          <span v-if="taskCount" class="account-count">{{ taskCount }} 个任务</span>
        </div>
        <el-button v-if="taskCount" text @click="refresh">刷新</el-button>
      </div>
      <p v-if="!taskCount && !loading && !loadError" class="queue-empty">暂无发布任务</p>
      <el-alert v-if="queueError" :title="queueError" type="error" show-icon :closable="false" />
      <article v-for="job in orderedHistory" :key="job.id" class="published-video-row video-columns"
        :aria-label="job.title || '视频任务'">
        <section class="video-info" aria-label="视频基本信息">
          <p><strong>标题：</strong>{{ job.title || '未填写' }}</p>
          <p v-if="job.author"><strong>作者：</strong>{{ job.author }}</p>
          <p v-if="job.description" class="published-video-description"><strong>介绍：</strong>{{ job.description }}</p>
          <p v-if="job.video_name"><strong>文件：</strong>{{ job.video_name }}</p>
          <p v-if="job.duration"><strong>时长：</strong>{{ formatDuration(job.duration) }}</p>
          <p v-if="job.has_video">
            <strong>视频链接：</strong><a :href="`${api}/video-batches/${job.id}/video`"
              target="_blank" rel="noopener noreferrer">打开视频</a>
          </p>
          <ul class="video-job-targets" aria-label="发布账号">
            <li v-for="target in job.targets?.length ? job.targets : [job]" :key="`${target.platform}/${target.alias || ''}`">
              <span>{{ platformLabel(target.platform) }}{{ target.alias ? ` · ${target.alias}` : '' }}</span>
              <small>{{ states[target.state] }}</small>
              <el-button v-if="target.state === 'queued' && target.alias" type="danger" text size="small"
                :loading="cancelling === cancelTargetKey(job, target)"
                :aria-label="`取消${platformLabel(target.platform)} · ${target.alias}的排队任务`"
                @click="cancelTarget(job, target)">取消排队</el-button>
            </li>
          </ul>
        </section>
        <section class="video-job-log" aria-label="发布日志">
          <h3>发布日志</h3>
          <pre class="job-log">{{ jobDetails[job.id]?.log || '正在读取任务日志…' }}</pre>
        </section>
        <TaskBrowser :endpoint="job.state === 'running' ? `${api}/jobs/${job.id}/task-browser` : undefined"
          :placeholder="job.state === 'queued' ? '排队中，开始后显示画面' : '任务已结束'" />
      </article>
    </section>
  </main>
</template>

<script setup>
import TaskBrowser from '../components/TaskBrowser.vue'
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import axios from 'axios'
import { Plus, UploadFilled } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { globalGroupId, usePageGroupIds } from '../stores/globalGroup'
import OrderHandle from '../components/OrderHandle.vue'
import { publishTextError } from '../utils/publishRules'
import { useDragOrder } from '../utils/listOrder'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const options = ref([])
const accounts = ref([])
const groups = ref([])
const platforms = ref([])
const declaration = ref('')
const collectionId = ref()
const collections = ref([])
const collectionError = ref('')
const previewOrientation = ref('landscape')
let nextRowId = 0
function newRow() {
  return { id: nextRowId++, source: 'upload', url: '', title: '', author: '', description: '', file: null, cover: null,
    preview: '', coverSource: 'upload', coverUrl: '', coverPreview: '', coverSize: null, previewError: false, duration: null }
}
const rows = ref([newRow()])
const selectedRows = ref(new Set())
const videoOrder = useDragOrder(rows, row => row.id, reorderRows, movingRowIds)
const settings = reactive({})
const extraFiles = reactive({})
const extraCoverErrors = reactive({})
const jobs = ref([])
const jobDetails = reactive({})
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
  return groups.value.filter(group => occupied.has(group.id) || group.id === globalGroupId.value)
})
const groupIds = usePageGroupIds(availableGroups)
watch(availablePlatforms, available => {
  const selected = platforms.value.filter(key => available.some(item => item.key === key))
  if (selected.length !== platforms.value.length) platforms.value = selected
})
const targets = computed(() => accounts.value.filter(row => platforms.value.includes(row.platform) && groupIds.value.includes(row.group_id)))
const missingPlatforms = computed(() => platforms.value.filter(key => !targets.value.some(row => row.platform === key)))
const kuaishouCoverSelected = computed(() => platforms.value.includes('kuaishou'))
function coverRule(kuaishou) {
  const platform = options.value.find(item => kuaishou ? item.key === 'kuaishou' : item.key !== 'kuaishou'
    && item.video.fields.some(field => field.key === 'thumbnail'))
  return platform?.video.fields.find(field => field.key === 'thumbnail')
}
const coverSizeRequirement = computed(() => sizeRequirement(kuaishouCoverSelected.value))
const platformCoverError = computed(() => Object.entries(extraCoverErrors)
  .find(([key]) => platforms.value.includes(key.split('.')[1]))?.[1] || '')
const canSubmit = computed(() => !loading.value && !submitting.value && targets.value.length > 0
  && !missingPlatforms.value.length && !platformCoverError.value && rows.value.length > 0 && rows.value.every(row => hasVideoSource(row) && !videoCoverError(row)))
const selectedCollection = computed(() => collections.value.find(item => item.id === collectionId.value))
const mappedPlatforms = computed(() => platforms.value.filter(key => selectedCollection.value?.mappings[key]))
const collectionSummary = computed(() => platforms.value.map(key => {
  const name = selectedCollection.value?.mappings[key]
  return `${platformLabel(key)}：${name || '未关联'}`
}).join('；'))
const platformSettings = computed(() => options.value.filter(item => platforms.value.includes(item.key)).map(item => ({
  ...item, fields: item.video.fields.filter(field =>
    !common.has(field.key) && field.kind !== 'output' && !(collectionId.value && field.key === 'playlist')),
})).filter(item => item.fields.length))
const primarySettings = new Set(['claim_original', 'originality'])
const advancedPlatformSettings = computed(() => platformSettings.value.map(item => ({
  ...item, fields: item.fields.filter(field => !primarySettings.has(field.key)),
})).filter(item => item.fields.length))
const hasRequiredSettings = computed(() => advancedPlatformSettings.value.some(item => item.fields.some(field => field.required)))
const history = computed(() => jobs.value.filter(job => job.action === 'upload-video'))
const orderedHistory = computed(() => [
  ...history.value.filter(job => job.state === 'running'),
  ...history.value.filter(job => job.state === 'queued').reverse(),
  ...history.value.filter(job => !['running', 'queued'].includes(job.state)),
])
const taskCount = computed(() => history.value.reduce((sum, job) => sum + (job.targets?.length || 1), 0))
const queueCount = computed(() => history.value.reduce((sum, job) => sum
  + (job.targets?.length ? job.targets.filter(target => target.state === 'queued').length : Number(job.state === 'queued')), 0))
const busy = computed(() => checking.value || jobs.value.some(job => ['running', 'queued'].includes(job.state)))

function platformLabel(key) { return options.value.find(item => item.key === key)?.label || key }
function supports(key) { return options.value.some(item => platforms.value.includes(item.key) && item.video.fields.some(field => field.key === key)) }

function defaultPlatformSettings(key) {
  const fields = options.value.find(item => item.key === key)?.video.fields || []
  return Object.fromEntries(fields.map(field => [
    field.key, field.kind === 'browser' ? (field.default === false ? 'headed' : 'headless') : field.default ?? '',
  ]))
}

watch(platforms, keys => {
  for (const key of keys) settings[key] ??= defaultPlatformSettings(key)
}, { flush: 'sync' })

function resetVideoDraft() {
  rows.value.forEach(releaseRow)
  rows.value = [newRow()]
  selectedRows.value.clear()
  declaration.value = ''
  collectionId.value = undefined
  advancedOpen.value = false
  for (const key of Object.keys(settings)) settings[key] = defaultPlatformSettings(key)
  for (const key of Object.keys(extraFiles)) delete extraFiles[key]
  for (const key of Object.keys(extraCoverErrors)) delete extraCoverErrors[key]
}

function addRow() {
  rows.value.push(newRow())
}

function selectRow(id, selected) {
  if (selected) selectedRows.value.add(id)
  else selectedRows.value.delete(id)
}

function movingRowIds(id) {
  return selectedRows.value.has(id) ? selectedRows.value : [id]
}

function reorderRows(id, destination, after, moving = new Set(movingRowIds(id))) {
  if (submitting.value || moving.has(destination)) return
  const remaining = rows.value.filter(row => !moving.has(row.id))
  const index = remaining.findIndex(row => row.id === destination)
  if (index < 0) return
  remaining.splice(index + Number(after), 0, ...rows.value.filter(row => moving.has(row.id)))
  rows.value = remaining
}

function reorderWithKeyboard(event, id) {
  if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
  event.preventDefault()
  const forward = event.key === 'ArrowDown'
  const direction = forward ? 1 : -1
  const moving = new Set(movingRowIds(id))
  let index = rows.value.findIndex(row => row.id === id) + direction
  while (rows.value[index] && moving.has(rows.value[index].id)) index += direction
  const destination = rows.value[index]
  if (destination) reorderRows(id, destination.id, forward, moving)
}

function releaseRow(row) {
  if (row.preview) URL.revokeObjectURL(row.preview)
  if (row.coverPreview) URL.revokeObjectURL(row.coverPreview)
}

function removeRow(index) {
  const [row] = rows.value.splice(index, 1)
  selectedRows.value.delete(row.id)
  if (rows.value.length === 1) selectedRows.value.clear()
  releaseRow(row)
}

function selectRowVideo(row, file) {
  if (row.preview) URL.revokeObjectURL(row.preview)
  row.file = file || null
  row.preview = file ? URL.createObjectURL(file) : ''
  row.previewError = false
  row.duration = null
}

function dropRowMedia(row, event, type) {
  const file = event.dataTransfer.files[0]
  if (!file || submitting.value) return
  if (type === 'video') {
    if (!file.type.startsWith('video/') && !/\.(mp4|mov|mkv|webm|m4v|avi|mpeg|mpg)$/i.test(file.name)) {
      ElMessage.warning('请拖入视频文件')
      return
    }
    row.source = 'upload'
    selectRowVideo(row, file)
  } else {
    if (!file.type.startsWith('image/') && !/\.(jpe?g|png|webp|gif)$/i.test(file.name)) {
      ElMessage.warning('请拖入封面图片')
      return
    }
    row.coverSource = 'upload'
    selectRowCover(row, file)
  }
}

function clearRowCover(row) {
  selectRowCover(row)
  document.getElementById(`video-cover-${row.id}-upload`).value = ''
}

function readCoverSize(row, event) {
  const image = event.currentTarget
  row.coverSize = { source: image.getAttribute('src'), width: image.naturalWidth, height: image.naturalHeight }
}

function sizeRequirement(kuaishou) {
  return coverRule(kuaishou)?.rule || (kuaishou ? '快手封面宽和高都须大于 400 px。' : '视频封面宽和高都不能低于 400 px。')
}

function coverSizeError(width, height, kuaishou) {
  const minimum = coverRule(kuaishou)?.constraints?.minimumPixels ?? (kuaishou ? 401 : 400)
  if (width >= minimum && height >= minimum) return ''
  return `${sizeRequirement(kuaishou)} 当前为 ${width} × ${height} px。`
}

function videoCoverError(row) {
  const size = row.coverSize
  const source = row.coverSource === 'url' ? previewUrl(row.coverUrl) : row.coverPreview
  if (!size || size.source !== source) return ''
  return coverSizeError(size.width, size.height, kuaishouCoverSelected.value)
}

function selectRowCover(row, file) {
  if (row.coverPreview) URL.revokeObjectURL(row.coverPreview)
  row.cover = file || null
  row.coverPreview = file ? URL.createObjectURL(file) : ''
  row.coverSize = null
}

function readRowDuration(row, event) {
  const seconds = event.target.duration
  row.duration = Number.isFinite(seconds) && seconds > 0 ? seconds : null
}

function previewUrl(value) {
  const url = value.trim()
  return /^https?:\/\//i.test(url) ? url : ''
}

function hasVideoSource(row) {
  return row.source === 'url' ? Boolean(row.url.trim()) : Boolean(row.file)
}

function formatDuration(seconds) {
  if (!seconds) return '时长未知'
  const total = Math.floor(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor(total / 60) % 60
  const remainder = String(total % 60).padStart(2, '0')
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remainder}` : `${minutes}:${remainder}`
}

async function setPlatformFile(platform, key, file) {
  const fileKey = `file.${platform}.${key}`
  extraFiles[fileKey] = file
  delete extraCoverErrors[fileKey]
  if (!file || !['thumbnail', 'thumbnail_landscape', 'thumbnail_portrait'].includes(key)) return

  const url = URL.createObjectURL(file)
  try {
    const image = new Image()
    image.src = url
    await image.decode()
    if (extraFiles[fileKey] !== file) return
    const message = coverSizeError(image.naturalWidth, image.naturalHeight, platform === 'kuaishou')
    if (message) extraCoverErrors[fileKey] = message
  } catch {
    if (extraFiles[fileKey] === file) extraCoverErrors[fileKey] = '无法读取视频封面图片，请更换有效图片。'
  } finally {
    URL.revokeObjectURL(url)
  }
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
      if (current === revision && !disposed) jobDetails[job.id] = data
    }))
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
    groups.value = [
      ...(maintenance.allow_ungrouped === false ? [] : [{ id: 0, name: '未分组' }]),
      ...maintenance.groups,
    ]
    if (current === revision) {
      jobs.value = list
      await refreshJobDetails(current)
    }
    loadError.value = ''
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法加载账号或任务状态'
  } finally {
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

async function submit() {
  if (submitting.value) return
  error.value = platformCoverError.value
  if (error.value) return
  if (!platforms.value.length || !groupIds.value.length || missingPlatforms.value.length) {
    error.value = '请选择发布平台，以及每个平台都有账号的分组'
    return
  }
  if (collectionId.value && !mappedPlatforms.value.length) {
    error.value = '所选合集未关联任何当前发布平台'
    return
  }
  for (const [index, row] of rows.value.entries()) {
    const prefix = `第 ${index + 1} 行：`
    if (!row.title.trim() || !hasVideoSource(row)) {
      error.value = prefix + '请选择视频并填写标题'
      return
    }
    if (platforms.value.includes('bilibili') && !row.description.trim()) {
      error.value = prefix + '哔哩哔哩需要填写介绍'
      return
    }
    const coverError = videoCoverError(row)
    if (coverError) {
      error.value = prefix + coverError
      return
    }
    if (platforms.value.includes('dayu') && !(row.coverSource === 'url' ? row.coverUrl.trim() : row.cover)) {
      error.value = prefix + '大鱼号需要提供封面'
      return
    }
  }
  const advanced = {}
  for (const item of platformSettings.value) {
    advanced[item.key] = {}
    for (const field of item.fields) {
      const value = settings[item.key][field.key]
      if (field.required && !value && value !== 0) {
        if (!primarySettings.has(field.key)) advancedOpen.value = true
        error.value = `${item.label}需要填写${fieldLabels[field.key] || field.flag}`
        return
      }
      advanced[item.key][field.key] = field.kind === 'schedule' && value ? value.replace('T', ' ') : value
    }
  }
  for (const [index, row] of rows.value.entries()) {
    for (const item of options.value.filter(item => platforms.value.includes(item.key))) {
      const warning = publishTextError(item.video.fields, {
        ...advanced[item.key], title: row.title.trim(), desc: row.description,
      })
      if (warning) {
        error.value = `第 ${index + 1} 条 · ${item.label}：${warning}`
        if (item.key === 'tencent') advancedOpen.value = true
        return
      }
    }
  }
  const data = new FormData()
  data.append('config', JSON.stringify({
    platforms: platforms.value,
    groups: groupIds.value,
    targets: targets.value.map(({ platform, alias }) => [platform, alias]),
    collection_id: collectionId.value || null,
    shared: { declaration: declaration.value.trim() },
    rows: rows.value.map(row => ({
      title: row.title.trim(), author: row.author.trim(), desc: row.description,
      video_url: row.source === 'url' ? row.url.trim() : '',
      cover_url: row.coverSource === 'url' ? row.coverUrl.trim() : '',
      duration: row.source === 'upload' ? row.duration : null,
    })),
    advanced,
  }))
  rows.value.forEach((row, index) => {
    if (row.source === 'upload') data.append(`video.${index}`, row.file)
    if (row.coverSource === 'upload' && row.cover) data.append(`cover.${index}`, row.cover)
  })
  for (const [key, file] of Object.entries(extraFiles)) {
    if (file && platforms.value.includes(key.split('.')[1])) data.append(key, file)
  }
  submitting.value = true
  try {
    await ElMessageBox.confirm(
      `将把 ${rows.value.length} 条视频分别提交到 ${targets.value.length} 个账号，共 ${rows.value.length * targets.value.length} 项发布。`
        + (collectionId.value ? ` 合集关联：${collectionSummary.value}。` : ''),
      '确认批量发布', { type: 'warning', confirmButtonText: '确认提交', cancelButtonText: '取消' },
    )
    data.append('confirmed', '1')
    progress.value = '正在上传素材…'
    const { data: submitted } = await axios.post(api + '/video-batches', data, {
      headers: { 'X-SAU-Web': '1' },
      onUploadProgress: ({ progress: ratio }) => {
        if (ratio != null) progress.value = ratio >= 1 ? '素材已传输，等待服务器接收…' : `正在上传素材 ${Math.floor(ratio * 100)}%`
      },
    })
    revision++
    const ids = new Set(submitted.map(job => job.id))
    jobs.value = [...submitted].reverse().concat(jobs.value.filter(job => !ids.has(job.id)))
    for (const job of submitted) jobDetails[job.id] = job
    resetVideoDraft()
  } catch (cause) {
    if (cause instanceof Error) error.value = cause.response?.data?.error || cause.message
  } finally {
    submitting.value = false
    progress.value = ''
  }
}

onMounted(async () => {
  axios.get(api + '/collections').then(({ data }) => {
    collections.value = data.filter(item => item.kind === 'video')
  }).catch(cause => {
    collectionError.value = cause.response?.data?.error || '加载本地合集失败'
  })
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
  rows.value.forEach(releaseRow)
})
</script>

<style scoped>
.video-workspace { max-width: 1540px; margin: 0 auto; color: #182433; --line: #e0e7ed; --accent: #155965; --muted: #526677; }
.video-workspace { --preview-ratio: 16 / 9; --preview-width: 320px; }
.portrait-preview { --preview-ratio: 9 / 16; --preview-width: 180px; }
.surface { background: white; border: 1px solid var(--line); border-radius: 16px; padding: clamp(16px, 2.5vw, 28px); box-shadow: 0 4px 16px #15294208; }
.publish-layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(240px, 300px); gap: 16px; align-items: start; }
.publish-layout > * { min-width: 0; }
@media (max-width: 900px) { .publish-layout { grid-template-columns: minmax(0, 1fr); } }
.selected-video-count { color: var(--accent); font-size: 13px; }
.video-row-heading { display: flex; align-items: center; gap: 8px; padding-inline: 6px; }
.video-row-checkbox { width: 16px; height: 16px; margin: 0; accent-color: var(--accent); cursor: pointer; }
.video-row.video-row-selected { border-color: var(--accent); background: #f4fafa; }
.add-video { width: 100%; font-size: 18px; }
.video-order-preview .video-row { margin: 0; box-sizing: border-box; }
.video-row { margin: 12px 0; padding: 16px; border: 1px solid var(--line); border-radius: 12px; min-width: 0; }
.video-row legend { padding: 0 6px; font-size: 13px; font-weight: 650; }
.row-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: stretch; }
.row-copy { display: grid; gap: 7px; align-content: start; min-width: 0; }
.row-copy :deep(.el-input__wrapper) { min-height: 42px; box-sizing: border-box; }
.row-description { grid-template-rows: auto 1fr; }
.row-description :deep(.el-textarea__inner) { height: 100%; box-sizing: border-box; padding-block: 10px; resize: none; }
.row-media { align-content: start; padding: 12px; border: 1px solid var(--line); border-radius: 10px; background: #f8fafb; }
.media-heading { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 4px 8px; min-height: 28px; font-size: 13px; font-weight: 650; }
.media-dropzone { position: relative; box-sizing: border-box; display: grid; align-content: center; justify-items: center; gap: 6px; min-height: 132px; padding: 12px; border: 1px dashed #8eafb7; border-radius: 8px; background: #fff; color: var(--accent); text-align: center; cursor: pointer; }
.media-dropzone:hover, .media-dropzone:focus-within { border-color: var(--accent); background: #edf7f7; }
.row-media:has(.media-file:focus-visible) :is(.media-dropzone, .media-replace) { outline: 2px solid var(--accent); outline-offset: 2px; }
.media-preview { display: grid; justify-items: center; align-content: center; gap: 4px; min-height: 132px; padding: 8px; border: 1px solid var(--line); border-radius: 8px; background: #fff; }
.media-preview-actions { display: flex; align-items: center; gap: 8px; }
.media-replace { padding: 4px; border-radius: 4px; color: var(--accent); font-size: 13px; cursor: pointer; }
.media-replace:hover { text-decoration: underline; }
.media-dropzone .el-icon { font-size: 24px; }
.media-dropzone small { color: var(--muted); font-weight: normal; }
.media-filename { max-width: 100%; overflow-wrap: anywhere; }
.media-file { position: absolute; width: 1px; height: 1px; padding: 0; overflow: hidden; clip-path: inset(50%); }
.video-row:disabled .media-dropzone { cursor: not-allowed; }
.media-url :deep(.el-input__wrapper) { min-height: 40px; box-sizing: border-box; }
.row-preview { display: block; width: min(100%, var(--preview-width)); aspect-ratio: var(--preview-ratio); justify-self: center; border-radius: 6px; background: #eaf0f2; object-fit: contain; }
.row-actions { display: flex; justify-content: flex-end; margin-top: 8px; }
@media (max-width: 520px) { .row-fields { grid-template-columns: minmax(0, 1fr); } }
.targeting { background: #f2f8f8; }
.target-fields { display: grid; gap: 14px; }
.field > span:first-child, .field > label { font-weight: 650; font-size: 13px; }
.target-fields :deep(.el-select__wrapper) { min-height: 42px; background: #fff; }
.field-note, .account-count, .account-note, .account-platform { color: var(--muted); font-size: 13px; }
.targeting .advanced { margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line); }
.account-note { margin: 8px 0 0; }
.selected-accounts { display: flex; align-items: center; gap: 8px; min-width: 100px; padding-inline-end: 10px; border-inline-end: 1px solid var(--line); }
.selected-accounts .account-count { white-space: nowrap; }
.target-list { min-width: 0; list-style: none; margin: 0; padding: 2px; display: flex; gap: 6px; overflow-x: auto; }
.target-list li { display: flex; flex: none; align-items: baseline; gap: 4px; padding: 4px 7px; border-radius: 7px; background: #edf4f4; font-size: 13px; white-space: nowrap; }
.missing, b { color: #a03d35; }
.section-heading { display: flex; align-items: center; justify-content: space-between; margin-bottom: 15px; }
.video-list-heading, .video-list-actions { display: flex; align-items: center; gap: 8px; }
.video-list-heading { flex-wrap: wrap; }
.video-list-actions { min-width: 0; max-width: 100%; margin-inline-start: auto; gap: clamp(14px, 1.5vw, 22px); overflow-x: auto; }
.video-list-actions :deep(.el-radio-group), .video-list-actions .selected-video-count { flex: none; }
h2 { margin: 0; font-size: 18px; font-weight: 700; }
.field { display: grid; gap: 7px; min-width: 0; }
.settings-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
.advanced > summary { font-weight: 650; cursor: pointer; }
.advanced > summary span { font-weight: 400; color: var(--muted); margin-left: 8px; font-size: 12px; }
.platform-settings { border-top: 1px solid var(--line); margin-top: 14px; padding-top: 11px; }
h3 { font-size: 14px; margin: 0 0 10px; }
.datetime, .setting-file { width: 100%; min-height: 30px; font: inherit; }
.publish-account-heading { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 10px; }
.batch-submit { flex: none; --el-button-bg-color: #155965; --el-button-border-color: #155965; --el-button-hover-bg-color: #1a6c77; }
.publish-feedback { display: grid; gap: 8px; margin-top: 12px; color: var(--muted); font-size: 13px; }
.video-queue { margin-top: 16px; }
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
