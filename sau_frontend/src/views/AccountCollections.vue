<template>
  <main class="collection-workspace">
    <el-tabs v-if="orderedGroups.length" v-model="groupId"
      class="collection-groups" aria-label="账号分组">
      <el-tab-pane v-for="group in orderedGroups" :key="group.id" :label="group.name" :name="group.id" />
    </el-tabs>

    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <section class="collection-panel" v-loading="loading" aria-label="合集映射列表">
      <div class="collection-controls collection-manager-actions">
        <el-button :disabled="unavailable" @click="accountManagerOpen = true">管理账号合集</el-button>
      </div>
      <el-table :data="mappingRows" row-key="key" :span-method="mappingCellSpan" empty-text="暂无平台合集">
        <el-table-column label="平台合集" min-width="245" class-name="platform-collection-column">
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
        <el-table-column label="账号" prop="label" min-width="165" show-overflow-tooltip>
          <template #default="{ row }">{{ row.label || '—' }}</template>
        </el-table-column>
        <el-table-column label="类型" width="88">
          <template #default="{ row }"><span v-if="row.kind" :class="['kind-label', row.kind]">{{ kindLabels[row.kind] }}</span></template>
        </el-table-column>
        <el-table-column label="账号合集" min-width="210">
          <template #default="{ row }">
            <el-select v-if="row.kind && canManageSharedSettings" class="mapping-select" :model-value="row.targetId"
              filterable clearable allow-create default-first-option
              :aria-label="`${row.collection.name} · ${row.label} ${kindLabels[row.kind]}合集`" :disabled="unavailable"
              :placeholder="row.platform === 'kuaishou' && row.kind === 'video' ? '合集名称、ID 或编辑链接' : '选择或输入已有合集名称'"
              :no-data-text="row.platform === 'kuaishou' && row.kind === 'video' ? '输入合集名称、ID 或编辑链接，按回车添加' : '输入平台上已有的合集名，按回车添加'"
              @change="saveMapping(row, $event)">
              <el-option v-for="item in row.options" :key="item.id" :value="item.id" :label="item.name" />
            </el-select>
            <span v-else-if="row.kind">{{ row.options.find(item => item.id === row.targetId)?.name || '未映射' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="accountManagerOpen" title="账号合集" width="min(760px, 94vw)"
      append-to-body destroy-on-close :before-close="closeDialog">
      <el-tabs v-if="orderedGroups.length" v-model="groupId" class="collection-groups" aria-label="账号合集分组">
        <el-tab-pane v-for="group in orderedGroups" :key="group.id" :label="group.name" :name="group.id" />
      </el-tabs>
      <section class="collection-panel" aria-label="账号合集列表">
        <div v-if="groupAccounts.length" class="collection-controls">
          <label for="collection-account">账号</label>
          <el-select id="collection-account" v-model="accountKey" placeholder="选择账号" filterable>
            <el-option v-for="account in groupAccounts" :key="account.key" :value="account.key" :label="account.label" />
          </el-select>
          <a v-for="link in accountLinks" :key="link.href" :href="link.href" target="_blank" rel="noopener noreferrer"
            class="collection-link" :title="link.menu">
            <el-icon aria-hidden="true"><FolderOpened /></el-icon>{{ link.label }}
          </a>
        </div>
        <el-table :data="selectedAccountCollections" row-key="id" max-height="50dvh"
          :empty-text="orderedGroups.length ? (selectedAccount ? '当前账号暂无合集' : '当前分组暂无可维护合集的账号') : '暂无账号分组'">
          <el-table-column label="合集名称" prop="name" min-width="220" show-overflow-tooltip />
          <el-table-column v-if="selectedAccount?.platform === 'bilibili'" label="类型" width="96">
            <template #default="{ row }"><span :class="['kind-label', row.kind]">{{ kindLabels[row.kind] }}</span></template>
          </el-table-column>
          <el-table-column v-if="canManageSharedSettings" width="120" align="right">
            <template #header>
              <AddRowButton label="添加账号合集" :disabled="unavailable || !selectedAccount" @click="openAccountEditor()" />
            </template>
            <template #default="{ row }">
              <el-button link type="primary" :disabled="unavailable" @click="openAccountEditor(row)">编辑</el-button>
              <el-button link type="danger" :disabled="unavailable" @click="removeCollection('account', row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </section>
    </el-dialog>

    <el-dialog v-model="editorOpen" :title="editorTitle" width="min(480px, 92vw)" append-to-body
      :close-on-click-modal="false" :before-close="closeDialog">
      <el-form label-position="top" :disabled="saving" @submit.prevent="saveAccountCollection">
        <el-form-item label="账号"><span>{{ draft.accountLabel }}</span></el-form-item>
        <el-form-item v-if="draft.platform === 'bilibili'" label="合集类型">
          <el-radio-group v-if="!draft.id" v-model="draft.kind" aria-label="合集类型">
            <el-radio v-for="kind in draft.kinds" :key="kind" :value="kind">{{ kindLabels[kind] }}</el-radio>
          </el-radio-group>
          <span v-else>{{ kindLabels[draft.kind] }}</span>
        </el-form-item>
        <el-form-item label="合集名称">
          <el-input v-model="draft.name" aria-label="合集名称" :maxlength="200"
            :placeholder="draft.platform === 'kuaishou' ? '可填写合集名称、ID 或编辑链接' : undefined" />
        </el-form-item>
        <el-alert v-if="actionError" :title="actionError" type="error" show-icon :closable="false" />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="editorOpen = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving" :disabled="!draft.name.trim()">保存</el-button>
        </div>
      </el-form>
    </el-dialog>
  </main>
</template>

<script setup>
import { computed, nextTick, onActivated, onDeactivated, ref, watch } from 'vue'
import { Delete, EditPen, FolderOpened } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import AddRowButton from '../components/AddRowButton.vue'
import { canManageSharedSettings } from '../stores/workspaceAccess'
import { useListOrder } from '../utils/listOrder'
import { platformCollectionLink } from '../utils/platformLinks'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const endpoint = api + '/collections/workspace'
const config = { headers: { 'X-SAU-Web': '1' } }
const kindLabels = { video: '视频', note: '图文' }
const platformDraft = ref(null)
const platformNameInput = ref()
const platformEditError = ref('')
const accountManagerOpen = ref(false)
const groupId = ref()
const accountKey = ref('')
const groups = ref([])
const orderedGroups = useListOrder('account-groups', groups, group => group.id).items
const accounts = ref([])
const catalog = ref([])
const workspace = ref({ platform_collections: [], account_collections: [], mappings: [] })
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const actionError = ref('')
const editorOpen = ref(false)
const draft = ref({ name: '' })
const unavailable = computed(() => loading.value || saving.value || !!loadError.value)
const groupAccounts = computed(() => accounts.value.filter(account => account.group_id === groupId.value).flatMap(account => {
  const platform = catalog.value.find(item => item.key === account.platform)
  if (!platform?.collectionKinds.length) return []
  return [{
    ...account, kinds: platform.collectionKinds, key: JSON.stringify([account.platform, account.alias]),
    label: `${account.remark || account.alias} · ${platform.label}`,
  }]
}))
const selectedAccount = computed(() => groupAccounts.value.find(account => account.key === accountKey.value))
const accountOptions = computed(() => {
  const byAccount = new Map()
  for (const item of workspace.value.account_collections) {
    const key = JSON.stringify([item.platform, item.alias])
    if (!byAccount.has(key)) byAccount.set(key, [])
    byAccount.get(key).push(item)
  }
  return byAccount
})
const selectedAccountCollections = computed(() => accountOptions.value.get(accountKey.value) || [])
const accountLinks = computed(() => {
  const account = selectedAccount.value
  if (account?.platform === 'wechat') {
    const query = new URLSearchParams({ account: account.alias })
    return [{ href: `${endpoint}/wechat/open?${query}`, label: '打开平台合集', menu: '内容与互动 → 合集标签' }]
  }
  const destinations = new Map()
  for (const kind of account?.kinds || []) {
    const link = platformCollectionLink(account.platform, kind)
    if (link && !destinations.has(link.href)) {
      destinations.set(link.href, { ...link, label: account.platform === 'bilibili' ? `打开${kindLabels[kind]}合集` : '打开平台合集' })
    }
  }
  return [...destinations.values()]
})
const sourceMappings = computed(() => new Map(workspace.value.mappings.map(row => [
  JSON.stringify([row.platform_collection_id, row.platform, row.alias, row.kind]), row.account_collection_id,
])))
const mappingAccounts = computed(() => groupAccounts.value.flatMap(account => account.kinds.map(kind => ({
  ...account, kind,
  options: (accountOptions.value.get(account.key) || []).filter(item => item.kind === 'shared' || item.kind === kind),
}))))
const mappingRows = computed(() => {
  const accounts = mappingAccounts.value
  const rows = workspace.value.platform_collections.flatMap(collection => {
    if (!accounts.length) return [{ collection, platformSpan: 1, key: `platform-${collection.id}` }]
    return accounts.map((account, index) => {
      const key = JSON.stringify([collection.id, account.platform, account.alias, account.kind])
      return { ...account, collection, key, platformSpan: index === 0 ? accounts.length : 0, targetId: sourceMappings.value.get(key) }
    })
  })
  if (canManageSharedSettings.value) rows.push({ key: 'add-platform', collection: { id: null } })
  return rows
})
const editorTitle = computed(() => draft.value.id ? '编辑账号合集' : '添加账号合集')

watch(groupAccounts, list => {
  if (!list.some(account => account.key === accountKey.value)) accountKey.value = list[0]?.key || ''
})

async function refreshWorkspace() {
  const { data } = await axios.get(endpoint)
  workspace.value = data
}

function mappingCellSpan({ row, columnIndex }) {
  if (row.collection.id === null) return columnIndex === 0 ? [1, 4] : [0, 0]
  if (columnIndex === 0) return row.platformSpan ? [row.platformSpan, 1] : [0, 0]
}

onActivated(async () => {
  loading.value = true
  loadError.value = ''
  try {
    const [platforms, maintenance] = await Promise.all([
      axios.get(api + '/catalog'), axios.get(api + '/account-maintenance'), refreshWorkspace(),
    ])
    catalog.value = platforms.data
    accounts.value = maintenance.data.accounts
    groups.value = maintenance.data.groups
    if (!orderedGroups.value.some(group => group.id === groupId.value)) {
      groupId.value = orderedGroups.value.find(group => accounts.value.some(account => account.group_id === group.id))?.id
        ?? orderedGroups.value[0]?.id
    }
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '加载内容合集失败'
  } finally {
    loading.value = false
  }
})

onDeactivated(() => {
  editorOpen.value = false
  platformDraft.value = null
  accountManagerOpen.value = false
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
    if (id === null) await axios.post(url, { name: name.trim() }, config)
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

function openAccountEditor(row) {
  const account = selectedAccount.value
  actionError.value = ''
  draft.value = {
    id: row?.id, name: row?.name || '', platform: account?.platform, alias: account?.alias,
    accountLabel: account?.label, kinds: account?.kinds || [], kind: row?.kind || account?.kinds[0],
  }
  editorOpen.value = true
}

function closeDialog(done) {
  if (!saving.value) done()
}

async function saveAccountCollection() {
  const { id, platform, alias, kind } = draft.value
  const name = draft.value.name.trim()
  if (saving.value || !name) return
  actionError.value = ''
  saving.value = true
  try {
    const url = `${endpoint}/account`
    if (id) await axios.put(`${url}/${id}`, { name }, config)
    else await axios.post(url, { name, platform, alias, kind }, config)
    editorOpen.value = false
    await refreshWorkspace()
  } catch (cause) {
    const message = cause.response?.data?.error || '保存合集或刷新列表失败'
    if (editorOpen.value) actionError.value = message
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
      account_collection_id: typeof value === 'number' ? value : null,
      account_collection_name: typeof value === 'string' ? value.trim() || null : null,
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
.collection-groups { margin-bottom: 14px; }
.collection-groups :deep(.el-tabs__header) { margin: 0; }
.collection-groups :deep(.el-tabs__nav-wrap::after), .collection-groups :deep(.el-tabs__active-bar) { display: none; }
.collection-groups :deep(.el-tabs__nav) { gap: 6px; }
.collection-groups :deep(.el-tabs__nav .el-tabs__item) { height: 34px; padding-inline: 12px; border-radius: 7px; color: #56677a; }
.collection-groups :deep(.el-tabs__item.is-active) { background: #eaf3fe; color: #174d87; font-weight: 600; }
.collection-panel { --collection-border: #e2e9f1; border: 1px solid var(--collection-border); border-radius: 12px; overflow: hidden; background: #fff; }
.collection-panel :deep(.el-table) {
  --el-table-border-color: var(--collection-border);
  --el-table-header-bg-color: #f4f7fb;
  --el-table-header-text-color: #1d2939;
  --el-table-row-hover-bg-color: #f4f8fe;
}
.collection-panel :deep(th.el-table__cell) { padding-block: 10px; }
.collection-panel :deep(td.el-table__cell) { padding-block: 9px; }
.collection-panel :deep(td.platform-collection-column) { vertical-align: top; }
.collection-panel :deep(.cell) { padding-inline: 14px; }
.platform-name-cell, .platform-name-controls { display: flex; align-items: center; gap: 8px; }
.platform-name-cell { min-height: 32px; }
.platform-name-editor { max-width: 360px; }
.platform-name-controls :deep(.el-input) { flex: 1; min-width: 0; }
.platform-name-controls :deep(.el-button + .el-button), .platform-name-actions :deep(.el-button + .el-button) { margin-left: 0; }
.platform-name-actions { display: flex; flex: none; gap: 6px; margin-inline-start: auto; opacity: 0; }
.collection-panel :deep(td.platform-collection-column:hover) .platform-name-actions,
.platform-name-cell:focus-within .platform-name-actions { opacity: 1; }
@media (hover: none) { .platform-name-actions { opacity: 1; } }
.collection-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.collection-row-error { margin-top: 4px; font-size: 12px; color: var(--el-color-danger); }
.collection-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; min-width: 0; padding: 14px; }
.collection-controls > label { font-size: 14px; font-weight: 600; }
.collection-controls :deep(.el-select) { width: min(100%, 300px); }
.collection-manager-actions { justify-content: flex-end; }
.collection-link { display: inline-flex; align-items: center; gap: 5px; color: #245b94; font-size: 13px; }
.kind-label { display: inline-block; padding: 1px 7px; border-radius: 5px; font-size: 12px; }
.kind-label.video { background: #e8f2ff; color: #245b94; }
.kind-label.note { background: #eeeafb; color: #5b4492; }
.mapping-select { width: min(100%, 340px); }
.dialog-actions { display: flex; justify-content: flex-end; margin-top: 16px; }
</style>
