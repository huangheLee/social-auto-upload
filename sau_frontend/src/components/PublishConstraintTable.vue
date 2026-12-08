<template>
  <section :aria-label="label">
    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
    <div v-for="group in visibleGroups" :key="group.key" class="field-group">
      <h3 v-if="!(props.kind === 'declarations' && group.key === 'author')" class="field-group-title">
        {{ group.label }}
        <el-button v-if="canManageSharedSettings && group.key === 'source'" size="small"
          @click="addValue(group.key)">添加平台取值</el-button>
        <el-button v-if="canManageSharedSettings && group.key === 'author' && props.kind === 'article'" size="small"
          @click="addUnifiedAuthorValue">添加平台取值</el-button>
        <el-button v-if="group.key === 'collection' && canManageSharedSettings" size="small"
          :disabled="!!loadError" @click="editRow(group.key, null, true)">添加合集</el-button>
        <el-button v-if="group.key === 'collection' && canManageSharedSettings" size="small"
          :disabled="!!loadError" @click="editCollectionOptions">维护平台合集选项</el-button>
      </h3>
      <div class="table-scroll" tabindex="0" :aria-label="group.label">
        <table class="constraint-table">
          <thead>
          <tr>
            <th scope="col">{{ group.key === 'author' || group.key === 'collection' ? '平台取值' : '发布字段' }}</th>
            <th v-if="isVideoDeclarationTable && group.key === 'author'" scope="col" class="declaration-enabled-cell">启用</th>
            <th v-for="platform in platforms" :key="platform.key" scope="col">{{ platform.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows.filter(item => groupFor(item.key) === group.key)" :key="row.key"
            :class="row.category && 'constraint-' + row.category">
            <th scope="row">{{ row.label }}</th>
            <td v-for="platform in platforms" :key="platform.key" :class="{ unavailable: !row.cells[platform.key] }">
              <template v-if="row.cells[platform.key]">
                <div v-for="(line, index) in row.cells[platform.key].lines" :key="index" class="constraint-line">{{ line }}</div>
                <el-popover v-if="row.cells[platform.key].categories.length" trigger="click" width="320" placement="bottom-start">
                  <template #reference>
                    <el-button link type="primary">查看 {{ row.cells[platform.key].categories.length }} 个分类</el-button>
                  </template>
                  <div class="category-options">{{ row.cells[platform.key].categories.join('、') }}</div>
                </el-popover>
              </template>
              <span v-else>不支持</span>
            </td>
          </tr>
          <tr v-for="entry in mappedRows(group)" :key="entry.id || entry.key"
            :class="{ 'declaration-disabled': isVideoDeclarationTable && !entry.enabled }">
            <th scope="row">
              {{ entry.sourceLabel }}
              <el-button v-if="canManageSharedSettings && entry.custom
                && !(props.kind === 'declarations' && props.declarationMode === 'video')" link type="primary"
                @click="removeValue(group.key, entry.key)">删除取值</el-button>
              <el-button v-if="group.key === 'collection' && canManageSharedSettings" link type="primary"
                @click="editRow(group.key, entry.collection, true)">编辑合集</el-button>
            </th>
            <td v-if="isVideoDeclarationTable && group.key === 'author'" class="declaration-enabled-cell">
              <el-switch size="small" :model-value="entry.enabled" :disabled="!canManageSharedSettings || saving"
                :aria-label="`${entry.sourceLabel}启用`"
                @change="setVideoDeclarationEnabled(entry.key, $event)" />
            </td>
            <td v-for="platform in platforms" :key="platform.key">
              <el-select v-if="group.key !== 'author' && canManageSharedSettings && entry.options[platform.key]?.length"
                :model-value="entry.values[platform.key] || ''" clearable
                :aria-label="`${entry.sourceLabel} 映射到 ${platform.label}`"
                @change="setMapping(group.key, entry.key, platform.key, $event)">
                <el-option v-for="option in entry.options[platform.key]" :key="option" :label="option" :value="option" />
              </el-select>
              <div v-else-if="group.key === 'author'" class="author-mapping-cell">
                <span :class="{ unavailable: !entry.options[platform.key]?.length && !entry.values[platform.key] }">
                  {{ entry.values[platform.key] || (entry.options[platform.key]?.length ? '未设置' : '不支持') }}
                </span>
                <el-dropdown v-if="canManageSharedSettings && entry.options[platform.key]?.length"
                  class="author-mapping-editor" trigger="click"
                  :aria-label="`编辑 ${entry.sourceLabel} 映射到 ${platform.label}`"
                  @command="setMapping(group.key, entry.key, platform.key, $event)">
                  <button type="button" class="edit-author-mapping"
                    :aria-label="`编辑 ${entry.sourceLabel} 映射到 ${platform.label}`"
                    :title="`编辑 ${entry.sourceLabel} 映射到 ${platform.label}`">
                    <el-icon><EditPen /></el-icon>
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item v-if="entry.values[platform.key]" command="">清除映射</el-dropdown-item>
                      <el-dropdown-item v-for="option in entry.options[platform.key]" :key="option"
                        :command="option" :disabled="option === entry.values[platform.key]">{{ option }}</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </div>
              <span v-else-if="entry.values[platform.key]">{{ entry.values[platform.key] }}</span>
              <span v-else class="unavailable">不支持</span>
            </td>
          </tr>
        </tbody>
        </table>
      </div>
    </div>

    <el-dialog :model-value="!!editing" title="编辑合集映射" width="min(540px, 94vw)"
      :before-close="done => { if (!saving) { editing = null; done() } }">
      <el-form v-if="editing" label-position="top" :disabled="saving" @submit.prevent="saveRow">
        <el-form-item label="合集名称" required>
          <el-input v-model="editing.name" maxlength="80" />
        </el-form-item>
        <el-form-item v-for="platform in platforms.filter(supportsCollection)"
          :key="platform.key" :label="platform.label">
          <el-select v-model="editing.values[platform.key]" filterable allow-create clearable
            default-first-option placeholder="选择或输入平台合集名称">
            <el-option v-for="name in collectionOptions.find(item => item.platform === platform.key)?.names || []"
              :key="name" :label="name" :value="name" />
          </el-select>
        </el-form-item>
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
        <el-button v-if="editing.id" type="danger" plain :disabled="saving" @click="removeRow">删除合集</el-button>
        <el-button :disabled="saving" @click="editing = null">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="saving" :disabled="!editing.name.trim()">保存</el-button>
      </el-form>
    </el-dialog>
    <el-dialog :model-value="!!optionsDraft" title="维护平台合集选项" width="min(480px, 94vw)"
      :before-close="done => { if (!saving) { optionsDraft = null; done() } }">
      <el-form v-if="optionsDraft" label-position="top" :disabled="saving" @submit.prevent="saveCollectionOptions">
        <el-form-item label="平台">
          <el-select :model-value="optionsDraft.platform" @change="selectCollectionPlatform">
            <el-option v-for="platform in platforms.filter(supportsCollection)" :key="platform.key"
              :label="platform.label" :value="platform.key" />
          </el-select>
        </el-form-item>
        <el-form-item label="平台合集名称">
          <el-input v-model="optionsDraft.names" type="textarea" :rows="4" placeholder="每行一个名称" />
        </el-form-item>
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
        <el-button :disabled="saving" @click="optionsDraft = null">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="saving" :disabled="!optionsDraft.platform">保存</el-button>
      </el-form>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, onActivated, ref } from 'vue'
import axios from 'axios'
import { ElMessageBox } from 'element-plus'
import { EditPen } from '@element-plus/icons-vue'
import { canManageSharedSettings } from '../stores/workspaceAccess'

const props = defineProps({
  catalog: { type: Array, required: true },
  kind: { type: String, required: true },
  declarationMode: { type: String, default: '' },
  label: { type: String, required: true },
  hiddenPlatforms: { type: Array, default: () => [] },
  hiddenGroups: { type: Array, default: () => [] },
})

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const endpoint = api + '/collections'
const config = { headers: { 'X-SAU-Web': '1' } }
const collections = ref([])
const collectionOptions = ref([])
const loadError = ref('')
const editing = ref(null)
const optionsDraft = ref(null)
const saving = ref(false)
const error = ref('')
const storageKey = `sau.platform-field-rows:${props.kind}`
const customRows = ref(readCustomRows())
const mappingKey = `sau.platform-field-mappings:${props.kind}`
const mappings = ref(readMappings())
const authorMappings = ref({})
const videoDeclarationStatus = ref({})
const isVideoDeclarationTable = computed(() => props.kind === 'declarations' && props.declarationMode === 'video')
const videoDeclarationValues = [
  '无需标注', '含AI生成内容', '含虚构演绎内容', '含营销信息', '个人观点，仅供参考',
]
const videoDeclarationOptions = {
  bilibili: ['内容无需标注', '含AI生成内容', '含虚构演绎内容', '内容含营销信息', '个人观点，仅供参考', '内容为转载', '内容为自制：未经作者允许，禁止转载'],
  kuaishou: ['内容为AI生成', '演绎情节，仅供娱乐', '个人观点，仅供参考', '素材来源于网络'],
  tencent: ['无需标注', '含AI生成内容', '内容为虛构剧情，仅供娱乐', '个人观点，仅供参考', '内容包含营销广告', '内容为自行拍摄', '内容为转载'],
  douyin: ['内容由AI生成', '内容为个人观点或见解', '内容为转载信息', '内容含营销推广信息', '虚构演绎，仅供娱乐', '无需添加自主声明'],
  xiaohongshu: ['虚构演绎，仅供娱乐', '笔记含AI合成内容', '内容包含营销广告'],
  weibo: ['含AI生成内容'],
}
const noteDeclarationValues = [
  '原创&AI生成', '原创&非AI生成', '非原创&非AI生成', '非原创&AI生成',
]
const noteDeclarationOptions = {
  wechat: ['内容由AI生成', '素材来源官方媒体/网络新闻', '内容剧情演绎，仅供娱乐', '个人观点，仅供参考', '健康医疗分享，仅供参考', '投资观点，仅供参考', '无需声明'],
  bilibili: ['是否原创', '是否使用AI'],
  kuaishou: ['内容为AI生成', '演绎情节，仅供娱乐', '个人观点，仅供参考', '素材来源于网络'],
  douyin: ['内容由AI生成', '内容为个人观点或见解', '内容为转载信息', '内容含营销推广信息', '虚构演绎，仅供娱乐', '无需添加自主声明'],
  xiaohongshu: ['虚构演绎，仅供娱乐', '笔记含AI合成内容', '内容包含营销广告'],
}

function readCustomRows() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey))
    return Array.isArray(saved) ? saved : []
  } catch {
    return []
  }
}

function readMappings() {
  try {
    return JSON.parse(localStorage.getItem(mappingKey)) || {}
  } catch {
    return {}
  }
}

const groups = [
  { key: 'base', label: '基础信息' },
  { key: 'source', label: props.kind === 'video' ? '视频来源声明*' : props.kind === 'article' ? '长文来源声明' : '图文来源声明', fields: ['source', 'source_url', 'source_declaration', 'originality', 'originality_state', 'claim_original'] },
  { key: 'author', label: props.kind === 'video' || props.kind === 'declarations' && props.declarationMode === 'video'
    ? '视频创作声明' : props.kind === 'declarations' && props.declarationMode === 'note' ? '图文创作声明' : '作者声明',
    fields: ['author_declaration', 'declaration', 'video_mark'] },
  { key: 'product', label: '商品信息', fields: ['product_link', 'product_title'] },
]
const visibleGroups = computed(() => groups.filter(group => !props.hiddenGroups.includes(group.key)
  && group.key !== 'product'
  && !(group.key === 'source' && ['video', 'note', 'article'].includes(props.kind))
  && !(group.key === 'author' && props.kind === 'article')))

function groupFor(key) {
  return groups.find(group => group.fields?.includes(key))?.key ?? 'base'
}

onActivated(async () => {
  loadError.value = ''
  try {
    const requests = []
    if (props.kind !== 'declarations') requests.push(axios.get(endpoint), axios.get(endpoint + '/platform-options'))
    const hasAuthorMappings = ['video', 'note', 'article', 'declarations'].includes(props.kind)
    if (hasAuthorMappings) requests.push(axios.get(api + '/author-declaration-mappings'))
    if (isVideoDeclarationTable.value) requests.push(axios.get(api + '/video-author-declaration-status'))
    const results = await Promise.all(requests)
    if (props.kind !== 'declarations') {
      collections.value = results[0].data.filter(row => row.kind === props.kind)
      collectionOptions.value = results[1].data.filter(row => row.kind === props.kind || row.kind === 'shared')
    }
    if (hasAuthorMappings) {
      const resultIndex = props.kind === 'declarations' ? 0 : results.length - 1
      authorMappings.value = results[resultIndex].data
    }
    if (isVideoDeclarationTable.value) videoDeclarationStatus.value = results.at(-1).data
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '加载平台字段配置失败'
  }
})

function editRow(group, row, collection = false) {
  error.value = ''
  editing.value = { group, collection, id: row?.id, name: row?.name || '', values: { ...(collection ? row?.mappings : row?.values) } }
}

function supportsCollection(platform) {
  return props.kind === 'note' || platform.fields.some(field => groupFor(field.key) === 'collection')
}

function declarationFields(group) {
  return group.key === 'source'
    ? ['source_declaration', 'source', 'source_url']
    : ['author_declaration', 'declaration', 'video_mark']
}

function mappedRows(group) {
  if (group.key === 'collection') return []
  if (group.key === 'author') {
    if (props.kind === 'declarations') {
      const mode = props.declarationMode
      const values = mode === 'note' ? ['内容由AI生成']
        : mode === 'video' ? videoDeclarationValues
          : [...new Set([...videoDeclarationValues, ...noteDeclarationValues])]
      const options = Object.fromEntries(platforms.value.map(platform => [
        platform.key,
        mode === 'note' ? noteDeclarationOptions[platform.key] || []
          : mode === 'video' ? videoDeclarationOptions[platform.key] || []
            : [...new Set([...(videoDeclarationOptions[platform.key] || []), ...(noteDeclarationOptions[platform.key] || [])])],
      ]))
      const rows = values.map(value => ({
        key: value,
        sourceLabel: value,
        values: authorMappings.value[value] || {},
        enabled: videoDeclarationStatus.value[value] !== false,
        options,
        custom: false,
      }))
      if (mode !== 'note') {
        for (const [value, mappedValues] of Object.entries(authorMappings.value)) {
          if (!values.includes(value) && !noteDeclarationValues.includes(value)) {
            rows.push({ key: value, sourceLabel: value, values: mappedValues,
              enabled: videoDeclarationStatus.value[value] !== false, options, custom: true })
          }
        }
      }
      return rows
    }
    if (props.kind === 'video') {
      const options = Object.fromEntries(platforms.value.map(platform => [
        platform.key, videoDeclarationOptions[platform.key] || [],
      ]))
      return videoDeclarationValues.map(value => ({
        key: value,
        sourceLabel: value,
        values: authorMappings.value[value] || {},
        options,
        custom: false,
      }))
    }
    if (props.kind === 'note') {
      const options = Object.fromEntries(platforms.value.map(platform => [
        platform.key, noteDeclarationOptions[platform.key] || [],
      ]))
      return noteDeclarationValues.map(value => ({
        key: value,
        sourceLabel: value,
        values: authorMappings.value[value] || {},
        options,
        custom: false,
      }))
    }
    const options = Object.fromEntries(platforms.value.map(platform => {
      const field = platform.fields.find(item => ['author_declaration', 'declaration', 'video_mark'].includes(item.key))
      return [platform.key, field?.choices || []]
    }))
    return Object.entries(authorMappings.value).map(([value, values]) => ({
      key: value, sourceLabel: value, values, options, custom: true,
    }))
  }
  if (group.key !== 'source') return []
  const fields = declarationFields(group)
  const options = Object.fromEntries(platforms.value.map(platform => {
    const field = platform.fields.find(item => fields.includes(item.key))
    return [platform.key, field?.choices || []]
  }))
  const entries = new Map()
  for (const [platform, values] of Object.entries(options)) {
    for (const value of values) {
      const key = `${platform}::${value}`
      entries.set(key, { key, sourcePlatform: platform, sourceLabel: `${platformLabel(platform)} · ${value}`,
        values: { [platform]: value }, options, custom: false })
    }
  }
  for (const item of customRows.value.filter(row => row.group === group.key)) {
    entries.set(item.id, { key: item.id, sourcePlatform: item.sourcePlatform, sourceLabel: `${platformLabel(item.sourcePlatform)} · ${item.value}`,
      values: mappings.value[group.key]?.[item.id] || { [item.sourcePlatform]: item.value }, options, custom: true })
  }
  for (const row of entries.values()) {
    row.values = { ...row.values, ...(mappings.value[group.key]?.[row.key] || {}) }
    row.values[row.sourcePlatform] = row.custom
      ? customRows.value.find(item => item.id === row.key)?.value
      : row.values[row.sourcePlatform]
  }
  return [...entries.values()]
}

function platformLabel(key) {
  return platforms.value.find(platform => platform.key === key)?.label || key
}

function persistMappings(group, key, platform, value) {
  const next = { ...mappings.value }
  const section = { ...(next[group] || {}) }
  section[key] = { ...(section[key] || {}) }
  if (value) section[key][platform] = value
  else delete section[key][platform]
  next[group] = section
  mappings.value = next
  localStorage.setItem(mappingKey, JSON.stringify(next))
}

function setMapping(group, key, platform, value) {
  if (group === 'collection') {
    const collection = collections.value.find(row => String(row.id) === key)
    if (!collection) return
    collection.mappings = { ...collection.mappings }
    if (value) collection.mappings[platform] = value
    else delete collection.mappings[platform]
    axios.put(`${endpoint}/${collection.id}`, collection, config)
      .catch(cause => { loadError.value = cause.response?.data?.error || '保存合集映射失败' })
    return
  }
  if (group === 'author') {
    const currentMappings = { ...(authorMappings.value[key] || {}) }
    if (value) currentMappings[platform] = value
    else delete currentMappings[platform]
    authorMappings.value = { ...authorMappings.value, [key]: currentMappings }
    axios.put(api + '/author-declaration-mapping', { unified_value: key, platform, value: value || '' }, config)
      .catch(async cause => {
        loadError.value = cause.response?.data?.error || '保存作者声明映射失败'
        try {
          const { data } = await axios.get(api + '/author-declaration-mappings')
          authorMappings.value = data
        } catch {
          // Keep the original save error visible if recovery read also fails.
        }
      })
    return
  }
  persistMappings(group, key, platform, value)
}

function setVideoDeclarationEnabled(value, enabled) {
  const previous = videoDeclarationStatus.value[value]
  videoDeclarationStatus.value = { ...videoDeclarationStatus.value, [value]: enabled }
  saving.value = true
  axios.put(api + '/video-author-declaration-status', { unified_value: value, enabled }, config)
    .catch(cause => {
      videoDeclarationStatus.value = { ...videoDeclarationStatus.value, [value]: previous }
      loadError.value = cause.response?.data?.error || '保存视频创作声明启用状态失败'
    })
    .finally(() => { saving.value = false })
}

function addValue(group) {
  const platform = platforms.value.find(item => declarationFields(group).some(key => item.fields.some(field => field.key === key)))
  if (!platform) return
  const value = window.prompt(`输入${platform.label}的${group === 'source' ? '来源声明' : '作者声明'}取值`)
  if (!value?.trim()) return
  const row = { id: `${platform.key}::custom::${Date.now()}`, group, sourcePlatform: platform.key, value: value.trim() }
  saveCustomRows([...customRows.value, row])
  persistMappings(group, row.id, platform.key, row.value)
}

function addUnifiedAuthorValue() {
  const value = window.prompt('输入统一发布平台的作者声明取值')
  if (!value?.trim()) return
  const label = value.trim()
  if (authorMappings.value[label]) return
  const next = { ...authorMappings.value, [label]: {} }
  saving.value = true
  axios.put(api + '/author-declaration-mappings', next, config)
    .then(({ data }) => { authorMappings.value = data })
    .catch(cause => { loadError.value = cause.response?.data?.error || '保存统一作者声明失败' })
    .finally(() => { saving.value = false })
}

function removeValue(group, key) {
  if (group === 'author') {
    const next = { ...authorMappings.value }
    delete next[key]
    saving.value = true
    axios.put(api + '/author-declaration-mappings', next, config)
      .then(({ data }) => { authorMappings.value = data })
      .catch(cause => { loadError.value = cause.response?.data?.error || '删除统一作者声明失败' })
      .finally(() => { saving.value = false })
    return
  }
  saveCustomRows(customRows.value.filter(row => row.id !== key))
  const section = { ...(mappings.value[group] || {}) }
  delete section[key]
  mappings.value = { ...mappings.value, [group]: section }
  localStorage.setItem(mappingKey, JSON.stringify(mappings.value))
}

function selectCollectionPlatform(platform) {
  const names = collectionOptions.value.find(item => item.platform === platform)?.names ?? []
  optionsDraft.value = { platform, names: names.join('\n') }
}

function editCollectionOptions() {
  error.value = ''
  selectCollectionPlatform(platforms.value.find(supportsCollection)?.key || '')
}

async function saveCollectionOptions() {
  const { platform, names } = optionsDraft.value
  if (!platform || saving.value) return
  saving.value = true
  error.value = ''
  try {
    const { data } = await axios.put(`${endpoint}/platform-options/${props.kind}/${platform}`,
      { names: names.split(/\r?\n/).map(name => name.trim()).filter(Boolean) }, config)
    collectionOptions.value = [...collectionOptions.value.filter(item => item.platform !== platform), data]
    optionsDraft.value = null
  } catch (cause) {
    error.value = cause.response?.data?.error || '保存平台合集选项失败'
  } finally {
    saving.value = false
  }
}

function saveCustomRows(rows) {
  localStorage.setItem(storageKey, JSON.stringify(rows))
  customRows.value = rows
}

async function saveRow() {
  const draft = editing.value
  const name = draft.name.trim()
  if (saving.value || !name) return
  saving.value = true
  error.value = ''
  try {
    const values = Object.fromEntries(Object.entries(draft.values)
      .map(([key, value]) => [key, value?.trim()]).filter(([, value]) => value))
    if (draft.collection) {
      const body = { kind: props.kind, name, mappings: values }
      const { data } = draft.id
        ? await axios.put(`${endpoint}/${draft.id}`, body, config)
        : await axios.post(endpoint, body, config)
      collections.value = [...collections.value.filter(row => row.id !== data.id), data]
        .sort((left, right) => left.name.localeCompare(right.name, 'zh-CN'))
    } else {
      const row = { id: draft.id || String(Date.now()), group: draft.group, name, values }
      const updated = draft.id ? customRows.value.map(item => item.id === draft.id ? row : item) : [...customRows.value, row]
      saveCustomRows(updated)
    }
    editing.value = null
  } catch (cause) {
    error.value = cause.response?.data?.error || '保存失败'
  } finally {
    saving.value = false
  }
}

async function removeRow() {
  const draft = editing.value
  if (saving.value || !draft?.id) return
  try {
    await ElMessageBox.confirm(`删除「${draft.name}」？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  saving.value = true
  try {
    if (draft.collection) {
      await axios.delete(`${endpoint}/${draft.id}`, config)
      collections.value = collections.value.filter(row => row.id !== draft.id)
    } else {
      saveCustomRows(customRows.value.filter(row => row.id !== draft.id))
    }
    editing.value = null
  } catch (cause) {
    error.value = cause.response?.data?.error || '删除失败'
  } finally {
    saving.value = false
  }
}

const imageFields = new Set(['thumbnail', 'thumbnail_landscape', 'thumbnail_portrait', 'cover', 'images'])
const internalFields = new Set(['proxy', 'upload_timeout', 'prepare_only', 'result', 'output', 'overwrite', 'debug', 'draft', 'headless'])
const platforms = computed(() => props.catalog.flatMap(platform => {
  if (props.hiddenPlatforms.includes(platform.key)) return []
  if (props.kind === 'declarations') {
    const action = platform.actions.find(action => ['upload-video', 'upload-note', 'upload-article'].includes(action.key))
    return action ? [{ key: platform.key, label: platform.label, fields: action.fields }] : []
  }
  const action = props.kind === 'video'
    ? platform.actions.find(action => action.key === 'upload-video')
    : props.kind === 'article'
      ? platform.actions.find(action => action.key === 'upload-article')
        ?? platform.actions.find(action => action.key === 'upload-note')
      : platform.actions.find(action => action.key === 'upload-note')
        ?? platform.actions.find(action => action.key === 'upload-article')
  const noteFallback = props.kind === 'article' && action?.key === 'upload-note'
  return action ? [{ key: platform.key, label: platform.label, fields: action.fields, noteFallback }] : []
}))

function charBound(value) {
  return value == null ? '' : `${value} 字`
}

function pixelBound(value) {
  return value == null ? '' : `${value} px`
}

function replacementLabel(value) {
  return value === '' ? '空文本' : JSON.stringify(value)
}

function fieldCategory(field) {
  if (field.kind === 'file' && imageFields.has(field.key)) return 'image'
  if (field.kind === 'file' && props.kind === 'video' && field.key === 'file') return 'video'
  if (field.kind === 'text' || field.constraints?.min != null || field.constraints?.max != null) return 'text'
  return ''
}

function describe(field, category) {
  const rules = field.constraints ?? {}
  const lines = [field.required ? '必填' : '选填']
  if (category === 'image') {
    const size = rules.maxBytes == null ? '' : `≤ ${rules.maxBytes / 1024 ** 2} MiB`
    for (const [label, value] of [
      ['最小宽度', pixelBound(rules.minWidth ?? rules.minimumPixels)],
      ['最小高度', pixelBound(rules.minHeight ?? rules.minimumPixels)],
      ['最大宽度', pixelBound(rules.maxWidth)],
      ['最大高度', pixelBound(rules.maxHeight)],
      ['单张文件大小', size],
    ]) {
      if (value) lines.push(`${label}：${value}`)
    }
    if (rules.maxItems != null) lines.push(`最多张数：${rules.maxItems} 张`)
  } else if (category === 'text') {
    if (rules.min != null) lines.push(`最短：${charBound(rules.min)}`)
    if (rules.max != null) lines.push(`最长：${charBound(rules.max)}`)
    if (rules.mode === 'half' || rules.mode === 'half-rounded') {
      lines.push(rules.mode === 'half-rounded' ? '单字节按半字计，向上取整' : '单字节按半字计')
    }
    const replacements = rules.replacements ?? []
    for (const [before, after] of replacements) {
      lines.push(`替换：${replacementLabel(before)} → ${replacementLabel(after)}`)
    }
    if (rules.maxWithTags != null) lines.push(`最长：${rules.maxWithTags} 字（含话题）`)
  }
  if (field.key !== 'category' && field.choices.length) lines.push(`选项：${field.choices.join('、')}`)
  if (field.customRule?.description) lines.push(field.customRule.description)
  return lines
}

function tencentVideoTitleLines(platform) {
  const alias = platform.fields.find(field => field.key === 'short_title')
  if (!alias) return null
  const rules = alias.constraints ?? {}
  return [
    `别名「${alias.label}」，${alias.required ? '必填' : '选填'}`,
    ...(rules.min == null ? [] : [`最短：${charBound(rules.min)}`]),
    ...(rules.max == null ? [] : [`最长：${charBound(rules.max)}`]),
    ...(rules.replacements ?? []).map(([before, after]) =>
      `替换：${replacementLabel(before)} → ${replacementLabel(after)}`),
  ]
}

function displayFieldLabel(key, label) {
  if (props.kind === 'article' && key === 'content_file') return '正文'
  if (props.kind === 'article' && key === 'note') return '正文'
  if (props.kind === 'note' && key === 'note') return '正文'
  if (props.kind === 'note' && key === 'images') return '内容图'
  if (props.kind === 'note' && key === 'cover') return '封面图'
  return props.kind === 'video' && ['account', 'title', 'file'].includes(key) ? `${label}*` : label
}

const rows = computed(() => {
  const byKey = new Map()
  for (const platform of platforms.value) {
    for (const field of platform.fields) {
      if (platform.noteFallback && !['title', 'note'].includes(field.key)) continue
      if (props.kind === 'note' && ['account', 'no_broadcast', 'notef', 'digest'].includes(field.key)) continue
      if (props.kind === 'video' && ['author_declaration', 'declaration', 'video_mark'].includes(field.key)) continue
      if (props.kind === 'declarations' && ['author_declaration', 'declaration', 'video_mark'].includes(field.key)) continue
      if (props.kind === 'note' && field.key === 'content_file' && !['wechat', 'bilibili'].includes(platform.key)) continue
      if (['note', 'article'].includes(props.kind) && field.key === 'qr_timeout') continue
      if (props.kind === 'video' && field.key === 'short_title') continue
      if (props.kind === 'video' && ['thumbnail_landscape', 'thumbnail_portrait'].includes(field.key)) continue
      if (props.kind === 'video' && ['tags', 'category', 'allow_download'].includes(field.key)) continue
      if (internalFields.has(field.key)) continue
      const rowKey = props.kind === 'article' && field.key === 'note' ? 'content_file' : field.key
      if (byKey.get(rowKey)?.cells[platform.key]) continue
      const displayedField = props.kind === 'note' && field.key === 'content_file'
        ? { ...field, label: '正文', required: true }
        : field
      const category = fieldCategory(displayedField)
      if (!byKey.has(rowKey)) byKey.set(rowKey, {
        key: rowKey, label: displayFieldLabel(field.key, displayedField.label), category, cells: {},
      })
      const row = byKey.get(rowKey)
      row.category ||= category
      row.cells[platform.key] = {
        lines: props.kind === 'video' && platform.key === 'tencent' && field.key === 'title'
          ? tencentVideoTitleLines(platform) || describe(displayedField, category)
          : describe(displayedField, category),
        categories: field.key === 'category' ? field.choices : [],
      }
    }
  }
  const first = ['title', 'short_title', 'desc', 'note', 'content_file', 'author', 'digest',
    'file', 'thumbnail', 'thumbnail_landscape', 'thumbnail_portrait', 'cover', 'images']
  const priority = key => first.includes(key) ? first.indexOf(key) : first.length
  return [...byKey.values()].sort((a, b) => priority(a.key) - priority(b.key))
})
</script>

<style scoped>
.field-group { margin: 20px 0 26px; }
.field-group-title { display: flex; align-items: center; gap: 10px; margin: 0 0 10px; font-size: 15px; }
.table-scroll { overflow-x: auto; }
.constraint-table { width: 100%; border-collapse: collapse; font-size: 14px; }
.constraint-table th, .constraint-table td { min-width: 225px; padding: 8px 12px; border: 1px solid var(--el-border-color-lighter); vertical-align: top; overflow-wrap: anywhere; text-align: left; }
.constraint-table th:first-child { min-width: 160px; }
.constraint-table thead th, .section-heading { background: var(--el-fill-color-light); }
.declaration-disabled { color: var(--el-text-color-placeholder); background: var(--el-fill-color-lighter); }
.constraint-table .declaration-enabled-cell { width: 40px; min-width: 40px; padding-inline: 8px; vertical-align: middle; text-align: center; white-space: nowrap; }
.section-heading > div { display: flex; align-items: center; gap: 12px; }
.constraint-text { background: #eff6ff; }
.author-mapping-cell { display: flex; align-items: center; gap: 4px; min-height: 24px; }
.author-mapping-editor { flex: none; opacity: 0; }
.author-mapping-cell:hover .author-mapping-editor, .author-mapping-editor:focus-within { opacity: 1; }
.edit-author-mapping { display: inline-grid; place-items: center; width: 24px; height: 24px; padding: 0; border: 0; background: transparent; color: var(--el-color-primary); cursor: pointer; }
.unavailable { color: var(--el-text-color-placeholder); }
@media (hover: none) { .author-mapping-editor { opacity: 1; } }
.constraint-image { background: #edf8f1; }
.constraint-video { background: #fff5e4; }
.constraint-line, .category-options { line-height: 1.6; overflow-wrap: anywhere; }
.constraint-line:first-child { font-weight: 600; }
.unavailable { color: var(--el-text-color-secondary); background: var(--el-fill-color-light); }
</style>
