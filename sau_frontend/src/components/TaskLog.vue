<template>
  <div class="task-log">
    <div v-if="!hideCopy" class="log-toolbar"><CopyLogButton :text="text" /></div>
    <div class="task-log-content" :class="{ 'with-preview': endpoint }">
      <slot />
      <TaskBrowser v-if="endpoint" :endpoint="endpoint" />
    </div>
  </div>
</template>

<script setup>
import TaskBrowser from './TaskBrowser.vue'
import CopyLogButton from './CopyLogButton.vue'

defineProps({ endpoint: String, text: String, hideCopy: Boolean })
</script>

<style scoped>
.task-log { container-type: inline-size; margin-top: 14px; }
.log-toolbar { display: flex; justify-content: flex-end; margin-bottom: 8px; }
.task-log-content { display: grid; gap: 12px; align-items: start; min-width: 0; }
.task-log-content :slotted(pre) { margin: 0; min-width: 0; }
@container (min-width: 560px) {
  .task-log-content.with-preview { grid-template-columns: minmax(0, 1fr) minmax(200px, 34%); }
}
</style>
