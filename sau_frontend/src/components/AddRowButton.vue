<template>
  <el-button class="add-row-button" type="primary" plain :icon="Plus" :aria-label="label" :title="label" />
</template>

<script setup>
import { Plus } from '@element-plus/icons-vue'

defineProps({ label: { type: String, required: true } })
</script>

<style scoped>
.add-row-button { width: 32px; min-width: 32px; padding-inline: 0; font-size: 16px; }
</style>
