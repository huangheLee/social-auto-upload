<template>
  <main class="collection-workspace">
    <el-tabs v-if="orderedGroups.length" v-model="groupId"
      class="collection-groups" aria-label="账号分组">
      <el-tab-pane v-for="group in orderedGroups" :key="group.id" :label="group.name" :name="group.id" />
    </el-tabs>

    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <section class="collection-panel" v-loading="loading" aria-label="合集映射列表">
      <div class="collection-controls">
        <label for="mapping-platform-collection">平台合集</label>
        <el-select id="mapping-platform-collection" v-model="sourceId" placeholder="选择平台合集" filterable
          no-data-text="请先添加平台合集">
          <el-option v-for="item in workspace.platform_collections" :key="item.id" :value="item.id" :label="item.name" />
        </el-select>
        <div class="collection-manager-actions">
          <el-button :disabled="unavailable" @click="platformManagerOpen = true">管理平台合集</el-button>
          <el-button :disabled="unavailable" @click="accountManagerOpen = true">管理账号合集</el-button>
        </div>
      </div>
      <el-table :data="mappingRows" row-key="key"
        :empty-text="!workspace.platform_collections.length ? '暂无平台合集' : !orderedGroups.length ? '暂无账号分组' : '当前分组暂无可映射的账号'">
        <el-table-column label="账号" prop="label" min-width="200" show-overflow-tooltip />
        <el-table-column label="类型" width="88">
          <template #default="{ row }"><span :class="['kind-label', row.kind]">{{ kindLabels[row.kind] }}</span></template>
        </el-table-column>
        <el-table-column label="账号合集" min-width="210">
          <template #default="{ row }">
            <el-select v-if="canManageSharedSettings" class="mapping-select" :model-value="row.targetId"
              filterable clearable allow-create default-first-option
              :aria-label="`${row.label} ${kindLabels[row.kind]}合集`" :disabled="unavailable"
              :placeholder="row.platform === 'kuaishou' && row.kind === 'video' ? '合集名称、ID 或编辑链接' : '选择或输入已有合集名称'"
              :no-data-text="row.platform === 'kuaishou' && row.kind === 'video' ? '输入合集名称、ID 或编辑链接，按回车添加' : '输入平台上已有的合集名，按回车添加'"
              @change="saveMapping(row, $event)">
              <el-option v-for="item in row.options" :key="item.id" :value="item.id" :label="item.name" />
            </el-select>
            <span v-else>{{ row.options.find(item => item.id === row.targetId)?.name || '未映射' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="platformManagerOpen" title="平台合集" width="min(640px, 94vw)"
      append-to-body destroy-on-close :before-close="closeDialog">
      <section class="collection-panel" aria-label="平台合集列表">
        <el-table :data="workspace.platform_collections" row-key="id" empty-text="暂无平台合集" max-height="55dvh">
          <el-table-column label="合集名称" prop="name" min-width="240" show-overflow-tooltip />
          <el-table-column v-if="canManageSharedSettings" width="120" align="right">
            <template #header>
              <AddRowButton label="添加平台合集" :disabled="unavailable" @click="openEditor('platform')" />
            </template>
            <template #default="{ row }">
              <el-button link type="primary" :disabled="unavailable" @click="openEditor('platform', row)">编辑</el-button>
              <el-button link type="danger" :disabled="unavailable" @click="removeCollection('platform', row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </section>
    </el-dialog>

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
              <AddRowButton label="添加账号合集" :disabled="unavailable || !selectedAccount" @click="openEditor('account')" />
            </template>
            <template #default="{ row }">
              <el-button link type="primary" :disabled="unavailable" @click="openEditor('account', row)">编辑</el-button>
              <el-button link type="danger" :disabled="unavailable" @click="removeCollection('account', row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </section>
    </el-dialog>

    <el-dialog v-model="editorOpen" :title="editorTitle" width="min(480px, 92vw)" append-to-body
      :close-on-click-modal="false" :before-close="closeDialog">
      <el-form label-position="top" :disabled="saving" @submit.prevent="saveCollection">
        <el-form-item v-if="draft.resource === 'account'" label="账号"><span>{{ draft.accountLabel }}</span></el-form-item>
        <el-form-item v-if="draft.resource === 'account' && draft.platform === 'bilibili'" label="合集类型">
          <el-radio-group v-if="!draft.id" v-model="draft.kind" aria-label="合集类型">
            <el-radio v-for="kind in draft.kinds" :key="kind" :value="kind">{{ kindLabels[kind] }}</el-radio>
          </el-radio-group>
          <span v-else>{{ kindLabels[draft.kind] }}</span>
        </el-form-item>
        <el-form-item label="合集名称">
          <el-input v-model="draft.name" aria-label="合集名称" :maxlength="draft.resource === 'platform' ? 80 : 200"
            :placeholder="draft.resource === 'account' && draft.platform === 'kuaishou' ? '可填写合集名称、ID 或编辑链接' : undefined" />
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
import { computed, onActivated, onDeactivated, ref, watch } from 'vue'
import { FolderOpened } from '@element-plus/icons-vue'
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
const platformManagerOpen = ref(false)
const accountManagerOpen = ref(false)
const groupId = ref()
const accountKey = ref('')
const sourceId = ref()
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
const sourceMappings = computed(() => new Map(workspace.value.mappings
  .filter(row => row.platform_collection_id === sourceId.value)
  .map(row => [JSON.stringify([row.platform, row.alias, row.kind]), row.account_collection_id])))
const mappingRows = computed(() => sourceId.value ? groupAccounts.value.flatMap(account => account.kinds.map(kind => {
  const key = JSON.stringify([account.platform, account.alias, kind])
  return {
    ...account, key, kind, targetId: sourceMappings.value.get(key),
    options: (accountOptions.value.get(account.key) || []).filter(item => item.kind === 'shared' || item.kind === kind),
  }
})) : [])
const editorTitle = computed(() => (draft.value.id ? '编辑' : '添加') + (draft.value.resource === 'platform' ? '平台合集' : '账号合集'))

watch(groupAccounts, list => {
  if (!list.some(account => account.key === accountKey.value)) accountKey.value = list[0]?.key || ''
})

async function refreshWorkspace() {
  const { data } = await axios.get(endpoint)
  workspace.value = data
  if (!data.platform_collections.some(item => item.id === sourceId.value)) sourceId.value = data.platform_collections[0]?.id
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
  platformManagerOpen.value = false
  accountManagerOpen.value = false
})

function openEditor(resource, row) {
  const account = resource === 'account' ? selectedAccount.value : null
  actionError.value = ''
  draft.value = {
    resource, id: row?.id, name: row?.name || '', platform: account?.platform, alias: account?.alias,
    accountLabel: account?.label, kinds: account?.kinds || [], kind: row?.kind || account?.kinds[0],
  }
  editorOpen.value = true
}

function closeDialog(done) {
  if (!saving.value) done()
}

async function saveCollection() {
  const { resource, id, platform, alias, kind } = draft.value
  const name = draft.value.name.trim()
  if (saving.value || !name) return
  actionError.value = ''
  saving.value = true
  try {
    const url = `${endpoint}/${resource}`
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
  const platformCollectionId = sourceId.value
  saving.value = true
  try {
    await axios.put(endpoint + '/mapping', {
      platform_collection_id: platformCollectionId,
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
.collection-panel :deep(.cell) { padding-inline: 14px; }
.collection-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; min-width: 0; padding: 14px; }
.collection-controls > label { font-size: 14px; font-weight: 600; }
.collection-controls :deep(.el-select) { width: min(100%, 300px); }
.collection-manager-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-inline-start: auto; }
.collection-manager-actions :deep(.el-button + .el-button) { margin-left: 0; }
.collection-link { display: inline-flex; align-items: center; gap: 5px; color: #245b94; font-size: 13px; }
.kind-label { display: inline-block; padding: 1px 7px; border-radius: 5px; font-size: 12px; }
.kind-label.video { background: #e8f2ff; color: #245b94; }
.kind-label.note { background: #eeeafb; color: #5b4492; }
.mapping-select { width: min(100%, 340px); }
.dialog-actions { display: flex; justify-content: flex-end; margin-top: 16px; }
</style>
