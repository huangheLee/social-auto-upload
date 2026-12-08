<template>
  <main class="platform-settings" aria-label="平台配置">
    <el-alert v-if="visibleError" :title="visibleError" type="error" :closable="false" show-icon />
    <el-tabs v-model="activeTab" @tab-change="loadConstraints">
      <el-tab-pane label="平台差异总览" name="base">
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
                <el-tooltip v-if="['multi_device_online', 'admin_confirmation', 'login_identity_verification'].includes(field.key)"
                  :content="headerTooltip(field.key)" placement="top">
                  <span>{{ field.label }}</span>
                </el-tooltip>
                <span v-else>{{ field.label }}</span>
              </div>
            </template>
            <template #default="{ row }">
              <div v-if="field.key === 'platform'" class="platform-settings-cell">
                <OrderHandle v-if="orderedPlatforms.length > 1" :label="`拖动排序平台 ${row.label}`"
                  :data-order-key="row.key" @dragstart="rowOrder.start($event, row.key, 'row')"
                  @dragend="rowOrder.end" @keydown="rowOrder.keyboard($event, row.key)" />
                <span>{{ row.label }}</span>
              </div>
              <span v-else-if="field.key === 'publication_requirement'">
                {{ publicationRequirements[row.key] || '—' }}
              </span>
              <span v-else-if="field.key === 'collection_type'">
                {{ row.settings.enabled === 'yes' ? (collectionTypes[row.key] || '无') : '无' }}
              </span>
              <el-tooltip v-else :content="settingTooltip(field.key, row.settings[field.key])" placement="top"
                :disabled="!settingTooltip(field.key, row.settings[field.key])">
                <PlatformSettingCell :value="displayedSetting(row, field.key)" :label="`${row.label} ${field.label}`"
                  :display-label="declarationLabel(row, field.key)"
                  :options="row.choices[field.key]" :editable="field.key === 'enabled' && workspaceRole !== 'member'" :disabled="saving.has(row.key)"
                  :muted-values="mutedSettingValues[field.key]"
                  :highlight-values="highlightedSettingValues[field.key]"
                  @change="saveSetting(row, field.key, $event)" />
              </el-tooltip>
            </template>
          </el-table-column>
        </el-table>
        <PlatformFieldRules />
      </el-tab-pane>
      <el-tab-pane label="视频发布处理" name="video" lazy>
        <PublishConstraintTable v-loading="loadingConstraints" :catalog="enabledCatalog" kind="video" label="视频发布字段约束"
          :hidden-groups="['author']" />
      </el-tab-pane>
      <el-tab-pane label="长文发布处理" name="note" lazy>
        <PublishConstraintTable v-loading="loadingConstraints" :catalog="enabledCatalog" kind="note" label="长文发布字段约束"
          :hidden-platforms="['douyin', 'kuaishou', 'xiaohongshu']" :hidden-groups="['author']" />
      </el-tab-pane>
      <el-tab-pane label="多图发布处理" name="article" lazy>
        <PublishConstraintTable v-loading="loadingConstraints" :catalog="enabledCatalog" kind="note" label="多图发布字段约束"
          :hidden-platforms="['wechat', 'bilibili']" :hidden-groups="['author']" />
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
const multiDeviceTooltip = '在外部浏览器登录账号，将导致账号认证失效'
const confirmationTooltip = '发布最后一步需要人工确认'
const loginVerificationTooltip = '登录操作需要多次验证，请保持耐心'
const publicationRequirements = { kuaishou: '实名认证', bilibili: '答题转正' }
const collectionTypes = {
  douyin: '两者共用', kuaishou: '两者共用', xiaohongshu: '两者共用',
  bilibili: '两者独立', tencent: '仅视频', wechat: '仅图文',
}
const mutedSettingValues = {
  allow_download: ['no'], originality: ['no', 'none'], admin_confirmation: ['no'],
  login_identity_verification: ['no'],
  author_declaration: ['none'], source_declaration: ['none'],
}
const highlightedSettingValues = {
  admin_confirmation: ['yes'], login_identity_verification: ['yes'], multi_device_online: ['no'],
}
const columnWidths = { platform: 140, publication_requirement: 140, enabled: 88, login_identity_verification: 145, source_declaration: 145,
  multi_device_online: 150, cover_aspect_ratio: 145 }
const columns = computed(() => [
  { key: 'platform', label: '平台' },
  { key: 'publication_requirement', label: '发布要求' },
  { key: 'collection_type', label: '合集类型' },
  ...fields.value.filter(field => field.key !== 'source_declaration' && field.key !== 'cover_aspect_ratio')
    .map(field => field.key === 'author_declaration' ? { ...field, label: '创作声明' } : field),
])
const rowOrder = useListOrder('platform-settings:rows', platforms, row => row.key)
const columnOrder = useListOrder('platform-settings:columns', columns, field => field.key)
const orderedPlatforms = rowOrder.items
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
  return constraintsError.value
})

function platformRowClass({ row }) {
  return row.settings.enabled === 'no' ? 'platform-disabled-row' : ''
}

function declarationLabel(row, field) {
  if (declarationFields.has(field)) return row.settings[field] === 'none' ? '无' : '有'
}

function headerTooltip(field) {
  if (field === 'multi_device_online') return multiDeviceTooltip
  if (field === 'login_identity_verification') return loginVerificationTooltip
  return confirmationTooltip
}

function settingTooltip(field, value) {
  if (field === 'multi_device_online' && value === 'no') return multiDeviceTooltip
  if (field === 'admin_confirmation' && value === 'yes') return confirmationTooltip
  if (field === 'login_identity_verification' && value === 'yes') return loginVerificationTooltip
  return ''
}

function platformCellClass({ row, column }) {
  const field = column.columnKey
  return mutedSettingValues[field]?.includes(displayedSetting(row, field)) ? 'platform-muted-cell' : ''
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
.platform-settings :deep(.el-table td.platform-muted-cell),
.platform-settings :deep(.el-table tr:hover > td.platform-muted-cell) {
  background-color: var(--el-fill-color-light);
}
</style>
