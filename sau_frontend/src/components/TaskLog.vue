<template>
  <div class="task-log">
    <div class="task-log-content" :class="{ 'with-preview': endpoint }">
      <slot />
      <TaskBrowser v-if="endpoint" :endpoint="endpoint" />
    </div>
  </div>
</template>

<script setup>
import TaskBrowser from './TaskBrowser.vue'

defineProps({ endpoint: String })
</script>

<style scoped>
.task-log { container-type: inline-size; margin-top: 14px; }
.task-log-content { display: grid; gap: 12px; align-items: start; min-width: 0; }
.task-log-content :slotted(pre) { margin: 0; min-width: 0; }
@container (min-width: 560px) {
  .task-log-content.with-preview { grid-template-columns: minmax(0, 1fr) minmax(200px, 34%); }
}
</style>
