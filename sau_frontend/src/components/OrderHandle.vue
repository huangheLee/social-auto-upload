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
