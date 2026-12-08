<template>
  <main class="collection-workspace">
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <section ref="collectionPanel" class="collection-panel" aria-label="合集映射列表">
      <el-tabs v-if="globalGroups.length" v-model="groupId" class="collection-groups" aria-label="账号分组">
        <el-tab-pane v-for="group in globalGroups" :key="group.id" :label="group.name" :name="group.id" />
      </el-tabs>
      <el-table v-loading="loading" :data="mappingRows" row-key="key" :span-method="mappingCellSpan"
        :cell-class-name="mappingCellClass" :empty-text="groupId == null ? '暂无账号分组' : '暂无平台合集'">
        <el-table-column label="平台合集" :width="columnWidths.platform" class-name="platform-collection-column">
          <template #default="{ row }">
            <div v-if="platformDraft?.id === row.collection.id" class="platform-name-editor">
              <div class="platform-name-controls">
                <el-input ref="platformNameInput" v-model="platformDraft.name" aria-label="平台合集名称"
                  :aria-invalid="!!platformEditError" :maxlength="80" :disabled="saving"
                  placeholder="输入合集名称" @keydown.enter.prevent="savePlatformCollection"
                  @keydown.esc.stop.prevent="platformDraft = null" />
                <el-button link type="primary" :disabled="unavailable || !platformDraft.name.trim()"
                  @click="savePlatformCollection">保存</el-button>
                <el-button link :disabled="saving" @click="platformDraft = null">取消</el-button>
              </div>
              <div v-if="platformEditError" class="collection-row-error" role="alert">{{ platformEditError }}</div>
            </div>
            <AddRowButton v-else-if="row.collection.id === null" label="添加平台合集"
              :disabled="unavailable || !!platformDraft" @click="editPlatformRow()" />
            <div v-else class="platform-name-cell">
              <span class="collection-name" :title="row.collection.name">{{ row.collection.name }}</span>
              <div v-if="canManageSharedSettings" class="platform-name-actions">
                <el-button link type="primary" :icon="EditPen" title="编辑名称"
                  :aria-label="`编辑平台合集 ${row.collection.name}`" :disabled="unavailable || !!platformDraft"
                  @click="editPlatformRow(row.collection)" />
                <el-button link type="danger" :icon="Delete" title="删除合集"
                  :aria-label="`删除平台合集 ${row.collection.name}`" :disabled="unavailable || !!platformDraft"
                  @click="removeCollection('platform', row.collection)" />
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="账号" prop="accountName" :width="columnWidths.account" show-overflow-tooltip>
          <template #default="{ row }">{{ row.accountName || '—' }}</template>
        </el-table-column>
        <el-table-column label="账号合集" width="88">
          <template #default="{ row }">
            <a v-if="row.link" class="mapping-link" :href="row.link.href" target="_blank" rel="noopener noreferrer"
              :title="row.link.menu || '打开原平台合集'" :aria-label="`打开 ${row.label} ${kindLabels[row.kind]}合集`">
              <el-icon aria-hidden="true"><FolderOpened /></el-icon>合集
            </a>
            <span v-else-if="row.kind">—</span>
          </template>
        </el-table-column>
        <el-table-column label="对应类型" :width="columnWidths.kind">
          <template #default="{ row }">
            <div v-if="row.kind" class="kind-labels">
              <span v-for="kind in row.kind === 'shared' ? ['video', 'note'] : [row.kind]" :key="kind"
                :class="['kind-label', kind]">{{ kindLabels[kind] }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="对应合集" :width="columnWidths.target" class-name="account-mapping-column">
          <template #default="{ row }">
            <el-select v-if="editingMappingKey === row.key" ref="mappingSelect" class="mapping-select"
              :model-value="row.targetId ?? noMapping" filterable automatic-dropdown :fit-input-width="true"
              :aria-label="`${row.collection.name} · ${row.label} ${kindLabels[row.kind]}合集`"
              :disabled="loading || !!loadError" no-match-text="没有匹配的账号合集"
              @change="saveMapping(row, $event)" @visible-change="visible => closeMappingEditor(row, visible)">
              <el-option :value="noMapping" :label="noMappingLabel" :disabled="saving || !!accountDraft" />
              <el-option v-for="item in row.options" :key="item.id" :value="item.id"
                :disabled="saving || !!accountDraft"
                :label="item.name === noMappingLabel ? `${item.name}（账号合集）` : item.name">
                <div class="mapping-option">
                  <span class="collection-name" :title="item.name">{{ item.name }}</span>
                  <div class="mapping-option-actions" @mousedown.stop>
                    <el-button link type="primary" :icon="EditPen" title="编辑名称" :aria-label="`编辑账号合集 ${item.name}`"
                      :disabled="saving || !!accountDraft" @click.stop="editAccountOption(item)" />
                    <el-button link type="danger" :icon="Delete" title="删除合集" :aria-label="`删除账号合集 ${item.name}`"
                      :disabled="saving || !!accountDraft" @click.stop="removeCollection('account', item)" />
                  </div>
                </div>
              </el-option>
              <template #footer>
                <form v-if="accountDraft" class="mapping-option-editor" @submit.prevent="saveAccountCollection(row)"
                  @keydown.esc.stop.prevent="cancelAccountOption">
                  <el-input ref="accountNameInput" v-model="accountDraft.name" aria-label="账号合集名称"
                    :aria-invalid="!!accountEditError" :maxlength="200" :disabled="saving"
                    :placeholder="row.platform === 'kuaishou' ? '输入合集名称、ID 或编辑链接' : '输入合集名称'" />
                  <div class="mapping-option-actions">
                    <el-button link type="primary" native-type="submit" :disabled="saving || !accountDraft.name.trim()">保存</el-button>
                    <el-button link :disabled="saving" @click="cancelAccountOption">取消</el-button>
                  </div>
                  <div v-if="accountEditError" class="collection-row-error" role="alert">{{ accountEditError }}</div>
                </form>
                <AddRowButton v-else label="添加账号合集" :disabled="saving" @click="editAccountOption()" />
              </template>
            </el-select>
            <button v-else-if="row.kind && canManageSharedSettings" type="button" class="mapping-value mapping-value-editable"
              :disabled="unavailable" :aria-label="`编辑 ${row.collection.name} · ${row.label} ${kindLabels[row.kind]}合集（${row.targetName}）`"
              @click="openMappingEditor(row)">
              <span class="collection-name" :title="row.targetName">{{ row.targetName }}</span>
              <el-icon class="mapping-edit-hint" aria-hidden="true"><EditPen /></el-icon>
            </button>
            <div v-else-if="row.kind" class="mapping-value">
              <span class="collection-name" :title="row.targetName">{{ row.targetName }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="描述" :min-width="columnWidths.description">
          <template #default="{ row }">
            <dl v-if="row.kind" class="mapping-description">
              <dt>合集类型</dt>
              <dd>{{ collectionTypeLabels[row.collectionType] }}</dd>
              <dt>可选合集</dt>
              <dd>
                <ul v-if="row.options.length" class="mapping-description-options">
                  <li v-for="item in row.options" :key="item.id">{{ item.name }}</li>
                </ul>
                <span v-else>暂无合集</span>
              </dd>
            </dl>
          </template>
        </el-table-column>
      </el-table>
    </section>

  </main>
</template>

<script setup>
import { computed, nextTick, onActivated, onDeactivated, ref, watch } from 'vue'
import { Delete, EditPen, FolderOpened } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import AddRowButton from '../components/AddRowButton.vue'
import { globalGroupId, globalGroups, updateGlobalGroups } from '../stores/globalGroup'
import { canManageSharedSettings } from '../stores/workspaceAccess'
import { collectionTypeLabels } from '../utils/collectionTypes'
import { platformCollectionLink, platformWorks, platformWorksMenu } from '../utils/platformLinks'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const endpoint = api + '/collections/workspace'
const config = { headers: { 'X-SAU-Web': '1' } }
const kindLabels = { video: '视频', note: '图文', shared: '两者共用' }
const noMapping = 0
const noMappingLabel = '无对应'
const collectionPanel = ref()
const textContext = document.createElement('canvas').getContext('2d')
const platformDraft = ref(null)
const platformNameInput = ref()
const platformEditError = ref('')
const editingMappingKey = ref(null)
const mappingSelect = ref()
const accountDraft = ref(null)
const accountNameInput = ref()
const accountEditError = ref('')
const localGroupId = ref(null)
const groupId = computed({
  get: () => globalGroups.value.find(group => group.id === localGroupId.value)?.id ?? globalGroupId.value,
  set: id => { localGroupId.value = id },
})
watch(globalGroupId, () => { localGroupId.value = null })
const accounts = ref([])
const catalog = ref([])
const workspace = ref({ platform_collections: [], account_collections: [], mappings: [] })
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const unavailable = computed(() => loading.value || saving.value || !!loadError.value)
const groupAccounts = computed(() => accounts.value.filter(account => account.group_id === groupId.value).flatMap(account => {
  const platform = catalog.value.find(item => item.key === account.platform)
  if (!platform?.collectionKinds.length) return []
  const accountName = account.remark || account.alias
  return [{
    ...account, collectionType: platform.collectionType,
    kinds: platform.collectionType === 'shared' ? ['shared'] : platform.collectionKinds,
    key: JSON.stringify([account.platform, account.alias]),
    accountName, label: `${accountName} · ${platform.label}`,
  }]
}))
const accountOptions = computed(() => {
  const byAccount = new Map()
  for (const item of workspace.value.account_collections) {
    const key = JSON.stringify([item.platform, item.alias])
    if (!byAccount.has(key)) byAccount.set(key, [])
    byAccount.get(key).push(item)
  }
  return byAccount
})
function accountCollectionLink(platform, alias, kind) {
  if (platform === 'wechat') {
    const query = new URLSearchParams({ account: alias })
    return { href: `${endpoint}/wechat/open?${query}`, menu: '内容与互动 → 合集标签' }
  }
  const link = platformCollectionLink(platform, kind)
    || (platform !== 'bilibili' && platformCollectionLink(platform, 'video'))
  const works = platformWorks(platform)
  return link || (works ? { href: works, menu: platformWorksMenu(platform) || '打开原平台作品管理' } : null)
}

const sourceMappings = computed(() => new Map(workspace.value.mappings.map(row => [
  JSON.stringify([row.platform_collection_id, row.platform, row.alias, row.kind]), row.account_collection_id,
])))
const mappingAccounts = computed(() => groupAccounts.value.map(account => {
  const options = accountOptions.value.get(account.key) || []
  return account.kinds.map(kind => ({
    platform: account.platform, alias: account.alias, accountName: account.accountName, label: account.label,
    kind, collectionType: account.collectionType,
    link: accountCollectionLink(account.platform, account.alias, kind),
    options: options.filter(item => item.kind === 'shared' || item.kind === kind),
  }))
}))
const mappingRows = computed(() => {
  const accounts = mappingAccounts.value
  const rows = workspace.value.platform_collections.filter(collection => collection.group_id === groupId.value).flatMap(collection => {
    if (!accounts.length) return [{ collection, platformSpan: 1, accountSpan: 1, key: `platform-${collection.id}` }]
    const collectionRows = accounts.flatMap(accountKinds => {
      const accountRows = accountKinds.map(account => {
        const key = JSON.stringify([collection.id, account.platform, account.alias, account.kind])
        const targetId = sourceMappings.value.get(key)
        return { ...account, collection, key, targetId, targetName: account.options.find(item => item.id === targetId)?.name || noMappingLabel }
      })
      accountRows[0].accountSpan = accountRows.length
      accountRows[0].accountUnmapped = accountRows.every(row => row.targetId == null)
      return accountRows
    })
    collectionRows[0].platformSpan = collectionRows.length
    collectionRows[0].platformUnmapped = collectionRows.every(row => row.targetId == null)
    return collectionRows
  })
  if (canManageSharedSettings.value && groupId.value != null) rows.push({ key: 'add-platform', collection: { id: null } })
  return rows
})
const columnWidths = computed(() => {
  const rows = mappingRows.value
  const fontFamily = collectionPanel.value ? getComputedStyle(collectionPanel.value).fontFamily : 'sans-serif'
  if (textContext) textContext.font = `14px ${fontFamily}`
  const measured = new Map()
  function textWidth(value = '') {
    if (!measured.has(value)) measured.set(value, textContext?.measureText(value).width ?? Array.from(value).length * 14)
    return measured.get(value)
  }
  function fitColumn(readText, padding, min, max) {
    const width = rows.reduce((widest, row) => Math.max(widest, textWidth(readText(row))), 0)
    return Math.max(min, Math.min(max, Math.ceil(width + padding)))
  }
  // Each account and type reuses its option list across platform collections.
  const optionLists = new Set(rows.map(row => row.options).filter(Boolean))
  const optionsWidth = Array.from(optionLists).reduce((widest, options) => {
    const listWidth = options.reduce((width, option) => width + textWidth(option.name) + 15, 0)
    return Math.max(widest, listWidth)
  }, 0)
  return {
    platform: fitColumn(row => row.collection.name, canManageSharedSettings.value ? 72 : 28, 132, 218),
    account: fitColumn(row => row.accountName, 32, 78, 225),
    kind: rows.some(row => row.kind === 'shared') ? 110 : 88,
    target: fitColumn(row => row.targetName, 52, 180, 290),
    description: Math.max(168, Math.min(345, Math.ceil(optionsWidth + 96))),
  }
})
watch(groupId, () => {
  platformDraft.value = null
  editingMappingKey.value = null
  accountDraft.value = null
})

async function refreshWorkspace() {
  const { data } = await axios.get(endpoint)
  workspace.value = data
}

function mappingCellSpan({ row, columnIndex }) {
  if (row.collection.id === null) return columnIndex === 0 ? [1, 6] : [0, 0]
  if (columnIndex === 0) return row.platformSpan ? [row.platformSpan, 1] : [0, 0]
  if (columnIndex === 1) return row.accountSpan ? [row.accountSpan, 1] : [0, 0]
}

function mappingCellClass({ row, columnIndex }) {
  if (!row.kind) return
  const unmapped = columnIndex === 0 ? row.platformUnmapped
    : columnIndex === 1 ? row.accountUnmapped
    : row.targetId == null
  return unmapped ? 'mapping-cell-unassigned' : ''
}

onActivated(async () => {
  localGroupId.value = null
  loading.value = true
  loadError.value = ''
  try {
    const [platforms, maintenance] = await Promise.all([
      axios.get(api + '/catalog'), axios.get(api + '/account-maintenance'), refreshWorkspace(),
    ])
    catalog.value = platforms.data
    const { groups, accounts: maintenanceAccounts, allow_ungrouped } = maintenance.data
    accounts.value = maintenanceAccounts
    updateGlobalGroups(groups, maintenanceAccounts, allow_ungrouped)
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '加载内容合集失败'
  } finally {
    loading.value = false
  }
})

onDeactivated(() => {
  platformDraft.value = null
  editingMappingKey.value = null
  accountDraft.value = null
})

async function editPlatformRow(row) {
  platformEditError.value = ''
  platformDraft.value = { id: row?.id ?? null, name: row?.name ?? '' }
  await nextTick()
  platformNameInput.value?.focus()
}

async function savePlatformCollection(event) {
  if (event?.isComposing || saving.value || !platformDraft.value?.name.trim()) return
  const { id, name } = platformDraft.value
  saving.value = true
  platformEditError.value = ''
  try {
    const url = `${endpoint}/platform`
    if (id === null) await axios.post(url, { name: name.trim(), group_id: groupId.value }, config)
    else await axios.put(`${url}/${id}`, { name: name.trim() }, config)
    platformDraft.value = null
    await refreshWorkspace()
  } catch (cause) {
    const message = cause.response?.data?.error
    if (platformDraft.value) platformEditError.value = message || '保存平台合集失败'
    else ElMessage.error(message || '平台合集已保存，刷新列表失败')
  } finally {
    saving.value = false
  }
}

async function openMappingEditor(row) {
  editingMappingKey.value = row.key
  accountDraft.value = null
  await nextTick()
  mappingSelect.value?.focus()
}

function closeMappingEditor(row, visible) {
  if (visible || editingMappingKey.value !== row.key) return
  editingMappingKey.value = null
  accountDraft.value = null
}

async function editAccountOption(item) {
  accountEditError.value = ''
  accountDraft.value = { id: item?.id, name: item?.name || '' }
  await nextTick()
  accountNameInput.value?.focus()
}

async function cancelAccountOption() {
  if (saving.value) return
  accountDraft.value = null
  await nextTick()
  mappingSelect.value?.focus()
}

async function saveAccountCollection(row) {
  const { id, name } = accountDraft.value
  if (saving.value || !name.trim()) return
  const { platform, alias, kind } = row
  const url = `${endpoint}/account`
  accountEditError.value = ''
  saving.value = true
  try {
    if (id) await axios.put(`${url}/${id}`, { name: name.trim() }, config)
    else await axios.post(url, { name: name.trim(), platform, alias, kind }, config)
    accountDraft.value = null
    await refreshWorkspace()
  } catch (cause) {
    const message = cause.response?.data?.error || '保存合集或刷新列表失败'
    if (accountDraft.value) accountEditError.value = message
    else ElMessage.error(message)
  } finally {
    saving.value = false
  }
}

async function removeCollection(resource, row) {
  try {
    await ElMessageBox.confirm(`删除「${row.name}」及其相关映射？`, '删除合集', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  if (saving.value) return
  saving.value = true
  try {
    await axios.delete(`${endpoint}/${resource}/${row.id}`, config)
    await refreshWorkspace()
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '删除合集或刷新列表失败')
  } finally {
    saving.value = false
  }
}

async function saveMapping(row, value) {
  if (saving.value) return
  saving.value = true
  try {
    await axios.put(endpoint + '/mapping', {
      platform_collection_id: row.collection.id,
      account_collection_id: value === noMapping ? null : value,
      platform: row.platform, alias: row.alias, kind: row.kind,
    }, config)
    await refreshWorkspace()
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '保存映射或刷新列表失败')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.collection-workspace { max-width: 1540px; min-width: 0; margin: 0 auto; }
.collection-groups { padding: 8px 12px 0; background: #e5edf6; box-shadow: inset 0 -1px var(--collection-tab-border); }
.collection-groups :deep(.el-tabs__header) { margin: 0; }
.collection-groups :deep(.el-tabs__nav-wrap::after), .collection-groups :deep(.el-tabs__active-bar) { display: none; }
.collection-groups :deep(.el-tabs__nav) { gap: 4px; }
.collection-groups :deep(.el-tabs__nav .el-tabs__item) {
  height: 36px;
  padding-inline: 14px;
  border: 1px solid transparent;
  border-bottom: 0;
  border-radius: 8px 8px 0 0;
  color: #455970;
}
.collection-groups :deep(.el-tabs__nav .el-tabs__item:hover) { color: #174d87; }
.collection-groups :deep(.el-tabs__nav .el-tabs__item.is-active) {
  background: var(--collection-header-bg);
  border-color: var(--collection-tab-border);
  color: #174d87;
  font-weight: 600;
}
.collection-panel {
  --collection-border: #e2e9f1;
  --collection-tab-border: #cbd9e7;
  --collection-header-bg: #f4f7fb;
  border: 1px solid var(--collection-border);
  border-radius: 12px;
  overflow: hidden;
  background: #fff;
}
.collection-panel :deep(.el-table) {
  --el-table-border-color: var(--collection-border);
  --el-table-header-bg-color: var(--collection-header-bg);
  --el-table-header-text-color: #1d2939;
  --el-table-row-hover-bg-color: #f4f8fe;
}
.collection-panel :deep(th.el-table__cell) { padding-block: 10px; }
.collection-panel :deep(td.el-table__cell) { padding-block: 9px; }
.collection-panel :deep(td.platform-collection-column) { vertical-align: top; }
.collection-panel :deep(.el-table__body tr > td.el-table__cell.mapping-cell-unassigned) { background-color: #f2f4f6; color: #596575; }
.collection-panel :deep(.mapping-cell-unassigned .kind-label) { background-color: #e5e8ec; color: #596575; }
.collection-panel :deep(.mapping-cell-unassigned .el-select__wrapper) { background-color: #f9fafb; }
.collection-panel :deep(.cell) { padding-inline: 14px; }
.platform-name-cell, .platform-name-controls { display: flex; align-items: center; gap: 8px; }
.platform-name-cell { min-height: 32px; }
.platform-name-editor { max-width: 360px; }
.platform-name-controls { flex-wrap: wrap; }
.platform-name-controls :deep(.el-input) { flex: 1 1 140px; min-width: 0; }
.platform-name-controls :deep(.el-button + .el-button), .platform-name-actions :deep(.el-button + .el-button) { margin-left: 0; }
.platform-name-actions { display: flex; flex: none; gap: 6px; margin-inline-start: auto; opacity: 0; }
.collection-panel :deep(td.platform-collection-column:hover) .platform-name-actions,
.platform-name-cell:focus-within .platform-name-actions { opacity: 1; }
@media (hover: none) { .platform-name-actions { opacity: 1; } }
.collection-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.collection-row-error { margin-top: 4px; font-size: 12px; color: var(--el-color-danger); }
.collection-panel :deep(td.account-mapping-column), .collection-panel :deep(td.account-mapping-column > .cell) { padding: 0; }
.mapping-value, .mapping-option { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.mapping-value { width: 100%; min-height: 50px; padding: 9px 14px; box-sizing: border-box; }
.mapping-value-editable { border: 0; background: transparent; color: inherit; font: inherit; text-align: start; }
.mapping-value-editable:not(:disabled) { cursor: pointer; }
.mapping-value-editable:not(:disabled):hover, .mapping-value-editable:focus-visible {
  background: var(--el-color-primary-light-9);
  outline: 1px solid var(--el-color-primary-light-5);
  outline-offset: -2px;
}
.mapping-edit-hint { flex: none; color: var(--el-color-primary); opacity: 0; }
.mapping-value-editable:not(:disabled):hover .mapping-edit-hint, .mapping-value-editable:focus-visible .mapping-edit-hint { opacity: 1; }
@media (hover: none) { .mapping-value-editable:not(:disabled) .mapping-edit-hint { opacity: 1; } }
.mapping-link { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; color: var(--el-color-primary); }
.mapping-description { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 3px 10px; margin: 0; font-size: 13px; }
.mapping-description dt { font-weight: 600; }
.mapping-description dd { margin: 0; }
.mapping-description-options { display: flex; flex-wrap: wrap; gap: 3px 5px; margin: 0; padding: 0; list-style: none; }
.mapping-description-options li { padding-inline: 5px; border-radius: 4px; background: var(--el-fill-color-light); overflow-wrap: anywhere; }
.mapping-option-actions { display: flex; flex: none; align-items: center; gap: 8px; }
.mapping-option-actions :deep(.el-button + .el-button) { margin-left: 0; }
.mapping-option-editor { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 8px; }
.mapping-option-editor .collection-row-error { grid-column: 1 / -1; margin-top: 0; }
.kind-labels { display: flex; flex-wrap: wrap; gap: 4px; }
.kind-label { display: inline-block; padding: 1px 7px; border-radius: 5px; font-size: 12px; }
.kind-label.video { background: #e8f2ff; color: #245b94; }
.kind-label.note { background: #eeeafb; color: #5b4492; }
.mapping-select { width: min(calc(100% - 28px), 340px); margin: 9px 14px; vertical-align: middle; }
</style>
