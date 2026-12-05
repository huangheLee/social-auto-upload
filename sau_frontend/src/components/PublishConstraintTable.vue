<template>
  <el-table class="constraint-table" :data="rows" row-key="key" border :aria-label="label" :cell-class-name="cellClass">
    <el-table-column prop="label" label="发布字段" fixed width="135" />
    <el-table-column v-for="platform in platforms" :key="platform.key" :label="platform.label" :min-width="225">
      <template #default="{ row }">
        <template v-if="row.cells[platform.key]">
          <div v-for="(line, index) in row.cells[platform.key].lines" :key="index" class="constraint-line">{{ line }}</div>
          <el-popover v-if="row.cells[platform.key].categories.length" trigger="click" width="320" placement="bottom-start">
            <template #reference>
              <el-button link type="primary">查看 {{ row.cells[platform.key].categories.length }} 个分类</el-button>
            </template>
            <div class="category-options">{{ row.cells[platform.key].categories.join('、') }}</div>
          </el-popover>
        </template>
        <span v-else class="unavailable">不支持</span>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  catalog: { type: Array, required: true },
  kind: { type: String, required: true },
  label: { type: String, required: true },
})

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

function cellClass({ row }) {
  return row.category ? `constraint-${row.category}` : ''
}

function describe(field, category) {
  const rules = field.constraints ?? {}
  const lines = [field.required ? '必填' : '选填']
  if (category === 'image') {
    const size = rules.maxBytes == null ? '' : `≤ ${rules.maxBytes / 1024 ** 2} MiB`
    lines.push(
      `最小宽度：${pixelBound(rules.minWidth ?? rules.minimumPixels)}`,
      `最小高度：${pixelBound(rules.minHeight ?? rules.minimumPixels)}`,
      `最大宽度：${pixelBound(rules.maxWidth)}`,
      `最大高度：${pixelBound(rules.maxHeight)}`,
      `单张文件大小：${size}`,
    )
    if (rules.maxItems != null) lines.push(`最多张数：${rules.maxItems} 张`)
  } else if (category === 'text') {
    lines.push(`最短：${charBound(rules.min)}`, `最长：${charBound(rules.max)}`)
    if (rules.mode === 'half' || rules.mode === 'half-rounded') {
      lines.push(rules.mode === 'half-rounded' ? '单字节按半字计，向上取整' : '单字节按半字计')
    }
    const replacements = rules.replacements ?? []
    for (const [before, after] of replacements) {
      lines.push(`替换：${replacementLabel(before)} → ${replacementLabel(after)}`)
    }
    if (!replacements.length) lines.push('替换：')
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
.constraint-table :deep(td.constraint-text) {
  --el-table-row-hover-bg-color: #e3eefb;
  background-color: #eff6ff;
}
.constraint-table :deep(td.constraint-image) {
  --el-table-row-hover-bg-color: #e0f2e8;
  background-color: #edf8f1;
}
.constraint-table :deep(td.constraint-video) {
  --el-table-row-hover-bg-color: #f8ead3;
  background-color: #fff5e4;
}
.constraint-table :deep(td.el-table__cell) { vertical-align: top; }
.constraint-line { line-height: 1.6; overflow-wrap: anywhere; }
.constraint-line:first-child { font-weight: 600; }
.category-options { line-height: 1.6; overflow-wrap: anywhere; }
.unavailable { color: var(--el-text-color-secondary); }
</style>
