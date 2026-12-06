<template>
  <main class="author-declarations">
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <section class="declaration-section" aria-label="视频创作声明">
      <PublishConstraintTable v-loading="loading" :catalog="enabledCatalog" kind="declarations"
        declaration-mode="video" label="视频创作声明" :hidden-platforms="['wechat']"
        :hidden-groups="['base', 'source', 'product']" />
    </section>
    <section class="declaration-section" aria-label="图文创作声明">
      <PublishConstraintTable v-loading="loading" :catalog="enabledCatalog" kind="declarations"
        declaration-mode="note" label="图文创作声明" :hidden-platforms="['tencent']"
        :hidden-groups="['base', 'source', 'product']" />
    </section>
  </main>
</template>

<script setup>
import { computed, onActivated, ref } from 'vue'
import axios from 'axios'
import PublishConstraintTable from '../components/PublishConstraintTable.vue'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const catalog = ref([])
const loading = ref(false)
const error = ref('')
const enabledCatalog = computed(() => catalog.value.filter(platform => platform.enabled !== false))

async function loadCatalog() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const { data } = await axios.get(api + '/catalog')
    catalog.value = data
  } catch (cause) {
    error.value = cause.response?.data?.error || '加载平台列表失败'
  } finally {
    loading.value = false
  }
}

onActivated(loadCatalog)
</script>

<style scoped>
.author-declarations { width: 100%; padding: clamp(12px, 2vw, 24px); }
.author-declarations > .el-alert { margin-bottom: 16px; }
.declaration-section + .declaration-section { margin-top: 28px; }
</style>
