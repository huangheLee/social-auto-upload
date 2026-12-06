<template>
  <main class="note-workspace">
    <form v-loading="loading" class="compose" @submit.prevent="submit">
      <section class="writing" aria-label="作品信息">
        <el-radio-group v-model="mode" class="note-mode" aria-label="发布模式" :disabled="submitting" @change="error = ''">
          <el-radio-button value="multi">多图模式</el-radio-button>
          <el-radio-button value="article">长文模式</el-radio-button>
        </el-radio-group>
        <div class="title-row">
          <input id="note-title" v-model="title" class="document-title" aria-label="标题" placeholder="输入标题">
          <div class="title-details">
            <input v-if="!isMulti || wechatOriginalityAuthorRequired" id="note-author" v-model="author" class="document-author"
              aria-label="作者" :placeholder="wechatOriginalityAuthorRequired ? '原创声明需填写作者' : '作者（选填）'">
            <small v-if="titleRuleHints.length" class="title-rule-hint">{{ titleRuleHints.join(' · ') }}</small>
          </div>
        </div>
        <span id="note-body-label" class="visually-hidden">正文</span>
        <template v-if="isMulti">
          <textarea v-model="shortBody" class="short-body" aria-labelledby="note-body-label" aria-describedby="note-body-count"
            placeholder="输入正文" rows="6" :maxlength="shortBodyLimit" :disabled="submitting"></textarea>
          <p id="note-body-count" class="hint body-count">{{ shortBody.length }} / {{ shortBodyLimit }}</p>
        </template>
        <div v-show="!isMulti" class="editor-frame" v-file-drop="submitting || isMulti ? null : dropInlineImages">
          <div class="toolbar">
            <div class="format-actions" role="group" aria-label="正文格式">
              <button v-for="tool in tools" :key="tool.label" type="button" @mousedown.prevent
                :aria-pressed="editor?.isActive(tool.active, tool.attributes)"
                @click="tool.run(editor.chain().focus()).run()">{{ tool.label }}</button>
              <button type="button" title="选择插图，或将图片拖入正文" @mousedown.prevent @click="pickInlineImage">插图</button>
            </div>
            <div class="editor-actions">
              <el-button text native-type="button" @click="copyRichText">复制富文本</el-button>
              <el-button text native-type="button" @click="exportHtml">导出 HTML</el-button>
            </div>
          </div>
          <EditorContent :editor="editor" class="document-body" :class="{ 'is-empty': editor?.isEmpty }" />
        </div>
        <p v-if="bodyRuleHints.length" class="hint body-count">
          {{ bodyRuleHints.join(' · ') }}<template v-if="!isMulti"> · {{ articleBodyLength }} 字</template>
        </p>
        <section v-if="isMulti" class="gallery" aria-labelledby="note-images-label" v-file-drop="submitting ? null : addImages">
          <h2 id="note-images-label">作品图片 <span v-if="imagesRequired" class="required">必填</span></h2>
          <label for="note-images" class="image-picker">拖入图片，或点击选择多张图片</label>
          <input id="note-images" class="visually-hidden" type="file" :accept="imageAccept" multiple :disabled="submitting"
            @change="addImages([...$event.target.files]); $event.target.value = ''">
          <ul v-if="images.length" class="image-list">
            <li v-for="(image, index) in images" :key="image.url">
              <img :src="image.url" :alt="image.file.name">
              <el-button text native-type="button" :disabled="submitting" :aria-label="`移除 ${image.file.name}`"
                @click="removeImage(index)">移除</el-button>
            </li>
          </ul>
        </section>
        <input ref="inlinePicker" type="file" :accept="imageAccept" hidden @change="insertInlineImage">
      </section>

      <aside class="publish-sidebar" aria-label="发布设置">
        <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
        <section class="surface scope" aria-label="发布范围">
          <div class="account-picker">
            <span class="account-picker-title">发布账号* <small>按分组选择，可多选</small></span>
            <div v-if="accountGroups.length" class="account-group-list">
              <section v-for="group in accountGroups" :key="group.id" class="account-group" :aria-label="group.name">
                <h3>{{ group.name }}</h3>
                <label v-for="account in group.accounts" :key="accountKey(account)" class="account-option"
                  :class="{ 'is-invalid': account.state === 'invalid' }">
                  <input type="checkbox" :checked="selectedAccountKeys.includes(accountKey(account))"
                    :disabled="submitting || account.state === 'invalid'"
                    @change="toggleAccount(account, $event.target.checked)" />
                  <span>{{ account.alias }}</span>
                  <small v-if="account.state === 'invalid'" class="scope-status-error">登录已失效</small>
                </label>
              </section>
            </div>
            <p v-else-if="!loading && !loadError" class="scope-status scope-status-error">暂无可发布图文的账号，请先在账号集成中添加。</p>
            <p v-if="accountGroups.length && !targets.length" class="scope-status">请选择一个或多个发布账号。</p>
          </div>
          <div v-if="targets.length" class="scope-status" role="status">
            将发布到 {{ targets.length }} 个账号
            <ul class="scope-accounts">
              <li v-for="row in targets" :key="`${row.platform}/${row.alias}`">
                {{ platformLabel(row.platform) }} · {{ row.alias }}
              </li>
            </ul>
          </div>
        </section>

        <section v-if="publicationPlatforms.length" class="surface publication-settings" aria-labelledby="note-settings-label">
          <h2 id="note-settings-label">发布设置</h2>
          <fieldset v-for="item in publicationPlatforms" :key="item.key">
            <legend>{{ item.label }}</legend>
            <div v-for="field in item.fields" :key="field.key" class="scope-field"
              :class="{ 'publication-full-width': field.key === 'digest' }">
              <label :for="`note-setting-${item.key}-${field.key}`">
                {{ fieldLabels[field.key] || field.label }}
                <span v-if="field.required || field.key === 'source_declaration'" class="required">必填</span>
              </label>
              <el-select v-if="field.kind === 'select'" :id="`note-setting-${item.key}-${field.key}`"
                v-model="settings[item.key][field.key]" :teleported="false" :disabled="submitting"
                :clearable="!field.required && !field.default" placeholder="请选择">
                <el-option v-for="choice in field.choices" :key="choice" :value="choice"
                  :label="publicationChoiceLabel(field.key, choice)" />
              </el-select>
              <el-checkbox v-else-if="field.kind === 'checkbox'" :id="`note-setting-${item.key}-${field.key}`"
                v-model="settings[item.key][field.key]" :disabled="submitting" />
              <el-input v-else :id="`note-setting-${item.key}-${field.key}`" v-model="settings[item.key][field.key]"
                :type="field.key === 'digest' ? 'textarea' : 'text'" :disabled="submitting" />
              <small v-if="fieldRuleHint(field) || field.help" class="hint">{{ fieldRuleHint(field) || field.help }}</small>
            </div>
          </fieldset>
        </section>

        <section v-show="!isMulti" class="surface artwork" aria-labelledby="note-cover-label"
          v-file-drop="submitting ? null : files => setCover(files[0])">
          <h2 id="note-cover-label">封面 <span v-if="wechatCoverRequired" class="required">必填</span></h2>
          <div v-if="coverUrl" class="cover-preview"><img :src="coverUrl" alt="封面预览"></div>
          <label v-else for="note-cover" class="cover-picker">
            <el-icon><Picture /></el-icon>
            <span>拖入封面图片，或点击选择</span>
            <small>JPG · PNG · WebP · GIF</small>
          </label>
          <input id="note-cover" class="visually-hidden" type="file" :accept="imageAccept" @change="updateCover">
          <div v-if="cover" class="cover-actions">
            <label for="note-cover">更换封面</label>
            <el-button text native-type="button" @click="clearCover">移除</el-button>
          </div>
        </section>
        <section class="surface disclosure-settings" aria-label="创作声明">
          <el-checkbox v-model="declareOriginal" :disabled="submitting">声明为原创</el-checkbox>
          <el-checkbox v-model="declareAiGenerated" :disabled="submitting">内容由AI生成</el-checkbox>
        </section>
        <div class="publish-bar">
          <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
          <span v-if="progress" role="status">{{ progress }}</span>
          <el-button type="primary" native-type="submit" size="large" :loading="submitting" :disabled="!targets.length">
            {{ busy ? '加入队列' : '提交图文' }}
          </el-button>
        </div>
      </aside>
    </form>
  </main>
</template>

<script setup>
import { fieldRuleHint, publishTextError } from '../utils/publishRules'
import { computed, onActivated, onUnmounted, reactive, ref, watch } from 'vue'
import { Picture } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox, ElNotification } from 'element-plus'
import axios from 'axios'
import { useRouter } from 'vue-router'
import { openPublishQueue } from '../utils/publishQueueNotice'
import { EditorContent, useEditor } from '@tiptap/vue-3'
import StarterKit from '@tiptap/starter-kit'
import Image from '@tiptap/extension-image'
import { vFileDrop } from '../utils/fileDrop'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const router = useRouter()
const catalog = ref([])
const accounts = ref([])
const groups = ref([])
const mode = ref('article')
const isMulti = computed(() => mode.value === 'multi')
const modeAccountKeys = reactive({ article: [], multi: [] })
const selectedAccountKeys = computed({
  get: () => modeAccountKeys[mode.value],
  set: value => { modeAccountKeys[mode.value] = value },
})
const modeTitles = reactive({ article: '', multi: '' })
const title = computed({
  get: () => modeTitles[mode.value],
  set: value => { modeTitles[mode.value] = value },
})
const shortBody = ref('')
const author = ref('')
const shortBodyLimit = computed(() => {
  const limits = imageNotePlatforms.value.map(item => item.key === 'douyin' ? 1000 : 500)
  return limits.length ? Math.min(...limits) : 500
})
const articleBodyLength = ref(0)
let clipboardImages = []
let pastedHtml = false
const editor = useEditor({
  onUpdate: ({ editor }) => { articleBodyLength.value = editor.getText().trim().length },
  extensions: [
    StarterKit.configure({ heading: { levels: [2, 3] }, link: false }),
    Image.configure({ allowBase64: true, HTMLAttributes: { referrerpolicy: 'no-referrer' } }),
  ],
  editorProps: {
    attributes: { class: 'editor', role: 'textbox', 'aria-multiline': 'true', 'aria-labelledby': 'note-body-label' },
    handleDOMEvents: {
      paste(_view, event) {
        if (submitting.value) {
          event.preventDefault()
          return true
        }
        clipboardImages = [...(event.clipboardData?.files || [])].filter(imageExtension)
        pastedHtml = false
        queueMicrotask(() => { clipboardImages = []; pastedHtml = false })
        return false
      },
    },
    transformPastedHTML: preparePastedHtml,
    handlePaste() {
      if (pastedHtml || !clipboardImages.length) return false
      clipboardImages.forEach(addInlineImage)
      return true
    },
  },
})
const inlinePicker = ref()
const cover = ref()
const coverUrl = ref('')
const images = ref([])
const settings = reactive({})
const declareOriginal = ref(false)
const declareAiGenerated = ref(false)
const loading = ref(true)
const submitting = ref(false)
const loadError = ref('')
const error = ref('')
const progress = ref('')
const jobs = ref([])
const inlineImages = new Map()
let inlineId = 0
let timer
let refreshing = false
let disposed = false

const imageAccept = 'image/jpeg,image/png,image/webp,image/gif'
const sharedFields = new Set(['account', 'title', 'note', 'content_file', 'cover', 'images'])
const publicationFields = ['author', 'source_declaration', 'declaration', 'author_declaration', 'originality', 'claim_original', 'digest']
const disclosureFields = new Set(['declaration', 'author_declaration', 'originality', 'claim_original'])
const fieldLabels = {
  category: '分类',
  tags: '标签', bgm: '背景音乐', schedule: '发布时间', headless: '浏览器模式', debug: '调试模式',
  notef: '正文文本文件', theme: 'Markdown 主题', source: '来源', source_url: '来源链接', author: '作者',
  cover_indices: '正文封面序号', visibility: '可见范围', declaration: '创作声明', digest: '摘要',
  originality: '原创', claim_original: '原创', author_declaration: '创作声明', source_declaration: '内容来源声明',
  prepare_only: '仅准备', no_broadcast: '关闭群发通知', proxy: '代理地址',
  page: '公共主页', qr_timeout: '扫码等待时间（秒）', upload_timeout: '上传超时（秒）',
}
const tools = [
  { label: '段落', active: 'paragraph', run: chain => chain.setParagraph() },
  { label: '小标题', active: 'heading', attributes: { level: 2 }, run: chain => chain.toggleHeading({ level: 2 }) },
  { label: '粗体', active: 'bold', run: chain => chain.toggleBold() },
  { label: '斜体', active: 'italic', run: chain => chain.toggleItalic() },
  { label: '列表', active: 'bulletList', run: chain => chain.toggleBulletList() },
  { label: '编号', active: 'orderedList', run: chain => chain.toggleOrderedList() },
  { label: '引用', active: 'blockquote', run: chain => chain.toggleBlockquote() },
  { label: '代码', active: 'codeBlock', run: chain => chain.toggleCodeBlock() },
]
const availablePlatforms = computed(() => catalog.value.flatMap(item => {
  const action = (!isMulti.value && item.actions.find(entry => entry.key === 'upload-article'))
    || item.actions.find(entry => entry.key === 'upload-note')
  return action && accounts.value.some(row => row.platform === item.key) ? [{ ...item, action }] : []
}))
const eligibleAccounts = computed(() => accounts.value.filter(row => availablePlatforms.value.some(item => item.key === row.platform)))
const accountGroups = computed(() => groups.value.map(group => ({
  ...group, accounts: eligibleAccounts.value.filter(account => account.group_id === group.id),
})).filter(group => group.accounts.length))
function accountKey(account) { return JSON.stringify([account.platform, account.alias]) }
function toggleAccount(account, checked) {
  const key = accountKey(account)
  selectedAccountKeys.value = checked
    ? [...new Set([...selectedAccountKeys.value, key])]
    : selectedAccountKeys.value.filter(item => item !== key)
}
const targets = computed(() => eligibleAccounts.value.filter(row => selectedAccountKeys.value.includes(accountKey(row))))
const platforms = computed(() => [...new Set(targets.value.map(row => row.platform))])
const groupIds = computed(() => [...new Set(targets.value.map(row => row.group_id))])
const selectedPlatforms = computed(() => availablePlatforms.value.filter(item => platforms.value.includes(item.key)))
const imageNotePlatforms = computed(() => selectedPlatforms.value.filter(item => item.action.key === 'upload-note'))
const hasImageNotes = computed(() => imageNotePlatforms.value.length > 0)
function textRuleHints(fieldKeys, fieldLabel) {
  return selectedPlatforms.value.flatMap(item => item.action.fields
    .filter(field => fieldKeys.includes(field.key) && (field.constraints || field.customRule?.description))
    .map(field => `${item.label} · ${fieldLabel}，${fieldRuleHint(field)}`))
}
const titleRuleHints = computed(() => textRuleHints(['title'], '标题'))
const bodyRuleHints = computed(() => textRuleHints(['note', 'body'], '正文'))
const configuredPlatforms = computed(() => selectedPlatforms.value.map(item => ({
  ...item, fields: item.action.fields.filter(field => !sharedFields.has(field.key) && field.kind !== 'output'
    && field.key !== 'notef' && field.key !== 'theme'),
})).filter(item => item.fields.length))
const publicationPlatforms = computed(() => configuredPlatforms.value.map(item => ({
  ...item, fields: item.fields.filter(field => !(field.key === 'author' && !isMulti.value)
    && !(item.key === 'wechat' && ['source_declaration', 'originality', 'digest'].includes(field.key))
    && !disclosureFields.has(field.key)
    && (publicationFields.includes(field.key) || field.required)),
})).filter(item => item.fields.length))
const wechatCoverRequired = computed(() => platforms.value.includes('wechat') && !settings.wechat?.prepare_only)
const wechatOriginalityAuthorRequired = computed(() => platforms.value.includes('wechat') && declareOriginal.value)
const imagesRequired = computed(() => selectedPlatforms.value.some(item =>
  item.action.fields.some(field => field.key === 'images' && field.required)))
const busy = computed(() => jobs.value.some(job => ['running', 'queued'].includes(job.state)))
watch(selectedPlatforms, list => {
  for (const item of list) {
    settings[item.key] ??= Object.fromEntries(item.action.fields.map(field => [
      field.key, field.kind === 'browser' ? (field.default === false ? 'headed' : 'headless') : field.default ?? '',
    ]))
  }
}, { flush: 'sync' })

function platformLabel(key) { return catalog.value.find(item => item.key === key)?.label || key }
function publicationChoiceLabel(key, choice) {
  if (key !== 'originality') return String(choice)
  return { none: '不声明', original: '声明原创', repost: '转载' }[choice] || String(choice)
}
function disclosureValue(field, current) {
  const choices = field.choices || []
  if (field.key === 'claim_original') return declareOriginal.value
  if (field.key === 'originality') {
    const wanted = declareOriginal.value
      ? choices.find(choice => /原创|original/i.test(String(choice)) && !/转载|repost|reprint/i.test(String(choice)))
      : choices.find(choice => /^(none|无|不声明)$/i.test(String(choice)))
    return wanted ?? current
  }
  if (field.key === 'declaration' || field.key === 'author_declaration') {
    const wanted = declareAiGenerated.value
      ? choices.find(choice => /AI|人工智能|生成内容/i.test(String(choice)) && !/不含|非AI/i.test(String(choice)))
      : declareOriginal.value
        ? choices.find(choice => /原创|original/i.test(String(choice)) && !/转载|repost|reprint/i.test(String(choice)))
        : choices.find(choice => /^(none|无|不声明)$/i.test(String(choice)) || /不添加|无声明|不声明/.test(String(choice)))
    return wanted ?? current
  }
  return current
}
function imageExtension(file) {
  const extensions = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif' }
  if (extensions[file.type]) return extensions[file.type]
  return !file.type && file.name.match(/\.(jpe?g|png|webp|gif)$/i)?.[1].toLowerCase()
}
function validImages(files) {
  const accepted = files.filter(imageExtension)
  if (accepted.length !== files.length) ElMessage.warning('请选择 JPG、PNG、WebP 或 GIF 图片')
  return accepted
}
function updateCover(event) {
  setCover(event.target.files[0])
  event.target.value = ''
}
function setCover(file) {
  if (submitting.value || !file || !validImages([file]).length) return
  clearCover()
  cover.value = file
  coverUrl.value = URL.createObjectURL(file)
}
function addImages(files) {
  if (submitting.value) return
  images.value.push(...validImages(files).map(file => ({ file, url: URL.createObjectURL(file) })))
}
function removeImage(index) {
  URL.revokeObjectURL(images.value[index].url)
  images.value.splice(index, 1)
}
function clearImages() {
  for (const image of images.value) URL.revokeObjectURL(image.url)
  images.value = []
}
function clearCover() {
  if (coverUrl.value) URL.revokeObjectURL(coverUrl.value)
  coverUrl.value = ''
  cover.value = undefined
}
function clearInlineImages() {
  for (const asset of inlineImages.values()) {
    if (asset.url.startsWith('blob:')) URL.revokeObjectURL(asset.url)
  }
  inlineImages.clear()
}
function resetNoteDraft() {
  title.value = ''
  if (isMulti.value) {
    clearImages()
    shortBody.value = ''
  } else {
    editor.value?.commands.clearContent()
    clearCover()
    clearInlineImages()
  }
  for (const key of platforms.value) delete settings[key]
  selectedAccountKeys.value = []
  declareOriginal.value = false
  declareAiGenerated.value = false
}
function pickInlineImage() { inlinePicker.value.click() }
function insertInlineImage(event) {
  const file = event.target.files[0]
  event.target.value = ''
  if (file && !submitting.value) validImages([file]).forEach(addInlineImage)
}
function dropInlineImages(files, event) {
  if (!editor.value) return
  const accepted = validImages(files)
  if (!accepted.length) return
  const point = editor.value.view.posAtCoords({ left: event.clientX, top: event.clientY })
  if (point) editor.value.commands.setTextSelection(point.pos)
  accepted.forEach(addInlineImage)
}
function addInlineImage(file) {
  if (!editor.value || submitting.value) return
  const url = registerInlineFile(file)
  editor.value.chain().focus().setImage({ src: url, alt: file.name }).run()
}
function registerInlineFile(file) {
  const url = URL.createObjectURL(file)
  inlineImages.set(url, { id: ++inlineId, file, url })
  return url
}
function pastedImageSource(image) {
  for (const attribute of ['data-src', 'data-original', 'src']) {
    const source = image.getAttribute(attribute)?.trim() || ''
    if (inlineImages.has(source) || /^data:image\/(jpeg|png|webp|gif);base64,/i.test(source)) return source
    if (/^(https?:\/\/|\/\/)/i.test(source)) {
      try {
        const url = new URL(source, window.location.href)
        if (!url.username && !url.password) return url.href
      } catch {
        continue
      }
    }
  }
}
function preparePastedHtml(html) {
  pastedHtml = true
  const fragment = document.createElement('template')
  fragment.innerHTML = html
  const pastedImages = fragment.content.querySelectorAll('img')
  let skipped = 0
  for (const image of pastedImages) {
    let source = pastedImageSource(image)
    if (!source && clipboardImages.length) source = registerInlineFile(clipboardImages.shift())
    if (!source) {
      skipped++
      image.remove()
      continue
    }
    if (!inlineImages.has(source)) inlineImages.set(source, { id: ++inlineId, url: source })
    image.setAttribute('src', source)
    image.removeAttribute('srcset')
  }
  if (!pastedImages.length) {
    for (const file of clipboardImages) {
      const image = document.createElement('img')
      image.setAttribute('src', registerInlineFile(file))
      image.setAttribute('alt', file.name)
      fragment.content.append(image)
    }
  }
  if (skipped) ElMessage.warning(`${skipped} 张图片的剪贴板来源不可用，请下载后通过「插图」添加`)
  return fragment.innerHTML
}
async function loadInlineFile(asset) {
  if (!asset.file) {
    try {
      const blob = asset.url.startsWith('data:')
        ? await fetch(asset.url).then(response => response.blob())
        : (await axios.post(api + '/note-images/import', { url: asset.url }, {
          headers: { 'X-SAU-Web': '1' }, responseType: 'blob',
        })).data
      if (!blob.size || !imageExtension({ type: blob.type, name: '' })) throw new Error()
      asset.file = blob
    } catch {
      throw new Error(`正文图片 ${asset.id} 无法读取，请下载原图后重新插入正文`)
    }
  }
  return `image-${asset.id}.${imageExtension(asset.file)}`
}
async function documentContent() {
  const clone = document.createElement('template')
  clone.innerHTML = editor.value?.getHTML() || ''
  const text = editor.value?.getText().trim() || ''
  const files = new Map()
  for (const element of clone.content.querySelectorAll('*')) {
    const asset = element.tagName === 'IMG' ? inlineImages.get(element.getAttribute('src')) : undefined
    const alt = element.getAttribute('alt') || ''
    for (const attribute of [...element.attributes]) element.removeAttribute(attribute.name)
    if (asset) {
      const key = await loadInlineFile(asset)
      files.set(key, asset)
      element.setAttribute('alt', alt)
      element.setAttribute('src', `images/${key}`)
    } else if (element.tagName === 'IMG') {
      element.remove()
    }
  }
  return { html: clone.innerHTML, text, files }
}
async function exportHtml() {
  try {
    const { html, text, files } = await documentContent()
    if (!text && !files.size) return ElMessage.info('请先填写正文')
    const doc = document.createElement('template')
    doc.innerHTML = html
    await Promise.all([...doc.content.querySelectorAll('img')].map(img => new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => { img.setAttribute('src', reader.result); resolve() }
      reader.onerror = reject
      reader.readAsDataURL(files.get(img.getAttribute('src').slice(7)).file)
    })))
    const heading = document.createElement('title')
    heading.textContent = title.value || '图文正文'
    const url = URL.createObjectURL(new Blob([`<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">${heading.outerHTML}</head><body>${doc.innerHTML}</body></html>`], { type: 'text/html' }))
    const download = document.createElement('a')
    download.href = url
    download.download = `${(title.value.trim() || '图文正文').replace(/[\\/:*?"<>|]/g, '_')}.html`
    download.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (cause) {
    ElMessage.error(cause.message || '导出 HTML 失败')
  }
}
function copyRichText() {
  if (!editor.value || editor.value.isEmpty) return ElMessage.info('请先填写正文')
  const range = document.createRange()
  range.selectNodeContents(editor.value.view.dom)
  const current = window.getSelection()
  current.removeAllRanges()
  current.addRange(range)
  if (document.execCommand('copy')) {
    current.removeAllRanges()
    ElMessage.success('已复制富文本')
  } else {
    ElMessage.info('正文已选中，可使用键盘复制')
  }
}

async function refresh() {
  if (refreshing) return
  refreshing = true
  try {
    const [maintenance, history] = await Promise.all([axios.get(api + '/account-maintenance'), axios.get(api + '/jobs')])
    accounts.value = maintenance.data.accounts
    groups.value = [
      ...(maintenance.data.allow_ungrouped === false ? [] : [{ id: 0, name: '未分组' }]),
      ...maintenance.data.groups,
    ]
    jobs.value = history.data
    loadError.value = ''
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法读取发布账号或任务'
  } finally {
    refreshing = false
  }
}
async function submit() {
  if (submitting.value || !targets.value.length) return
  error.value = ''
  if (wechatCoverRequired.value && !cover.value) {
    error.value = '微信公众号发表必须选择封面'
    return
  }
  const body = isMulti.value ? shortBody.value.trim() : editor.value?.getText().trim()
  if (!title.value.trim() || !body) {
    error.value = hasImageNotes.value ? '请填写标题和正文，多图平台使用编辑器中填写的正文' : '请填写标题和正文'
    return
  }
  if (hasImageNotes.value && (isMulti.value ? shortBody.value.length : body.length) > shortBodyLimit.value) {
    error.value = `${imageNotePlatforms.value.map(item => item.label).join('、')}正文最多 ${shortBodyLimit.value} 字`
    return
  }
  submitting.value = true
  try {
    await submitDraft()
  } catch (cause) {
    if (cause instanceof Error) {
      const message = cause.response?.data?.error || cause.message
      if (showAuthorMappingNotification(message)) return
      error.value = message
    }
  } finally {
    progress.value = ''
    submitting.value = false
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

async function submitDraft() {
  const { html, text, files } = isMulti.value
    ? { html: '', text: shortBody.value.trim(), files: new Map() }
    : await documentContent()
  const noteImages = isMulti.value ? images.value : [cover.value, ...files.values()].filter(Boolean)
  if (wechatOriginalityAuthorRequired.value && !author.value.trim()) {
    error.value = '微信公众号声明原创时必须填写作者'
    return
  }
  if (imagesRequired.value && !noteImages.length) {
    error.value = isMulti.value ? '请至少上传一张作品图片' : '所选多图平台需要图片，请添加封面或在正文中插图'
    return
  }
  const advanced = {}
  for (const item of configuredPlatforms.value) {
    advanced[item.key] = {}
    for (const field of item.fields) {
      const value = disclosureFields.has(field.key)
        ? disclosureValue(field, settings[item.key][field.key])
        : field.key === 'author' && (!isMulti.value || item.key === 'wechat' && declareOriginal.value)
          ? author.value.trim() : settings[item.key][field.key]
      if (field.required && (value === '' || value == null)) {
        showPublishSettingsNotification(`${item.label}需要填写${fieldLabels[field.key] || field.flag}`)
        return
      }
      advanced[item.key][field.key] = field.multiple && !Array.isArray(value)
        ? String(value).split(/[\s,，]+/).filter(Boolean)
        : field.kind === 'schedule' && value ? value.replace('T', ' ') : value
    }
  }
  for (const item of selectedPlatforms.value) {
    const warning = publishTextError(item.action.fields, {
      ...advanced[item.key], title: title.value.trim(), note: text,
      images: item.action.key === 'upload-note' ? noteImages : undefined,
    })
    if (warning) {
      error.value = `${item.label}：${warning}`
      return
    }
  }
  const recipients = targets.value.map(row => [row.platform, row.alias])
  const data = new FormData()
  data.append('config', JSON.stringify({ mode: mode.value, platforms: platforms.value, groups: groupIds.value, targets: recipients,
    title: title.value, body: text, html, advanced,
    declare_original: declareOriginal.value, declare_ai_generated: declareAiGenerated.value }))
  data.append('confirmed', '1')
  if (!isMulti.value && cover.value) data.append('cover', cover.value)
  if (isMulti.value) {
    for (const image of images.value) data.append('images', image.file)
  }
  for (const [key, asset] of files) data.append('inline_images', asset.file, key)
  await ElMessageBox.confirm(recipients.map(([key, alias]) => `${platformLabel(key)} · ${alias}`).join('、'),
    `确认提交给 ${recipients.length} 个账号`, { confirmButtonText: '确认提交', cancelButtonText: '返回编辑' })
  const response = await axios.post(api + '/note-batches', data, {
    headers: { 'X-SAU-Web': '1' },
    onUploadProgress: ({ progress: fraction }) => {
      if (fraction != null) progress.value = fraction >= 1 ? '正在创建任务…' : `正在上传素材 ${Math.floor(fraction * 100)}%`
    },
  })
  const submitted = Array.isArray(response.data) ? response.data : [response.data]
  const ids = new Set(submitted.map(job => job.id))
  jobs.value = [...submitted].reverse().concat(jobs.value.filter(job => !ids.has(job.id)))
  resetNoteDraft()
  await openPublishQueue(router, 'note')
}
onActivated(async () => {
  try {
    const { data } = await axios.get(api + '/catalog')
    catalog.value = data.filter(item => item.enabled !== false)
    await refresh()
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '暂时无法读取图文发布平台'
  } finally {
    loading.value = false
  }
  if (!disposed && !timer) timer = setInterval(refresh, 3000)
})
onUnmounted(() => {
  disposed = true
  clearInterval(timer)
  clearCover()
  clearInlineImages()
  clearImages()
})
</script>

<style scoped>
.note-workspace { max-width: 1580px; margin: 0 auto; color: #232a35; }
h2 { margin: 0; font-size: 15px; }
a, .cover-actions label { color: #236555; text-decoration: none; }
.compose { display: grid; grid-template-columns: minmax(0, 1fr) minmax(260px, 340px); gap: 22px; align-items: start; }
.publish-sidebar { display: grid; gap: 12px; min-width: 0; }
.surface { background: #fff; border: 1px solid #e2e8e6; border-radius: 9px; padding: 15px; min-width: 0; }
.scope { display: grid; gap: 12px; }
.account-picker { display: grid; gap: 10px; min-width: 0; }
.account-picker-title { font-size: 14px; font-weight: 650; }
.account-picker-title small { margin-inline-start: 6px; color: #526477; font-size: 12px; font-weight: 400; }
.account-group-list { display: flex; gap: 10px; overflow-x: auto; align-items: stretch; padding-bottom: 4px; }
.account-group { flex: 0 0 auto; width: fit-content; max-width: min(320px, 70vw); min-width: 0; margin: 0; padding: 10px; border: 1px solid #e2e8e6; border-radius: 8px; }
.account-group h3 { margin: 0 0 8px; font-size: 13px; }
.account-option { display: flex; align-items: center; gap: 6px; min-height: 30px; overflow-wrap: anywhere; font-size: 13px; }
.account-option.is-invalid { color: #8b95a1; cursor: not-allowed; }
.account-option input { flex: none; margin: 0; accent-color: #236555; }
.account-option small { color: #526477; font-size: 11px; }
.publication-settings { display: grid; gap: 12px; }
.publication-full-width { grid-column: 1 / -1; }
.scope-field, .advanced-fields label { display: grid; gap: 8px; min-width: 0; }
.scope-field label, .advanced-fields label { font-size: 14px; font-weight: 650; }
.scope-status { margin: 0; color: #526477; font-size: 13px; }
.scope-accounts { margin: 5px 0 0; padding-inline-start: 18px; overflow-wrap: anywhere; }
.scope-status.scope-status-error { color: var(--el-color-danger-dark-2, #b42318); }
.writing { min-width: 0; min-height: calc(100dvh - 110px); padding: clamp(22px, 5vw, 68px); background: #fff; border: 1px solid #edf0ed; border-radius: 10px; }
.note-mode { margin-bottom: 24px; }
.title-row { display: flex; align-items: baseline; gap: 18px; min-width: 0; margin-bottom: 20px; }
.title-details { display: grid; flex: 0 1 260px; gap: 6px; min-width: 0; }
.title-rule-hint { line-height: 1.35; overflow-wrap: anywhere; }
.short-body { box-sizing: border-box; width: 100%; padding: 12px; border: 1px solid #dfe7e3; border-radius: 8px; color: inherit; font: inherit; line-height: 1.65; resize: vertical; }
.body-count { text-align: right; }
.gallery, .original-fields { display: grid; gap: 10px; }
.gallery { margin-top: 24px; }
.image-picker { padding: 20px; border: 1px dashed #93acc7; border-radius: 8px; background: #f3f7fb; color: #2e577f; text-align: center; cursor: pointer; }
.gallery:focus-within .image-picker { outline: 2px solid #6499d2; }
.image-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap: 10px; margin: 0; padding: 0; list-style: none; }
.image-list li { display: grid; justify-items: center; border: 1px solid #edf0ed; border-radius: 8px; overflow: hidden; }
.image-list img { width: 100%; aspect-ratio: 1; object-fit: contain; background: #f3f7fb; }
.document-title { flex: 1 1 auto; width: 100%; min-width: 0; padding: 0; border: 0; background: none; outline: none; color: #202721; font-family: inherit; font-weight: 700; font-size: clamp(27px, 4vw, 40px); line-height: 1.3; }
.document-title::placeholder { color: #858e89; }
.document-title:focus-visible { box-shadow: 0 1px #76aa95; }
.document-author { flex: 0 0 min(180px, 25%); min-width: 110px; padding: 4px 0; border: 0; border-bottom: 1px solid #dfe7e3; background: none; outline: none; color: #58645d; font: inherit; font-size: 15px; }
.document-author::placeholder { color: #858e89; }
.document-author:focus-visible { border-bottom-color: #76aa95; }
.editor-frame { min-width: 0; }
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; padding: 7px 0; border-block: 1px solid #edf0ee; }
.format-actions { display: flex; flex-wrap: wrap; gap: 4px; }
.format-actions button { padding: 6px 8px; border: 0; border-radius: 5px; background: transparent; color: #45514b; cursor: pointer; }
.format-actions button:hover, .format-actions button:focus-visible, .format-actions button[aria-pressed="true"] { background: #eaf4ef; color: #235e4a; }
.document-body { position: relative; }
.document-body :deep(.editor) { min-height: 360px; padding: 22px 0; overflow-wrap: anywhere; line-height: 1.85; }
.document-body :deep(.editor:focus) { outline: none; }
.document-body.is-empty::before { content: '在这里撰写正文…'; position: absolute; top: 22px; color: #717c76; pointer-events: none; }
.document-body :deep(img) { max-width: 100%; height: auto; }
.document-body :deep(blockquote) { margin-inline: 0; padding-inline-start: 13px; border-inline-start: 3px solid #84b5a5; color: #40554d; }
.editor-actions, .cover-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.editor-actions { margin-inline-start: auto; justify-content: flex-end; }
.editor-actions .el-button + .el-button { margin-inline-start: 0; }
.artwork { display: grid; gap: 13px; }
.cover-picker, .cover-preview { display: grid; place-content: center; justify-items: center; gap: 9px; aspect-ratio: 16 / 9; border-radius: 10px; overflow: hidden; background: #f3f7fb; }
.cover-picker { border: 1px dashed #93acc7; color: #2e577f; text-align: center; cursor: pointer; }
.cover-picker:hover { background: #eaf2fc; }
.cover-picker .el-icon { font-size: 30px; }
.cover-preview { display: block; }
.cover-preview img { width: 100%; height: 100%; object-fit: contain; }
.cover-actions label, summary { cursor: pointer; }
.visually-hidden { position: absolute; width: 1px; height: 1px; padding: 0; overflow: hidden; clip-path: inset(50%); }
.artwork:focus-within .cover-picker { outline: 2px solid #6499d2; }
.hint, small { margin: 0; color: #596d82; font-size: 13px; }
summary { font-weight: 650; }
.advanced-fields { display: grid; gap: 14px; margin-top: 16px; }
.is-file-over { outline: 2px dashed #6499d2; outline-offset: -2px; background: #eaf2fc; }
fieldset { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; padding: 15px; border: 1px solid #dfe7f0; border-radius: 9px; min-width: 0; }
fieldset .el-select { width: 100%; }
legend { padding: 0 8px; font-weight: 650; }
.required { color: #9b342e; font-size: 12px; }
input[type="file"], input[type="datetime-local"] { max-width: 100%; }
.publish-bar { display: grid; justify-items: end; gap: 10px; }
.publish-bar .el-alert { width: 100%; }
@media (max-width: 900px) { .compose { grid-template-columns: 1fr; } .writing { min-height: 0; } }
@media (max-width: 520px) { .scope, fieldset { grid-template-columns: 1fr; } }
</style>
