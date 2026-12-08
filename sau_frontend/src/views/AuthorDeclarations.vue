<template>
  <main class="author-declarations">
    <header class="declarations-heading">
      <div class="heading-mark" aria-hidden="true">声</div>
      <div>
        <h1>作者声明</h1>
        <p>设置视频和图文发布时，各平台对应的创作声明。</p>
      </div>
    </header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <section class="declaration-section" aria-label="视频创作声明">
      <h2>视频创作声明</h2>
      <PublishConstraintTable v-loading="loading" :catalog="enabledCatalog" kind="declarations"
        declaration-mode="video" label="视频创作声明" :hidden-platforms="['wechat']"
        :hidden-groups="['base', 'source', 'product']" />
    </section>
    <section class="declaration-section" aria-label="图文创作声明">
      <h2>图文创作声明</h2>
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
.author-declarations {
  width: 100%;
  min-height: 100%;
  padding: clamp(18px, 2.4vw, 32px);
  border: 1px solid #e7edf1;
  border-radius: 14px;
  background: #fff;
  color: #243746;
  box-shadow: 0 6px 24px #1834490a;
}
.declarations-heading { display: flex; align-items: center; gap: 14px; margin-bottom: 24px; }
.heading-mark {
  display: grid;
  flex: none;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: 12px;
  background: #eaf4f1;
  color: #176b59;
  font-size: 19px;
  font-weight: 700;
}
.declarations-heading h1 { margin: 0; font-size: clamp(20px, 2vw, 24px); line-height: 1.3; letter-spacing: .01em; }
.declarations-heading p { margin: 5px 0 0; color: #637584; font-size: 13px; line-height: 1.5; }
.author-declarations > .el-alert { margin-bottom: 18px; }
.declaration-section {
  padding: clamp(14px, 1.8vw, 22px);
  border: 1px solid #e6edf1;
  border-radius: 11px;
  background: #fff;
}
.declaration-section + .declaration-section { margin-top: 20px; }
.declaration-section h2 { margin: 0 0 14px; color: #2b4050; font-size: 16px; font-weight: 650; line-height: 1.4; }
.declaration-section :deep(.field-group) { margin: 0; }
.declaration-section :deep(.field-group-title) { margin-bottom: 11px; color: #344b5c; font-size: 14px; }
.declaration-section :deep(.table-scroll) { width: fit-content; max-width: 100%; border: 1px solid #e5ebef; border-radius: 8px; }
.declaration-section :deep(.constraint-table) { width: max-content; background: #fff; }
.declaration-section :deep(.constraint-table th),
.declaration-section :deep(.constraint-table td) { min-width: 0; padding: 11px 13px; border-color: #e7edf1; }
.declaration-section :deep(.constraint-table th:first-child) { min-width: 0; }
.declaration-section :deep(.constraint-table thead th) { background: #f5f8fa; color: #415768; font-size: 12px; font-weight: 650; white-space: nowrap; }
.declaration-section :deep(.constraint-table tbody th) { background: #fbfcfd; color: #354b5a; font-weight: 600; }
.declaration-section :deep(.constraint-table tbody th:first-child) { max-width: 190px; }
.declaration-section :deep(.author-mapping-cell > span) { max-width: 220px; }
.declaration-section :deep(.constraint-table tbody tr:hover td),
.declaration-section :deep(.constraint-table tbody tr:hover th) { background-color: #f7fafb; }
@media (max-width: 640px) {
  .author-declarations { padding: 14px; border-radius: 10px; }
  .declarations-heading { align-items: flex-start; margin-bottom: 18px; }
  .heading-mark { width: 36px; height: 36px; border-radius: 10px; font-size: 16px; }
  .declaration-section { padding: 12px; }
}
</style>
