<template>
  <button class="order-handle" type="button" draggable="true" :aria-label="label" :title="label">
    <span aria-hidden="true">⋮⋮</span>
  </button>
</template>

<script setup>
defineProps({ label: { type: String, required: true } })
</script>

<style scoped>
.order-handle { flex: none; padding: 2px 3px; border: 0; border-radius: 4px; background: transparent; color: var(--el-text-color-secondary); font: inherit; line-height: 1; letter-spacing: -2px; cursor: grab; }
.order-handle:hover, .order-handle:focus-visible { color: var(--el-color-primary-dark-2); background: var(--el-color-primary-light-9); }
.order-handle:active { cursor: grabbing; }
</style>

<style>
.order-preview {
  position: fixed;
  top: 0;
  left: -10000px;
  width: max-content;
  pointer-events: none;
  background: var(--el-bg-color);
  border: 1px solid var(--el-color-primary);
}
.order-preview table { border-spacing: 0; }
.order-preview .el-table__cell { box-sizing: border-box; }
[data-order-source] { opacity: 0.5; }
[data-order-insert] { background-color: var(--el-color-primary-light-9) !important; }
[data-order-insert="top"] { box-shadow: inset 0 3px var(--el-color-primary); }
[data-order-insert="bottom"] { box-shadow: inset 0 -3px var(--el-color-primary); }
[data-order-insert="left"] { box-shadow: inset 3px 0 var(--el-color-primary); }
[data-order-insert="right"] { box-shadow: inset -3px 0 var(--el-color-primary); }
</style>
