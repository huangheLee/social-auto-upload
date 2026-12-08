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
              <el-alert v-if="error" class="publish-top-error" :title="error" type="error" show-icon :closable="false" />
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

              <div class="field row-media" v-file-drop="submitting ? null : files => selectRowVideo(row, files[0])">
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
              <div class="field row-media" v-file-drop="submitting ? null : files => selectRowCover(row, files[0])">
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
            <div class="account-picker" aria-label="选择发布账号">
              <span class="account-picker-title">发布账号* <small>按分组选择，可多选</small></span>
              <div v-if="accountGroups.length" class="account-group-list">
                <section v-for="group in accountGroups" :key="group.id" class="account-group" :aria-label="group.name">
                  <h3>{{ group.name }}</h3>
                  <label v-for="account in group.accounts" :key="accountKey(account)" class="account-option"
                    :class="{ 'account-option-invalid': account.state === 'invalid' }">
                    <input type="checkbox" :checked="selectedAccountKeys.includes(accountKey(account))"
                      :disabled="submitting || account.state === 'invalid'"
                      @change="toggleAccount(account, $event.target.checked)" />
                    <span>{{ account.alias }}</span>
                    <small v-if="account.state === 'invalid'" class="missing">失效</small>
                  </label>
                </section>
              </div>
              <p v-else-if="!loading && !loadError" class="account-note">暂无可发布视频的账号，请先在账号维护中添加。</p>
              <p v-if="accountGroups.length && !targets.length" class="account-note">请选择一个或多个发布账号。</p>
            </div>
            <label class="field" for="video-collection">
              <span>合集</span>
              <el-select automatic-dropdown id="video-collection" v-model="collectionName" filterable clearable
                :disabled="submitting || !targets.length" :placeholder="targets.length ? '选择平台合集' : '请先选择发布账号'">
                <el-option v-for="name in availableCollectionNames" :key="name" :label="name" :value="name" />
              </el-select>
              <small v-if="collectionError" class="field-note missing">{{ collectionError }}</small>
              <small v-else-if="collectionName && platforms.length" class="field-note">{{ collectionSummary }}</small>
            </label>
            <label v-if="authorDeclarationOptions.length" class="field" for="video-author-declaration">
              <span>创作声明</span>
              <el-select id="video-author-declaration" v-model="unifiedAuthorDeclaration" clearable
                :disabled="submitting" placeholder="选择统一创作声明">
                <el-option v-for="value in authorDeclarationOptions" :key="value" :label="value" :value="value" />
              </el-select>
            </label>
            <label v-if="platforms.includes('zhihu')" class="field" for="video-work-declaration">
              <span>作品声明</span>
              <el-select id="video-work-declaration" v-model="workDeclaration" :disabled="submitting">
                <el-option v-for="value in workDeclarationOptions" :key="value" :label="value" :value="value" />
              </el-select>
            </label>
          </div>
          <div class="settings-grid publish-overrides">
            <div v-for="field in publishOverrideFields" :key="field.key" class="field">
              <span>{{ field.label }}</span>
              <el-radio-group v-model="publishOverrides[field.key]" :aria-label="field.label" :disabled="submitting">
                <el-radio value="yes">是</el-radio>
                <el-radio value="no">否</el-radio>
              </el-radio-group>
            </div>
          </div>
          <details v-if="advancedPlatformSettings.length || sharedAdvancedFields.length" class="advanced" :open="advancedOpen" @toggle="advancedOpen = $event.target.open">
            <summary>其他发布设置 <span v-if="hasRequiredSettings">有平台必填项</span></summary>
            <section v-if="sharedAdvancedFields.length" class="platform-settings">
              <h3>共同设置</h3>
              <div class="settings-grid">
                <label v-for="field in sharedAdvancedFields" :key="field.key" class="field" :for="`shared-${field.key}`">
                  <span>{{ fieldLabels[field.key] || field.flag }} <b v-if="field.required">*</b></span>
                  <el-date-picker v-if="field.kind === 'schedule'" :id="`shared-${field.key}`"
                    v-model="sharedAdvancedValues[field.key]" class="datetime-picker" type="datetime"
                    format="YYYY-MM-DD HH:mm" value-format="YYYY-MM-DDTHH:mm"
                    placeholder="选择日期和时间" :disabled="submitting" :clearable="true"
                    @update:model-value="setSharedAdvancedValue(field.key, $event)" />
                  <el-input v-else :id="`shared-${field.key}`" v-model="sharedAdvancedValues[field.key]"
                    :disabled="submitting" @update:model-value="setSharedAdvancedValue(field.key, $event)" />
                  <template v-if="!['schedule', 'tags'].includes(field.key)">
                    <small v-for="entry in field.entries" :key="`${entry.platform}/${entry.field.key}`"
                      class="field-note">{{ entry.platform }}：{{ fieldRuleHint(entry.field) }}</small>
                  </template>
                </label>
              </div>
            </section>
            <section v-for="item in advancedPlatformSettings" :key="item.key" class="platform-settings">
              <h3>{{ item.label }}</h3>
              <div class="settings-grid">
                <label v-for="field in item.fields" :key="field.key" class="field" :for="`${item.key}-${field.key}`">
                  <span>{{ fieldLabels[field.key] || field.flag }} <b v-if="field.required">*</b></span>
                  <el-checkbox v-if="field.kind === 'checkbox'" :id="`${item.key}-${field.key}`" v-model="settings[item.key][field.key]" />
                  <el-select v-else-if="item.key === 'bilibili' && field.key === 'tid'"
                    :id="`${item.key}-${field.key}`" v-model="settings[item.key][field.key]"
                    filterable clearable placeholder="搜索或选择哔哩哔哩分区">
                    <el-option-group v-for="group in bilibiliTidGroups" :key="group.label" :label="group.label">
                      <el-option v-for="option in group.options" :key="option.value"
                        :label="option.label" :value="option.value" />
                    </el-option-group>
                  </el-select>
                  <el-select automatic-dropdown v-else-if="field.kind === 'select' || field.kind === 'browser'" :id="`${item.key}-${field.key}`"
                    v-model="settings[item.key][field.key]" clearable>
                    <template v-if="field.kind === 'browser'">
                      <el-option label="后台运行" value="headless" />
                      <el-option label="显示浏览器" value="headed" />
                    </template>
                    <el-option v-for="choice in field.choices" :key="choice" :label="String(choice)" :value="choice" />
                  </el-select>
                  <template v-else-if="field.kind === 'file'">
                    <span class="setting-dropzone" v-file-drop="submitting ? null : files => setPlatformFile(item.key, field.key, files[0])">
                      <input :key="rows[0].id" type="file" accept="image/*" class="setting-file" :id="`${item.key}-${field.key}`"
                        :disabled="submitting" @change="setPlatformFile(item.key, field.key, $event.target.files[0])" />
                      <small class="field-note">{{ extraFiles[`file.${item.key}.${field.key}`]?.name || '拖入或选择图片' }}</small>
                    </span>
                    <small v-if="extraCoverErrors[`file.${item.key}.${field.key}`]" class="missing" role="status">
                      {{ extraCoverErrors[`file.${item.key}.${field.key}`] }}
                    </small>
                  </template>
                  <el-date-picker v-else-if="field.kind === 'schedule'" :id="`${item.key}-${field.key}`"
                    v-model="settings[item.key][field.key]" class="datetime-picker" type="datetime"
                    format="YYYY-MM-DD HH:mm" value-format="YYYY-MM-DDTHH:mm"
                    placeholder="选择日期和时间" :clearable="true" />
                  <el-input v-else :id="`${item.key}-${field.key}`" v-model="settings[item.key][field.key]"
                    :type="field.kind === 'number' ? 'number' : 'text'" :show-password="field.key === 'proxy'" />
                  <small v-if="field.rule || field.customRule?.description" class="field-note">{{ fieldRuleHint(field) }}</small>
                </label>
              </div>
            </section>
          </details>
          <small v-for="hint in sharedFieldHints" :key="hint.key" class="field-note">
            {{ hint.text }}
          </small>
          <div v-if="progress || busy" class="publish-feedback">
            <span v-if="progress" role="status">{{ progress }}</span>
            <span v-else-if="busy">{{ queueCount ? `有 ${queueCount} 个任务排队，新任务将排在队尾` : '新任务会在当前任务结束后开始' }}</span>
          </div>
        </section>
      </div>
    </form>

  </main>
</template>

<script setup>
import { computed, onActivated, onUnmounted, reactive, ref, watch } from 'vue'
import axios from 'axios'
import { useRouter } from 'vue-router'
import { Plus, UploadFilled } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox, ElNotification } from 'element-plus'
import OrderHandle from '../components/OrderHandle.vue'
import { openPublishQueue } from '../utils/publishQueueNotice'
import { fieldRuleHint, publishTextError } from '../utils/publishRules'
import { useDragOrder } from '../utils/listOrder'
import { vFileDrop } from '../utils/fileDrop'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const router = useRouter()
const options = ref([])
const accounts = ref([])
const groups = ref([])
const selectedAccountKeys = ref([])
const collectionName = ref()
const unifiedAuthorDeclaration = ref('')
const allAuthorDeclarationOptions = [
  '无需标注', '含AI生成内容', '含虚构演绎内容', '含营销信息', '个人观点，仅供参考',
]
const disabledAuthorDeclarations = ref([])
const authorDeclarationOptions = computed(() => allAuthorDeclarationOptions
  .filter(value => !disabledAuthorDeclarations.value.includes(value)))
const workDeclaration = ref('无需标注')
const workDeclarationOptions = ['无需标注', '含AI生成内容', '含虚构演绎内容', '含营销信息', '个人观点，仅供参考']
const publishOverrideFields = [
  { key: 'originality', label: '原创标识*' },
]
const defaultPublishOptions = { allow_download: 'no', originality: 'yes' }
const publishOverrides = reactive({ ...defaultPublishOptions })
const bilibiliTidGroups = [
  { label: '动画', options: [['动画（主分区）', 1], ['MAD·AMV', 24], ['MMD·3D', 25], ['短片·手书', 47], ['配音', 257], ['手办·模玩', 210], ['特摄', 86], ['动漫杂谈', 253], ['综合', 27]] },
  { label: '番剧', options: [['番剧（主分区）', 13], ['资讯', 51], ['官方延伸', 152], ['完结动画', 32], ['连载动画', 33]] },
  { label: '国创', options: [['国创（主分区）', 167], ['国产动画', 153], ['国产原创相关', 168], ['布袋戏', 169], ['资讯', 170], ['动态漫·广播剧', 195]] },
  { label: '电影', options: [['电影（主分区）', 23], ['华语电影', 147], ['欧美电影', 145], ['日本电影', 146], ['其他国家', 83]] },
  { label: '电视剧', options: [['电视剧（主分区）', 11], ['国产剧', 185], ['海外剧', 187]] },
  { label: '纪录片', options: [['纪录片（主分区）', 177], ['人文·历史', 37], ['科学·探索·自然', 178], ['军事', 179], ['社会·美食·旅行', 180]] },
  { label: '游戏', options: [['游戏', 4], ['单机游戏', 17], ['电子竞技', 171], ['手机游戏', 172], ['网络游戏', 65], ['桌游棋牌', 173], ['GMV', 121], ['音游', 136], ['Mugen', 19]] },
  { label: '鬼畜', options: [['鬼畜', 119], ['鬼畜调教', 22], ['音MAD', 26], ['人力VOCALOID', 126], ['鬼畜剧场', 216], ['教程演示', 127]] },
  { label: '音乐', options: [['音乐', 3], ['原创音乐', 28], ['翻唱', 31], ['演奏', 59], ['VOCALOID·UTAU', 30], ['音乐现场', 29], ['MV', 193], ['乐评盘点', 243], ['音乐教学', 244], ['音乐综合', 130]] },
  { label: '舞蹈', options: [['舞蹈（主分区）', 129], ['宅舞', 20], ['舞蹈综合', 154], ['舞蹈教程', 156], ['街舞', 198], ['明星舞蹈', 199], ['国风舞蹈', 200], ['手势·网红舞', 255]] },
  { label: '影视', options: [['影视', 181], ['影视杂谈', 182], ['影视剪辑', 183], ['小剧场', 85], ['预告·资讯', 184]] },
  { label: '娱乐', options: [['娱乐', 5], ['综艺', 71], ['娱乐杂谈', 241], ['粉丝创作', 242], ['明星综合', 137]] },
  { label: '知识', options: [['知识（主分区）', 36], ['科学科普', 201], ['社科·法律·心理', 124], ['人文历史', 228], ['财经商业', 207], ['校园学习', 208], ['职业职场', 209], ['设计·创意', 229], ['野生技术协会', 122]] },
  { label: '科技', options: [['科技（主分区）', 188], ['数码', 95], ['软件应用', 230], ['计算机技术', 231], ['科工机械', 232], ['极客DIY', 233]] },
  { label: '资讯', options: [['资讯', 202], ['热点', 203], ['环球', 204], ['社会', 205], ['综合', 206]] },
  { label: '美食', options: [['美食（主分区）', 211], ['美食制作', 76], ['美食侦探', 212], ['美食测评', 213], ['田园美食', 214], ['美食记录', 215]] },
  { label: '生活', options: [['生活（主分区）', 160], ['搞笑', 138], ['出行', 250], ['三农', 251], ['家居房产', 239], ['手工', 161], ['绘画', 162], ['日常', 21], ['亲子', 254]] },
  { label: '汽车', options: [['汽车（主分区）', 223], ['汽车知识科普', 258], ['赛车', 245], ['改装玩车', 246], ['新能源车', 247], ['房车', 248], ['摩托车', 240], ['购车攻略', 227], ['汽车生活', 176]] },
  { label: '时尚', options: [['时尚', 155], ['美妆护肤', 157], ['仿妆cos', 252], ['穿搭', 158], ['时尚潮流', 159]] },
  { label: '运动', options: [['运动', 234], ['篮球', 235], ['足球', 249], ['健身', 164], ['竞技体育', 236], ['运动文化', 237], ['运动综合', 238]] },
  { label: '动物圈', options: [['动物圈（主分区）', 217], ['喵星人', 218], ['汪星人', 219], ['动物二创', 220], ['野生动物', 221], ['小宠异宠', 222], ['动物综合', 75]] },
].map(group => ({ label: group.label, options: group.options.map(([label, value]) => ({ label, value })) }))
const collections = ref([])
const accountCollections = ref([])
const collectionMappings = ref([])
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
const sharedAdvancedValues = reactive({})
const extraFiles = reactive({})
const extraCoverErrors = reactive({})
const jobs = ref([])
const loading = ref(true)
const submitting = ref(false)
const advancedOpen = ref(false)
const progress = ref('')
const error = ref('')
const loadError = ref('')
const checking = ref(false)
let timer
let refreshing = false
let revision = 0
let disposed = false

const fieldLabels = {
  schedule: '定时发布', tags: '标签（逗号分隔）', thumbnail_landscape: '横版封面', thumbnail_portrait: '竖版封面',
  category: '分类 / 领域', tid: '分区', source: '转载来源', source_url: '原文链接',
  product_link: '商品链接', product_title: '商品标题', short_title: '短标题', draft: '保存为草稿',
  page: '公共主页', visibility: '可见范围', playlist: '播放列表',
  prepare_only: '仅准备', show_options: '查看平台选项', upload_timeout: '上传等待时间（秒）',
  proxy: '代理地址', headless: '浏览器模式', debug: '调试模式',
}
const availablePlatforms = computed(() => options.value.filter(item => accounts.value.some(row => row.platform === item.key)))
const eligibleAccounts = computed(() => accounts.value.filter(row => availablePlatforms.value.some(item => item.key === row.platform)))
const accountGroups = computed(() => groups.value.map(group => ({
  ...group, accounts: eligibleAccounts.value.filter(account => account.group_id === group.id),
})).filter(group => group.accounts.length))
watch(eligibleAccounts, list => {
  const selectable = new Set(list.filter(row => row.state !== 'invalid').map(accountKey))
  const retained = selectedAccountKeys.value.filter(key => selectable.has(key))
  if (retained.length !== selectedAccountKeys.value.length) selectedAccountKeys.value = retained
})
const targets = computed(() => eligibleAccounts.value.filter(row => row.state !== 'invalid'
  && selectedAccountKeys.value.includes(accountKey(row))))
const platforms = computed(() => [...new Set(targets.value.map(row => row.platform))])
const groupIds = computed(() => [...new Set(targets.value.map(row => row.group_id))])
function accountKey(account) { return JSON.stringify([account.platform, account.alias]) }
function toggleAccount(account, checked) {
  const key = accountKey(account)
  selectedAccountKeys.value = checked
    ? [...new Set([...selectedAccountKeys.value, key])]
    : selectedAccountKeys.value.filter(item => item !== key)
}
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
  && !platformCoverError.value && rows.value.length > 0 && rows.value.every(row => hasVideoSource(row) && !videoCoverError(row)))
const availableCollectionNames = computed(() => [...new Set(collections.value
  .filter(collection => groupIds.value.includes(collection.group_id))
  .map(collection => collection.name))])
watch(availableCollectionNames, names => {
  if (collectionName.value && !names.includes(collectionName.value)) collectionName.value = undefined
})
const mappedCollections = computed(() => {
  const names = new Map(accountCollections.value.map(row => [row.id, row.name]))
  const videoMappingKinds = new Map(options.value.flatMap(platform => platform.collectionKinds.includes('video')
    ? [[platform.key, platform.collectionType === 'shared' ? 'shared' : 'video']] : []))
  const sources = new Map(collections.value.filter(row => row.name === collectionName.value)
    .map(row => [row.id, row.group_id]))
  const targetGroups = new Map(targets.value.map(account => [accountKey(account), account.group_id]))
  return new Map(collectionMappings.value.filter(row => row.kind === videoMappingKinds.get(row.platform) && sources.has(row.platform_collection_id)
    && sources.get(row.platform_collection_id) === targetGroups.get(accountKey(row)))
    .map(row => [accountKey(row), names.get(row.account_collection_id)]))
})
const collectionSummary = computed(() => targets.value.map(account => {
  const name = mappedCollections.value.get(accountKey(account))
  const autoCollection = options.value.find(item => item.key === account.platform)?.video.fields
    .some(field => ['collection', 'playlist'].includes(field.key))
  const collection = name && !autoCollection ? `${name}（发布后手动归集）` : name || '未关联'
  return `${platformLabel(account.platform)} · ${account.alias}：${collection}`
}).join('；'))
const allAdvancedPlatformSettings = computed(() => options.value.filter(item => platforms.value.includes(item.key)).map(item => ({
  ...item, fields: item.video.fields.filter(field => ['schedule', 'tid', 'tags'].includes(field.key)
    || item.key === 'bilibili' && field.key === 'source')
    .map(field => item.key === 'bilibili' && field.key === 'source'
      ? { ...field, required: publishOverrides.originality === 'no' } : field),
})).filter(item => item.fields.length))
const sharedAdvancedFields = computed(() => {
  const entries = new Map()
  for (const item of allAdvancedPlatformSettings.value) {
    for (const field of item.fields) {
      const rows = entries.get(field.key) || []
      rows.push({ platform: item.label, platformKey: item.key, field })
      entries.set(field.key, rows)
    }
  }
  return [...entries.entries()].filter(([, rows]) => rows.length > 1).map(([key, rows]) => ({
    ...rows[0].field, key, required: rows.some(row => row.field.required), entries: rows,
  }))
})
const sharedAdvancedKeys = computed(() => new Set(sharedAdvancedFields.value.map(field => field.key)))
const advancedPlatformSettings = computed(() => allAdvancedPlatformSettings.value.map(item => ({
  ...item, fields: item.fields.filter(field => !sharedAdvancedKeys.value.has(field.key)),
})).filter(item => item.fields.length))
const hasRequiredSettings = computed(() => allAdvancedPlatformSettings.value.some(item => item.fields.some(field => field.required)))
const sharedFieldHints = computed(() => availablePlatforms.value.filter(item => platforms.value.includes(item.key))
  .flatMap(item => item.video.fields.filter(field => ['title', 'desc'].includes(field.key)
    && (field.constraints || field.customRule?.description))
    .map(field => ({ key: `${item.key}/${field.key}`, text: `${item.label} · ${field.label}，${fieldRuleHint(field)}` }))))
const history = computed(() => jobs.value.filter(job => job.action === 'upload-video'))
const queueCount = computed(() => history.value.reduce((sum, job) => sum
  + (job.targets?.length ? job.targets.filter(target => target.state === 'queued').length : Number(job.state === 'queued')), 0))
const busy = computed(() => checking.value || jobs.value.some(job => ['running', 'queued'].includes(job.state)))

function platformLabel(key) { return options.value.find(item => item.key === key)?.label || key }

function defaultPlatformSettings(key) {
  const fields = options.value.find(item => item.key === key)?.video.fields || []
  return Object.fromEntries(fields.map(field => [
    field.key, field.kind === 'browser' ? (field.default === false ? 'headed' : 'headless') : field.default ?? '',
  ]))
}

watch(platforms, keys => {
  for (const key of keys) settings[key] ??= defaultPlatformSettings(key)
  for (const field of sharedAdvancedFields.value) {
    if (sharedAdvancedValues[field.key] == null) {
      sharedAdvancedValues[field.key] = settings[field.entries[0].platformKey]?.[field.key] ?? ''
    }
    setSharedAdvancedValue(field.key, sharedAdvancedValues[field.key])
  }
}, { flush: 'sync' })

function setSharedAdvancedValue(fieldKey, value) {
  sharedAdvancedValues[fieldKey] = value ?? ''
  for (const item of allAdvancedPlatformSettings.value) {
    if (item.fields.some(field => field.key === fieldKey) && settings[item.key]) {
      settings[item.key][fieldKey] = sharedAdvancedValues[fieldKey]
    }
  }
}

function resetVideoDraft() {
  rows.value.forEach(releaseRow)
  rows.value = [newRow()]
  selectedRows.value.clear()
  collectionName.value = undefined
  Object.assign(publishOverrides, defaultPublishOptions)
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
  if (!file) return
  if (!file.type.startsWith('video/') && !/\.(mp4|mov|mkv|webm|m4v|avi|mpeg|mpg)$/i.test(file.name)) {
    ElMessage.warning('请选择视频文件')
    return
  }
  row.source = 'upload'
  if (row.preview) URL.revokeObjectURL(row.preview)
  row.file = file
  row.preview = URL.createObjectURL(file)
  row.previewError = false
  row.duration = null
}

function isImage(file) {
  return file.type.startsWith('image/') || /\.(jpe?g|png|webp|gif)$/i.test(file.name)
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
  const minimum = coverRule(kuaishou)?.constraints?.minimumPixels ?? 400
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
  if (file && !isImage(file)) {
    ElMessage.warning('请选择封面图片')
    return
  }
  if (file) row.coverSource = 'upload'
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

async function setPlatformFile(platform, key, file) {
  if (!file) return
  if (!isImage(file)) {
    ElMessage.warning('请选择图片文件')
    return
  }
  const fileKey = `file.${platform}.${key}`
  extraFiles[fileKey] = file
  delete extraCoverErrors[fileKey]
  if (!['thumbnail', 'thumbnail_landscape', 'thumbnail_portrait'].includes(key)) return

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
    }
    loadError.value = ''
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法加载账号或任务状态'
  } finally {
    refreshing = false
  }
}

async function submit() {
  if (submitting.value) return
  error.value = platformCoverError.value
  if (error.value) return
  if (!targets.value.length) {
    error.value = '请选择一个或多个发布账号'
    return
  }
  if (collectionName.value && !targets.value.some(account => mappedCollections.value.get(accountKey(account)))) {
    error.value = '所选合集未关联任何当前发布账号'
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
  for (const item of allAdvancedPlatformSettings.value) {
    advanced[item.key] = {}
    for (const field of item.fields) {
      const value = settings[item.key][field.key]
      if (field.required && !value && value !== 0) {
        advancedOpen.value = true
        showPublishSettingsNotification(`${item.label}需要填写${fieldLabels[field.key] || field.flag}`)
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
    platform_collection_name: collectionName.value || null,
    author_declaration: unifiedAuthorDeclaration.value,
    work_declaration: workDeclaration.value,
    publish_overrides: publishOverrides,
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
        + (collectionName.value ? ` 合集关联：${collectionSummary.value}。` : ''),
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
    resetVideoDraft()
    await openPublishQueue(router, 'video')
  } catch (cause) {
    if (cause instanceof Error) {
      const message = cause.response?.data?.error || cause.message
      if (showAuthorMappingNotification(message)) return
      error.value = message
    }
  } finally {
    submitting.value = false
    progress.value = ''
  }
}

function showAuthorMappingNotification(message) {
  if (!message.includes('统一作者声明') || !message.includes('映射')) return false
  showPublishSettingsNotification(message, '创作声明映射提醒')
  return true
}

function showPublishSettingsNotification(message, title = '发布设置提醒') {
  error.value = ''
  ElNotification({
    title, message, type: 'warning', duration: 3000,
    position: 'top-right', showClose: true,
  })
}

onActivated(async () => {
  axios.get(api + '/collections/workspace').then(({ data }) => {
    collections.value = data.platform_collections
    accountCollections.value = data.account_collections
    collectionMappings.value = data.mappings
    collectionError.value = ''
  }).catch(cause => {
    collectionError.value = cause.response?.data?.error || '加载平台合集失败'
  })
  axios.get(api + '/video-author-declaration-status').then(({ data }) => {
    disabledAuthorDeclarations.value = Object.entries(data)
      .filter(([, enabled]) => enabled === false).map(([value]) => value)
    if (!authorDeclarationOptions.value.includes(unifiedAuthorDeclaration.value)) unifiedAuthorDeclaration.value = ''
  }).catch(cause => {
    loadError.value = cause.response?.data?.error || '加载视频创作声明状态失败'
  })
  try {
    const catalogResult = await axios.get(api + '/catalog')
    const data = catalogResult.data
    options.value = data.filter(item => item.enabled !== false).flatMap(item => {
      const configuration = item.actions.find(action => action.key === 'upload-video')
      return configuration ? [{
        key: item.key, label: item.label, video: configuration,
        collectionType: item.collectionType, collectionKinds: item.collectionKinds || [],
      }] : []
    })
    await refresh()
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法加载发布平台'
  } finally {
    loading.value = false
  }
  if (!disposed && !timer) timer = setInterval(refresh, 3000)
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
.setting-dropzone { display: grid; gap: 4px; }
.is-file-over { outline: 2px dashed var(--accent); outline-offset: -2px; background: #edf7f7; }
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
.account-picker { display: grid; gap: 10px; min-width: 0; }
.account-picker-title { font-size: 14px; font-weight: 650; }
.account-picker-title small { margin-inline-start: 6px; color: var(--muted); font-size: 12px; font-weight: 400; }
.account-group-list { display: flex; gap: 10px; overflow-x: auto; align-items: stretch; padding-bottom: 4px; }
.account-group { flex: 0 0 auto; width: fit-content; max-width: min(320px, 70vw); min-width: 0; margin: 0; padding: 10px; border: 1px solid var(--line); border-radius: 9px; }
.account-group h3 { margin: 0 0 8px; font-size: 13px; }
.account-option { display: flex; align-items: center; gap: 7px; min-height: 30px; overflow-wrap: anywhere; font-size: 13px; }
.account-option input { flex: none; margin: 0; accent-color: var(--accent); }
.account-option small { color: var(--muted); font-size: 11px; }
.account-option-invalid { color: var(--el-text-color-placeholder); cursor: not-allowed; }
.account-option-invalid input { cursor: not-allowed; }
.account-option .missing { color: var(--el-text-color-placeholder); }
.selected-accounts { display: flex; align-items: center; gap: 8px; min-width: 100px; padding-inline-end: 10px; border-inline-end: 1px solid var(--line); }
.selected-accounts .account-count { white-space: nowrap; }
.target-list { min-width: 0; list-style: none; margin: 0; padding: 2px; display: flex; gap: 6px; overflow-x: auto; }
.target-list li { display: flex; flex: none; align-items: baseline; gap: 4px; padding: 4px 7px; border-radius: 7px; background: #edf4f4; font-size: 13px; white-space: nowrap; }
.missing, b { color: #a03d35; }
.section-heading { display: flex; align-items: center; justify-content: space-between; margin-bottom: 15px; }
.video-list-heading, .video-list-actions { display: flex; align-items: center; gap: 8px; }
.video-list-heading { flex-wrap: wrap; }
.video-list-actions { min-width: 0; max-width: 100%; margin-inline-start: auto; gap: clamp(14px, 1.5vw, 22px); overflow-x: auto; }
.video-list-actions :deep(.publish-top-error) { width: min(360px, 32vw); flex: none; }
.video-list-actions :deep(.el-radio-group), .video-list-actions .selected-video-count { flex: none; }
h2 { margin: 0; font-size: 18px; font-weight: 700; }
.field { display: grid; gap: 7px; min-width: 0; }
.settings-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
.publish-overrides { margin-top: 14px; }
.publish-overrides :deep(.el-radio-group) { gap: 0 14px; }
.publish-overrides :deep(.el-radio) { margin-right: 0; }
.advanced > summary { font-weight: 650; cursor: pointer; }
.advanced > summary span { font-weight: 400; color: var(--muted); margin-left: 8px; font-size: 12px; }
.platform-settings { border-top: 1px solid var(--line); margin-top: 14px; padding-top: 11px; }
h3 { font-size: 14px; margin: 0 0 10px; }
.datetime-picker { width: 100%; min-height: 40px; }
.datetime-picker :deep(.el-input__wrapper) {
  min-height: 40px;
  padding: 0 13px;
  border-radius: 10px;
  background: #f8fafc;
  box-shadow: 0 0 0 1px #dbe4ea inset;
  transition: box-shadow .18s ease, background .18s ease;
}
.datetime-picker :deep(.el-input__wrapper:hover) { background: #fff; box-shadow: 0 0 0 1px #9fb5c2 inset; }
.datetime-picker :deep(.el-input__wrapper.is-focus) { background: #fff; box-shadow: 0 0 0 2px #4a8d9a inset; }
.datetime-picker :deep(.el-input__inner) { font: inherit; font-size: 14px; }
.setting-file { width: 100%; min-height: 30px; font: inherit; }
.batch-submit { flex: none; --el-button-bg-color: #155965; --el-button-border-color: #155965; --el-button-hover-bg-color: #1a6c77; }
.publish-feedback { display: grid; gap: 8px; margin-top: 12px; color: var(--muted); font-size: 13px; }
</style>
