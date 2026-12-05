<template>
  <section :aria-label="label">
    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
    <div class="table-scroll" tabindex="0" :aria-label="label">
      <table class="constraint-table">
        <thead>
          <tr>
            <th scope="col">发布字段</th>
            <th v-for="platform in platforms" :key="platform.key" scope="col">{{ platform.label }}</th>
          </tr>
        </thead>
        <tbody v-for="group in groups" :key="group.key">
          <tr>
            <th scope="rowgroup" class="section-heading" :colspan="platforms.length + 1">
              <div>
                {{ group.label }}
                <el-button v-if="canManageSharedSettings" size="small" @click="editRow(group.key)">添加行</el-button>
                <el-button v-if="group.key === 'collection' && canManageSharedSettings" size="small"
                  :disabled="!!loadError" @click="editRow(group.key, null, true)">添加合集</el-button>
                <el-button v-if="group.key === 'collection' && canManageSharedSettings" size="small"
                  :disabled="!!loadError" @click="editCollectionOptions">维护平台合集选项</el-button>
              </div>
            </th>
          </tr>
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
          <template v-if="group.key === 'collection'">
            <tr v-for="row in collections" :key="row.id">
              <th scope="row">
                {{ row.name }}
                <el-button v-if="canManageSharedSettings" link type="primary" @click="editRow(group.key, row, true)">编辑</el-button>
              </th>
              <td v-for="platform in platforms" :key="platform.key">
                {{ row.mappings[platform.key] || (supportsCollection(platform) ? '未关联' : '不支持') }}
              </td>
            </tr>
          </template>
          <tr v-for="row in customRows.filter(item => item.group === group.key)" :key="row.id">
            <th scope="row">
              {{ row.name }}
              <el-button v-if="canManageSharedSettings" link type="primary" @click="editRow(group.key, row)">编辑</el-button>
            </th>
            <td v-for="platform in platforms" :key="platform.key">{{ row.values[platform.key] || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <el-dialog :model-value="!!editing" :title="editing?.collection ? '编辑合集' : '编辑自定义行'" width="min(540px, 94vw)"
      :before-close="done => { if (!saving) { editing = null; done() } }">
      <el-form v-if="editing" label-position="top" :disabled="saving" @submit.prevent="saveRow">
        <el-form-item :label="editing.collection ? '合集名称' : '行名'" required>
          <el-input v-model="editing.name" maxlength="80" />
        </el-form-item>
        <el-form-item v-for="platform in platforms.filter(item => !editing.collection || supportsCollection(item))"
          :key="platform.key" :label="platform.label">
          <el-select v-if="editing.collection" v-model="editing.values[platform.key]" filterable allow-create clearable
            default-first-option placeholder="选择或输入平台合集名称">
            <el-option v-for="name in collectionOptions.find(item => item.platform === platform.key)?.names || []"
              :key="name" :label="name" :value="name" />
          </el-select>
          <el-input v-else v-model="editing.values[platform.key]" type="textarea" maxlength="1000" />
        </el-form-item>
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
        <el-button v-if="editing.id" type="danger" plain :disabled="saving" @click="removeRow">删除</el-button>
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
import { canManageSharedSettings } from '../stores/workspaceAccess'

const props = defineProps({
  catalog: { type: Array, required: true },
  kind: { type: String, required: true },
  label: { type: String, required: true },
})

const endpoint = (import.meta.env.VITE_API_BASE_URL || '') + '/web/collections'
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

function readCustomRows() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey))
    return Array.isArray(saved) ? saved : []
  } catch {
    return []
  }
}

const groups = [
  { key: 'base', label: '基础信息' },
  { key: 'source', label: props.kind === 'video' ? '视频来源声明' : '图文来源声明', fields: ['source', 'source_url', 'source_declaration', 'originality', 'originality_state', 'claim_original'] },
  { key: 'author', label: '作者声明', fields: ['author_declaration', 'declaration', 'video_mark'] },
  { key: 'collection', label: '合集', fields: ['collection', 'playlist'] },
  { key: 'product', label: '商品信息', fields: ['product_link', 'product_title'] },
]

function groupFor(key) {
  return groups.find(group => group.fields?.includes(key))?.key ?? 'base'
}

onActivated(async () => {
  loadError.value = ''
  try {
    const [list, options] = await Promise.all([axios.get(endpoint), axios.get(endpoint + '/platform-options')])
    collections.value = list.data.filter(row => row.kind === props.kind)
    collectionOptions.value = options.data.filter(row => row.kind === props.kind)
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '加载合集失败'
  }
})

function editRow(group, row, collection = false) {
  error.value = ''
  editing.value = { group, collection, id: row?.id, name: row?.name || '', values: { ...(collection ? row?.mappings : row?.values) } }
}

function supportsCollection(platform) {
  return props.kind === 'note' || platform.fields.some(field => groupFor(field.key) === 'collection')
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
const internalFields = new Set(['proxy', 'upload_timeout', 'prepare_only', 'result', 'output', 'overwrite', 'debug'])
const platforms = computed(() => props.catalog.flatMap(platform => {
  const action = props.kind === 'video'
    ? platform.actions.find(action => action.key === 'upload-video')
    : platform.actions.find(action => action.key === 'upload-note')
      ?? platform.actions.find(action => action.key === 'upload-article')
  return action ? [{ key: platform.key, label: platform.label, fields: action.fields }] : []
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
    if (rules.maxWithTags != null) lines.push(`描述与话题合计最多 ${rules.maxWithTags} 字`)
  }
  if (field.key !== 'category' && field.choices.length) lines.push(`选项：${field.choices.join('、')}`)
  if (field.customRule?.description) lines.push(field.customRule.description)
  return lines
}

const rows = computed(() => {
  const byKey = new Map()
  for (const platform of platforms.value) {
    for (const field of platform.fields) {
      if (internalFields.has(field.key) || byKey.get(field.key)?.cells[platform.key]) continue
      const category = fieldCategory(field)
      if (!byKey.has(field.key)) byKey.set(field.key, { key: field.key, label: field.label, category, cells: {} })
      const row = byKey.get(field.key)
      row.category ||= category
      row.cells[platform.key] = {
        lines: describe(field, category),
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
.table-scroll { overflow-x: auto; }
.constraint-table { width: 100%; border-collapse: collapse; font-size: 14px; }
.constraint-table th, .constraint-table td { min-width: 225px; padding: 8px 12px; border: 1px solid var(--el-border-color-lighter); vertical-align: top; overflow-wrap: anywhere; text-align: left; }
.constraint-table th:first-child { min-width: 160px; }
.constraint-table thead th, .section-heading { background: var(--el-fill-color-light); }
.section-heading > div { display: flex; align-items: center; gap: 12px; }
.constraint-text { background: #eff6ff; }
.constraint-image { background: #edf8f1; }
.constraint-video { background: #fff5e4; }
.constraint-line, .category-options { line-height: 1.6; overflow-wrap: anywhere; }
.constraint-line:first-child { font-weight: 600; }
.unavailable { color: var(--el-text-color-secondary); background: var(--el-fill-color-light); }
</style>
