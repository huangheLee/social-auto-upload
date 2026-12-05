<template>
  <div class="setting-cell" :class="{ 'setting-cell-muted': mutedValues.includes(value) }">
    <span :class="{ muted: mutedValues.includes(value), highlighted: highlightValues.includes(value) }">{{ displayLabel ?? options.find(option => option.value === value)?.label }}</span>
    <el-dropdown v-if="editable && options.length > 1" class="setting-editor" trigger="click" :disabled="disabled"
      @command="emit('change', $event)">
      <button type="button" class="edit-setting" :aria-label="`编辑 ${label}`" :title="`编辑 ${label}`"
        :disabled="disabled">
        <el-icon><EditPen /></el-icon>
      </button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item v-for="option in options" :key="option.value" :command="option.value"
            :disabled="option.value === value || disabled">
            <span :class="{ muted: mutedValues.includes(option.value) }">{{ option.label }}</span>
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </div>
</template>

<script setup>
import { EditPen } from '@element-plus/icons-vue'

defineProps({
  value: String,
  displayLabel: String,
  label: String,
  options: { type: Array, required: true },
  editable: Boolean,
  disabled: Boolean,
  mutedValues: { type: Array, default: () => [] },
  highlightValues: { type: Array, default: () => [] },
})
const emit = defineEmits(['change'])
</script>

<style scoped>
.setting-cell { display: flex; align-items: center; gap: 4px; min-height: 24px; }
.muted { color: var(--el-text-color-secondary); }
.highlighted { color: var(--el-color-primary); font-weight: 650; }
.setting-editor { flex: none; opacity: 0; }
.setting-cell-muted .setting-editor { opacity: 1; }
.setting-cell:hover .setting-editor, .setting-editor:focus-within { opacity: 1; }
.edit-setting { display: inline-grid; place-items: center; width: 24px; height: 24px; padding: 0; border: 0; background: transparent; color: var(--el-color-primary); cursor: pointer; }
.edit-setting:disabled { cursor: default; color: var(--el-text-color-secondary); }
@media (hover: none) { .setting-editor { opacity: 1; } }
</style>
