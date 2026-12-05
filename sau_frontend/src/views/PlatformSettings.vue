<template>
  <main class="platform-settings" aria-label="平台配置">
    <el-alert v-if="visibleError" :title="visibleError" type="error" :closable="false" show-icon />
    <el-tabs v-model="activeTab" @tab-change="loadConstraints">
      <el-tab-pane label="基础" name="base">
        <p class="platform-settings-note">发布页的选择会映射为各平台支持的选项。选择 AI 生成时使用平台对应的作者声明。「发布确认」设为「需要」时，发布队列会显示确认提醒。</p>
        <el-table :key="orderedColumns.map(field => field.key).join(',')" v-loading="loading"
          :data="orderedPlatforms" row-key="key" :row-class-name="platformRowClass"
          :cell-class-name="platformCellClass" border>
          <el-table-column v-for="field in orderedColumns" :key="field.key" :label="field.label"
            :column-key="field.key" :class-name="`order-column-${field.key}`" :min-width="columnWidths[field.key] || 115">
            <template #header>
              <div class="platform-settings-cell">
                <OrderHandle v-if="orderedColumns.length > 1" :label="`拖动排序列 ${field.label}`"
                  :data-order-key="field.key" @dragstart="columnOrder.start($event, field.key, 'column')"
                  @dragend="columnOrder.end" @keydown="columnOrder.keyboard($event, field.key, true)" />
                <span>{{ field.label }}</span>
              </div>
            </template>
            <template #default="{ row }">
              <div v-if="field.key === 'platform'" class="platform-settings-cell">
                <OrderHandle v-if="orderedPlatforms.length > 1" :label="`拖动排序平台 ${row.label}`"
                  :data-order-key="row.key" @dragstart="rowOrder.start($event, row.key, 'row')"
                  @dragend="rowOrder.end" @keydown="rowOrder.keyboard($event, row.key)" />
                <span>{{ row.label }}</span>
              </div>
              <PlatformSettingCell v-else :value="displayedSetting(row, field.key)" :label="`${row.label} ${field.label}`"
                :display-label="declarationLabel(row, field.key)"
                :options="row.choices[field.key]" :editable="workspaceRole !== 'member'" :disabled="saving.has(row.key)"
                :muted-values="mutedSettingValues[field.key]"
                @change="saveSetting(row, field.key, $event)" />
            </template>
          </el-table-column>
        </el-table>
        <PlatformFieldRules />
      </el-tab-pane>
      <el-tab-pane label="视频" name="video" lazy>
        <el-table v-if="loading || downloadPlatforms.length" v-loading="loading" class="video-download-settings"
          :data="downloadPlatforms" row-key="key" border aria-label="视频下载设置">
          <el-table-column prop="label" label="平台" />
          <el-table-column label="允许下载">
            <template #default="{ row }">
              <PlatformSettingCell :value="row.settings.allow_download" :label="`${row.label} 允许下载`"
                :options="row.choices.allow_download" :editable="workspaceRole !== 'member'" :disabled="saving.has(row.key)"
                @change="saveSetting(row, 'allow_download', $event)" />
            </template>
          </el-table-column>
        </el-table>
        <PublishConstraintTable v-loading="loadingConstraints" :catalog="enabledCatalog" kind="video" label="视频发布字段约束" />
      </el-tab-pane>
      <el-tab-pane label="图文" name="note" lazy>
        <PublishConstraintTable v-loading="loadingConstraints" :catalog="enabledCatalog" kind="note" label="图文发布字段约束" />
      </el-tab-pane>
    </el-tabs>
  </main>
</template>

<script setup>
import { computed, onActivated, reactive, ref } from 'vue'
import axios from 'axios'
import { workspaceRole } from '../stores/workspaceAccess'
import PlatformFieldRules from '../components/PlatformFieldRules.vue'
import PlatformSettingCell from '../components/PlatformSettingCell.vue'
import PublishConstraintTable from '../components/PublishConstraintTable.vue'
import OrderHandle from '../components/OrderHandle.vue'
import { useListOrder } from '../utils/listOrder'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const endpoint = api + '/video-platform-preferences'
const activeTab = ref('base')
const catalog = ref([])
const loadingConstraints = ref(false)
const constraintsError = ref('')
const platforms = ref([])
const fields = ref([])
const declarationFields = new Set(['source_declaration', 'author_declaration'])
const mutedSettingValues = {
  originality: ['no', 'none'], admin_confirmation: ['no'],
  author_declaration: ['none'], source_declaration: ['none'],
}
const columnWidths = { platform: 140, login_identity_verification: 145, source_declaration: 145,
  multi_device_online: 150, cover_aspect_ratio: 145 }
const columns = computed(() => [{ key: 'platform', label: '平台' },
  ...fields.value.filter(field => field.key !== 'allow_download')])
const rowOrder = useListOrder('platform-settings:rows', platforms, row => row.key)
const columnOrder = useListOrder('platform-settings:columns', columns, field => field.key)
const orderedPlatforms = rowOrder.items
const downloadPlatforms = computed(() => orderedPlatforms.value.filter(row => row.settings.enabled !== 'no'
  && row.choices.allow_download?.length > 1))
const enabledCatalog = computed(() => {
  const settings = new Map(platforms.value.map(row => [row.key, row.settings.enabled]))
  return catalog.value.filter(item => (settings.get(item.key) ?? (item.enabled === false ? 'no' : 'yes')) === 'yes')
})
const orderedColumns = columnOrder.items
const loading = ref(false)
const saving = reactive(new Set())
const error = ref('')
const visibleError = computed(() => {
  if (activeTab.value === 'base') return error.value
  if (activeTab.value === 'video') return error.value || constraintsError.value
  return constraintsError.value
})

function platformRowClass({ row }) {
  return row.settings.enabled === 'no' ? 'platform-disabled-row' : ''
}

function declarationLabel(row, field) {
  if (declarationFields.has(field)) return row.settings[field] === 'none' ? '无' : '有'
}

function platformCellClass({ row, column }) {
  return declarationLabel(row, column.columnKey) === '无' ? 'platform-no-declaration' : ''
}

function displayedSetting(row, field) {
  const value = row.settings[field]
  if (field === 'originality' && value === 'none' && row.choices[field].some(option => option.value === 'no')) {
    return 'no'
  }
  return value
}

async function loadSettings() {
  if (loading.value || saving.size) return
  loading.value = true
  error.value = ''
  try {
    const { data } = await axios.get(endpoint)
    platforms.value = data.platforms
    fields.value = data.fields
  } catch (cause) {
    error.value = cause.response?.data?.error || '无法读取平台配置'
  } finally {
    loading.value = false
  }
}

async function saveSetting(platform, field, value) {
  if (saving.has(platform.key)) return
  saving.add(platform.key)
  error.value = ''
  try {
    const { data } = await axios.put(endpoint + '/' + platform.key, { ...platform.settings, [field]: value }, {
      headers: { 'X-SAU-Web': '1' },
    })
    platform.settings = data
  } catch (cause) {
    error.value = cause.response?.data?.error || '保存平台配置失败'
  } finally {
    saving.delete(platform.key)
  }
}

async function loadConstraints(tab) {
  if (tab === 'base' || loadingConstraints.value) return
  constraintsError.value = ''
  loadingConstraints.value = true
  try {
    const { data } = await axios.get(api + '/catalog')
    catalog.value = data
  } catch (cause) {
    constraintsError.value = cause.response?.data?.error || '无法读取发布字段约束'
  } finally {
    loadingConstraints.value = false
  }
}

onActivated(() => {
  loadSettings()
  loadConstraints(activeTab.value)
})
</script>

<style scoped>
.platform-settings { width: 100%; padding: clamp(12px, 2vw, 24px); border: 1px solid #e0e7ed; border-radius: 12px; background: #fff; }
.platform-settings-note { margin: 0 0 14px; color: #526174; font-size: 14px; }
.platform-settings .el-alert { margin-bottom: 12px; }
.platform-settings-cell { display: flex; align-items: center; gap: 6px; }
.platform-settings :deep(.platform-disabled-row) {
  color: var(--el-text-color-secondary);
  --el-table-tr-bg-color: var(--el-fill-color-light);
  --el-table-row-hover-bg-color: var(--el-fill-color);
}
.platform-settings :deep(.el-table td.platform-no-declaration),
.platform-settings :deep(.el-table tr:hover > td.platform-no-declaration) {
  background-color: var(--el-fill-color-light);
}
.video-download-settings { max-width: 420px; margin-bottom: 16px; }
</style>
