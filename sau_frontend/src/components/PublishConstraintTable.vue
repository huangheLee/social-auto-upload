<template>
  <el-table :data="rows" row-key="key" border :aria-label="label">
    <el-table-column prop="label" label="发布字段" fixed width="135" />
    <el-table-column v-for="platform in platforms" :key="platform.key" :label="platform.label" :min-width="225">
      <template #default="{ row }">
        <template v-if="row.cells[platform.key]">
          <div v-for="line in row.cells[platform.key]" :key="line" class="constraint-line">{{ line }}</div>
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

function charBound(value, fallback = '未记录') {
  return value == null ? fallback : `${value} 字`
}

function pixelBound(value) {
  return value == null ? '未记录' : `${value} px`
}

function replacementLabel(value) {
  return value === '' ? '空文本' : JSON.stringify(value)
}

function describe(field) {
  const rules = field.constraints ?? {}
  const lines = [field.required ? '必填' : '选填']
  if (imageFields.has(field.key) && field.kind === 'file') {
    const size = rules.maxBytes == null ? '未记录' : `≤ ${rules.maxBytes / 1024 ** 2} MiB`
    lines.push(
      `最小宽度 ${pixelBound(rules.minWidth ?? rules.minimumPixels)} · 最小高度 ${pixelBound(rules.minHeight ?? rules.minimumPixels)}`,
      `最大宽度 ${pixelBound(rules.maxWidth)} · 最大高度 ${pixelBound(rules.maxHeight)}`,
      `单张文件大小 ${size}`,
    )
    if (rules.maxItems != null) lines.push(`最多 ${rules.maxItems} 张`)
  } else if (field.kind === 'text' || rules.min != null || rules.max != null) {
    lines.push(`最短 ${charBound(rules.min)} · 最长 ${charBound(rules.max, rules.liveLimit ? '以发布页为准' : '未记录')}`)
    if (rules.mode === 'half' || rules.mode === 'half-rounded') {
      lines.push(rules.mode === 'half-rounded' ? '单字节按半字计，向上取整' : '单字节按半字计')
    }
    const replacements = rules.replacements ?? []
    lines.push(...replacements.map(([before, after]) =>
      `${replacementLabel(before)}（${[...before].length} 字） → ${replacementLabel(after)}（${[...after].length} 字）`))
    if (!replacements.length) lines.push('文本替换 无')
    if (rules.liveLimit) lines.push('描述与话题合并计数')
  }
  if (field.choices.length) lines.push(field.choices.join('、'))
  if (field.customRule?.description) lines.push(field.customRule.description)
  return lines
}

const rows = computed(() => {
  const byKey = new Map()
  for (const platform of platforms.value) {
    for (const field of platform.fields) {
      if (internalFields.has(field.key) || byKey.get(field.key)?.cells[platform.key]) continue
      if (!byKey.has(field.key)) byKey.set(field.key, { key: field.key, label: field.label, cells: {} })
      byKey.get(field.key).cells[platform.key] = describe(field)
    }
  }
  const first = ['title', 'short_title', 'desc', 'note', 'content_file', 'author', 'digest',
    'file', 'thumbnail', 'thumbnail_landscape', 'thumbnail_portrait', 'cover', 'images']
  const priority = key => first.includes(key) ? first.indexOf(key) : first.length
  return [...byKey.values()].sort((a, b) => priority(a.key) - priority(b.key))
})
</script>

<style scoped>
.constraint-line { line-height: 1.6; overflow-wrap: anywhere; }
.constraint-line:first-child { font-weight: 600; }
.unavailable { color: var(--el-text-color-secondary); }
</style>
