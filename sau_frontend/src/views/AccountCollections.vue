<template>
  <main class="collection-workspace">
    <header class="collection-page-header">
      <el-tabs v-if="orderedGroups.length" v-model="selectedGroupId" class="collection-groups" aria-label="账号分组">
        <el-tab-pane v-for="group in orderedGroups" :key="group.id" :label="group.name" :name="group.id" />
      </el-tabs>
      <p v-if="!loading && !loadError" class="collection-counts">
        {{ orderedAccounts.length }} 个账号<span aria-hidden="true">·</span>{{ visibleCollections.length }} 个合集
      </p>
    </header>

    <section ref="collectionPanel" class="collection-panel" v-loading="loading" aria-label="合集关联">
      <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
      <el-table :key="`${selectedGroupId}:${visibleCollections.map(item => item.id).join(',')}`"
        :data="accountTableRows" :fit="false" row-key="id" :row-class-name="({ row }) => row.addRow ? 'collection-add-row' : ''"
        :empty-text="selectedGroupId === undefined ? '暂无账号分组' : '当前分组暂无已添加的账号'">
        <el-table-column label="账号" :width="accountColumnWidth" :resizable="false"
          :fixed="panelWidth >= 460 ? 'left' : false">
          <template #default="{ row: account }">
            <AddRowButton v-if="account.addRow" label="添加账号" :disabled="unavailable" @click="showAccountPicker" />
            <div v-else class="collection-name">
              <OrderHandle v-if="orderedAccounts.length > 1" :label="`拖动排序账号 ${account.label}`"
                :data-order-key="account.id" @dragstart="accountOrder.start($event, account.id, 'row')"
                @dragend="accountOrder.end" @keydown="accountOrder.keyboard($event, account.id)" />
              <div class="collection-account">
                <span class="collection-text" :title="account.label === account.alias ? account.alias : `${account.label} · ${account.alias}`">{{ account.label }}</span>
                <small>{{ platformLabel(account.platform) }}</small>
              </div>
              <a v-for="link in account.links" :key="link.href" class="collection-icon collection-link"
                :href="link.href" target="_blank" rel="noopener noreferrer"
                :title="collectionLinkLabel(account.platform, link)" :aria-label="collectionLinkLabel(account.platform, link)">
                <el-icon aria-hidden="true"><FolderOpened /></el-icon>
              </a>
              <button v-if="canManageSharedSettings" type="button" class="collection-icon collection-edit"
                :aria-label="`修改${platformLabel(account.platform)}合集选项`"
                title="修改平台共有的合集选项" :disabled="unavailable" @click="editPlatform(account)">
                <el-icon><EditPen /></el-icon>
              </button>
              <button v-if="canManageSharedSettings" type="button"
                class="collection-icon collection-remove" :aria-label="`从内容合集移除${account.label}行`"
                title="从内容合集移除该账号行" :disabled="unavailable" @click="removeAccount(account)">×</button>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="类型" :width="typeColumnWidth" :resizable="false">
          <template #default="{ row: account }">
            <span v-if="!account.addRow" class="collection-kinds">
              <span v-for="kind in account.kinds" :key="kind" class="collection-kind" :class="`is-${kind}`">{{ kindLabels[kind] }}</span>
            </span>
          </template>
        </el-table-column>
        <el-table-column v-for="item in visibleCollections" :key="item.id"
          :class-name="`order-column-${item.id}`" :width="collectionColumnWidth" :resizable="false">
          <template #header>
            <el-input v-if="nameDraft?.id === item.id"
              :ref="element => { nameInput = element }" v-model="nameDraft.name"
              aria-label="修改本地合集名称" maxlength="80" :disabled="saving"
              @keydown.enter="saveName(item, $event)" @keydown.esc="cancelNameEdit" />
            <div v-else class="collection-name collection-heading">
              <OrderHandle v-if="visibleCollections.length > 1" :label="`拖动排序合集 ${item.name}`"
                :data-order-key="item.id" @dragstart="collectionOrder.start($event, item.id, 'column')"
                @dragend="collectionOrder.end" @keydown="collectionOrder.keyboard($event, item.id, true)" />
              <div class="collection-account">
                <span class="collection-text" :title="item.name">{{ item.name }}</span>
                <small class="collection-kind" :class="`is-${item.kind}`">{{ kindLabels[item.kind] }}</small>
              </div>
              <div v-if="canManageSharedSettings" class="collection-heading-actions">
                <button type="button" class="collection-icon collection-edit" :aria-label="`修改合集名称 ${item.name}`"
                  title="修改合集名称" :disabled="unavailable" @click="editName(item)">
                  <el-icon><EditPen /></el-icon>
                </button>
                <button type="button" class="collection-icon collection-remove" :aria-label="`删除合集 ${item.name}`"
                  title="删除合集" :disabled="unavailable" @click="remove(item)">×</button>
              </div>
            </div>
          </template>
          <template #default="{ row: account }">
            <div v-if="account.kinds?.includes(item.kind)" class="collection-name">
              <span class="collection-text" :class="item.mappings[account.platform] ? 'linked-collection' : 'unlinked-collection'"
                :title="item.mappings[account.platform]">
                {{ item.mappings[account.platform] || '未关联' }}
              </span>
              <button v-if="canManageSharedSettings" type="button" class="collection-icon collection-edit"
                :aria-label="`修改${item.name}的${account.label}合集关联`"
                title="修改平台共有的合集关联" :disabled="unavailable" @click="editLink(item, account.platform)">
                <el-icon><EditPen /></el-icon>
              </button>
            </div>
            <span v-else-if="!account.addRow" class="unlinked-collection" aria-label="该账号未启用此合集类型">—</span>
          </template>
        </el-table-column>
        <el-table-column v-if="canManageSharedSettings" key="new-collection" :width="addColumnWidth" :resizable="false"
          :fixed="panelWidth >= 460 ? 'right' : false">
          <template #header>
            <AddRowButton label="添加合集" :disabled="unavailable" @click="addRow" />
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="accountPickerOpen" title="添加账号" width="min(480px, 92vw)"
      :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="addAccount">
        <el-form-item label="账号">
          <el-select :model-value="accountDraft.id" filterable placeholder="选择当前分组的账号"
            no-data-text="当前分组没有可添加的账号" @change="selectAccount">
            <el-option v-for="account in availableAccounts" :key="account.id" :value="account.id"
              :label="`${platformLabel(account.platform)} · ${account.label}`" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="accountDraft.id" label="合集类型">
          <el-radio-group v-if="accountDraft.platform === 'bilibili'" :model-value="accountDraft.kinds[0] ?? ''"
            aria-label="合集类型" @update:model-value="kind => { accountDraft.kinds = [kind] }">
            <el-radio v-for="kind in accountDraft.supportedKinds" :key="kind" :value="kind">{{ kindLabels[kind] }}</el-radio>
          </el-radio-group>
          <el-checkbox-group v-else v-model="accountDraft.kinds">
            <el-checkbox v-for="kind in accountDraft.supportedKinds" :key="kind" :value="kind"
              :disabled="accountDraft.supportedKinds.length === 1">{{ kindLabels[kind] }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-alert v-if="actionError" :title="actionError" type="error" :closable="false" show-icon />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="accountPickerOpen = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving" :disabled="!accountDraft.kinds.length">添加</el-button>
        </div>
      </el-form>
    </el-dialog>

    <el-dialog v-model="newCollectionOpen" title="添加合集" width="min(480px, 92vw)"
      :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="submitRow">
        <el-form-item label="合集类型">
          <el-radio-group v-model="newRow.kind" aria-label="合集类型">
            <el-radio v-for="(label, kind) in kindLabels" :key="kind" :value="kind">{{ label }}</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="合集名称">
          <el-input v-model="newRow.name" maxlength="80" aria-label="新本地合集名称" placeholder="输入合集名称" />
        </el-form-item>
        <el-alert v-if="actionError" :title="actionError" type="error" :closable="false" show-icon />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="newCollectionOpen = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving" :disabled="!newRow.name.trim()">添加</el-button>
        </div>
      </el-form>
    </el-dialog>

    <el-dialog v-model="linkOpen" title="修改平台合集关联"
      width="min(480px, 92vw)" :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="saveLink">
        <el-form-item :label="`${linkDraft.rowName} · ${platformLabel(linkDraft.platform)}`">
          <small>同平台账号共用此关联。</small>
          <el-select v-model="linkDraft.name" automatic-dropdown filterable clearable
            aria-label="平台合集" placeholder="选择合集" no-data-text="请先在账号行录入平台合集选项">
            <el-option v-for="name in knownNames(linkDraft.platform, linkDraft.kind)" :key="name" :label="name" :value="name" />
          </el-select>
        </el-form-item>
        <el-alert v-if="actionError" :title="actionError" type="error" :closable="false" show-icon />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="linkOpen = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving">保存</el-button>
        </div>
      </el-form>
    </el-dialog>

    <el-dialog v-model="platformOpen" title="维护平台合集选项"
      width="min(480px, 92vw)" :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="savePlatform">
        <el-form-item label="平台">
          <span>{{ platformLabel(platformDraft.platform) }}</span>
        </el-form-item>
        <el-form-item v-if="platformDraft.platform === 'bilibili'" label="合集类型">
          <el-radio-group :model-value="platformDraft.kind" @change="selectPlatformKind">
            <el-radio v-for="kind in platformDraft.kinds" :key="kind" :value="kind">{{ kindLabels[kind] }}</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="平台已有合集名称">
          <el-input v-model="platformDraft.names" type="textarea" :rows="4"
            placeholder="每行一个名称，可从平台创作后台复制粘贴" />
          <small v-if="platformDraft.platform !== 'bilibili'">视频和图文共用这些合集选项。</small>
        </el-form-item>
        <el-alert v-if="actionError" :title="actionError" type="error" :closable="false" show-icon />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="platformOpen = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving">保存</el-button>
        </div>
      </el-form>
    </el-dialog>
  </main>
</template>

<script setup>
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, ref } from 'vue'
import { EditPen, FolderOpened } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import AddRowButton from '../components/AddRowButton.vue'
import OrderHandle from '../components/OrderHandle.vue'
import { canManageSharedSettings } from '../stores/workspaceAccess'
import { useListOrder } from '../utils/listOrder'
import { platformCollectionLink } from '../utils/platformLinks'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const endpoint = api + '/collections'
const config = { headers: { 'X-SAU-Web': '1' } }
const kindLabels = { video: '视频', note: '图文' }
const collections = ref([])
const platformOptions = ref([])
const catalog = ref([])
const accounts = ref([])
const accountSelections = ref([])
const groups = ref([])
const selectedGroupId = ref()
const orderedGroups = useListOrder('account-groups', groups, group => group.id).items
const groupAccounts = computed(() => accounts.value.filter(account => account.group_id === selectedGroupId.value))
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const actionError = ref('')
const platformOpen = ref(false)
const linkOpen = ref(false)
const linkDraft = ref({})
const nameDraft = ref(null)
const nameInput = ref(null)
const platformDraft = ref({})
const newCollectionOpen = ref(false)
const newRow = ref({ kind: 'video', name: '' })
const accountPickerOpen = ref(false)
const accountDraft = ref({ id: '', kinds: [], supportedKinds: [] })

const unavailable = computed(() => !canManageSharedSettings.value || loading.value || saving.value || !!loadError.value)
const collectionOrder = useListOrder('collections:all', collections, row => row.id)
const visibleCollections = collectionOrder.items
const collectionPanel = ref(null)
const panelWidth = ref(0)
const typeColumnWidth = 112
const addColumnWidth = 56
const accountColumnWidth = computed(() => Math.max(192, Math.min(264, Math.floor(panelWidth.value * 0.24))))
const collectionColumnWidth = computed(() => {
  const reservedWidth = accountColumnWidth.value + typeColumnWidth + (canManageSharedSettings.value ? addColumnWidth : 0)
  const availablePerCollection = (panelWidth.value - reservedWidth) / Math.max(1, visibleCollections.value.length)
  return Math.max(160, Math.min(380, Math.floor(availablePerCollection)))
})
let panelObserver

onMounted(() => {
  panelObserver = new ResizeObserver(([entry]) => {
    if (entry.contentRect.width > 0) panelWidth.value = entry.contentRect.width
  })
  panelObserver.observe(collectionPanel.value)
})
onBeforeUnmount(() => panelObserver?.disconnect())

const groupCollectionAccounts = computed(() => groupAccounts.value.map(account => {
  const { platform, alias } = account
  const supportedKinds = catalog.value.find(item => item.key === platform)?.collectionKinds || []
  const selection = accountSelections.value.find(row => row.platform === platform && row.alias === alias)
  const kinds = supportedKinds.filter(kind => selection
    ? selection.kinds.includes(kind)
    : platformOptions.value.some(row => row.platform === platform && ['shared', kind].includes(row.kind))
      || collections.value.some(row => row.kind === kind && row.mappings[platform]))
  const links = new Map()
  for (const kind of kinds) {
    const link = platformCollectionLink(platform, kind)
    if (link && !links.has(link.href)) links.set(link.href, { ...link, kind })
  }
  return { ...account, id: JSON.stringify([platform, alias]), label: account.remark || alias,
    supportedKinds, kinds, links: [...links.values()] }
}))
const accountRows = computed(() => groupCollectionAccounts.value.filter(account => account.kinds.length))
const accountOrder = useListOrder(() => `collection-accounts:all:${selectedGroupId.value}`, accountRows, account => account.id)
const orderedAccounts = accountOrder.items
const availableAccounts = computed(() => groupCollectionAccounts.value.filter(account =>
  account.supportedKinds.length && !account.kinds.length,
))
const accountTableRows = computed(() => canManageSharedSettings.value && selectedGroupId.value !== undefined
  ? [...orderedAccounts.value, { id: 'add-row', addRow: true }]
  : orderedAccounts.value)

function platformLabel(key) {
  return catalog.value.find(platform => platform.key === key)?.label || key
}

function collectionLinkLabel(platform, { menu, kind }) {
  return `打开${platformLabel(platform)}${platform === 'bilibili' ? kindLabels[kind] : ''}合集列表${menu ? `（${menu}）` : ''}，在新标签页打开`
}

function knownNames(platform, kind) {
  const optionKind = platform === 'bilibili' ? kind : 'shared'
  return [...new Set([
    ...(platformOptions.value.find(row => row.platform === platform && row.kind === optionKind)?.names || []),
    ...collections.value.filter(row => optionKind === 'shared' || row.kind === kind)
      .map(row => row.mappings[platform]).filter(Boolean),
  ])]
}

async function editName(row) {
  nameDraft.value = { id: row.id, name: row.name }
  await nextTick()
  nameInput.value?.focus()
  nameInput.value?.select()
}

function cancelNameEdit() {
  if (!saving.value) nameDraft.value = null
}

function editPlatform({ platform, kinds }) {
  platformDraft.value = { platform, kinds }
  selectPlatformKind(kinds[0])
  actionError.value = ''
  platformOpen.value = true
}

function selectPlatformKind(kind) {
  const { platform } = platformDraft.value
  Object.assign(platformDraft.value, { kind, names: knownNames(platform, kind).join('\n') })
  actionError.value = ''
}

function addRow() {
  newRow.value = { kind: 'video', name: '' }
  actionError.value = ''
  newCollectionOpen.value = true
}

async function submitRow() {
  const { kind, name } = newRow.value
  if (saving.value || !name.trim()) return
  saving.value = true
  try {
    await saveRow({ kind, name, mappings: {} })
    newCollectionOpen.value = false
  } catch (cause) {
    actionError.value = cause.response?.data?.error || '保存合集失败'
  } finally {
    saving.value = false
  }
}

function showAccountPicker() {
  accountDraft.value = { id: '', kinds: [], supportedKinds: [] }
  actionError.value = ''
  accountPickerOpen.value = true
}

function selectAccount(id) {
  const account = availableAccounts.value.find(item => item.id === id)
  if (!account) return
  const { platform, supportedKinds } = account
  accountDraft.value = { id, platform, supportedKinds, kinds: supportedKinds.length === 1 ? [...supportedKinds] : [] }
}

async function addAccount() {
  const { id, kinds } = accountDraft.value
  const account = availableAccounts.value.find(item => item.id === id)
  if (saving.value || !account || !kinds.length) return
  saving.value = true
  actionError.value = ''
  try {
    await saveAccountKinds(account, kinds)
    accountPickerOpen.value = false
  } catch (cause) {
    actionError.value = cause.response?.data?.error || '添加账号失败'
  } finally {
    saving.value = false
  }
}

async function saveAccountKinds({ platform, alias }, kinds) {
  const { data } = await axios.put(endpoint + '/accounts', { platform, alias, kinds }, config)
  accountSelections.value = [...accountSelections.value.filter(row => row.platform !== platform || row.alias !== alias), data]
}

function closeDialog(done) {
  if (!saving.value) done()
}

async function saveRow(row) {
  const { id, kind, name, mappings } = row
  const body = { kind, name, mappings }
  const { data } = id ? await axios.put(`${endpoint}/${id}`, body, config) : await axios.post(endpoint, body, config)
  collections.value = [...collections.value.filter(item => item.id !== data.id), data]
    .sort((first, second) => first.name.localeCompare(second.name, 'zh-CN'))
}

async function saveName(row, event) {
  if (saving.value || event.isComposing || event.keyCode === 229) return
  const name = nameDraft.value.name.trim()
  if (!name) {
    ElMessage.warning('请填写本地合集名称')
    return
  }
  if (name === row.name) {
    cancelNameEdit()
    return
  }
  saving.value = true
  try {
    await saveRow({ ...row, name })
    nameDraft.value = null
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '保存合集失败')
  } finally {
    saving.value = false
    await nextTick()
    nameInput.value?.focus()
  }
}

async function savePlatform() {
  if (saving.value) return
  const { kind, platform, names } = platformDraft.value
  if (!platform) {
    actionError.value = '请选择平台'
    return
  }
  saving.value = true
  try {
    await savePlatformOptions(kind, platform, names.split(/\r?\n/).map(name => name.trim()).filter(Boolean))
    platformOpen.value = false
  } catch (cause) {
    actionError.value = cause.response?.data?.error || '保存平台合集选项失败'
  } finally {
    saving.value = false
  }
}

async function savePlatformOptions(kind, platform, names) {
  const { data } = await axios.put(`${endpoint}/platform-options/${kind}/${platform}`, { names }, config)
  const index = platformOptions.value.findIndex(row => row.kind === data.kind && row.platform === platform)
  if (index < 0) platformOptions.value.push(data)
  else platformOptions.value[index] = data
}

function editLink(row, platform) {
  linkDraft.value = { id: row.id, kind: row.kind, rowName: row.name, platform, name: row.mappings[platform] || '' }
  actionError.value = ''
  linkOpen.value = true
}

async function saveLink() {
  if (saving.value) return
  const { id, platform, name } = linkDraft.value
  const row = collections.value.find(item => item.id === id)
  if (!row) {
    actionError.value = '本地合集已不存在，请刷新页面'
    return
  }
  if (name === (row.mappings[platform] || '')) {
    linkOpen.value = false
    return
  }
  const mappings = { ...row.mappings }
  if (name) mappings[platform] = name
  else delete mappings[platform]
  actionError.value = ''
  saving.value = true
  try {
    await saveRow({ ...row, mappings })
    linkOpen.value = false
  } catch (cause) {
    actionError.value = cause.response?.data?.error || '保存平台关联失败'
  } finally {
    saving.value = false
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(`删除本地合集「${row.name}」及其平台关联？`, '删除合集', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  saving.value = true
  try {
    await axios.delete(`${endpoint}/${row.id}`, config)
    collections.value = collections.value.filter(item => item.id !== row.id)
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '删除合集失败')
  } finally {
    saving.value = false
  }
}

async function removeAccount(account) {
  try {
    await ElMessageBox.confirm(`从「内容合集」移除账号行「${account.label}」？`, '移除账号行', {
      type: 'warning', confirmButtonText: '移除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  saving.value = true
  try {
    await saveAccountKinds(account, [])
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '移除账号行失败')
  } finally {
    saving.value = false
  }
}

onActivated(async () => {
  loading.value = true
  loadError.value = ''
  try {
    const [platforms, saved, options, maintenance, selections] = await Promise.all([
      axios.get(api + '/catalog'), axios.get(endpoint), axios.get(endpoint + '/platform-options'),
      axios.get(api + '/account-maintenance'), axios.get(endpoint + '/accounts'),
    ])
    accounts.value = maintenance.data.accounts
    groups.value = maintenance.data.groups
    if (!orderedGroups.value.some(group => group.id === selectedGroupId.value)) {
      selectedGroupId.value = orderedGroups.value.find(group =>
        accounts.value.some(account => account.group_id === group.id),
      )?.id ?? orderedGroups.value[0]?.id
    }
    catalog.value = platforms.data
    collections.value = saved.data
    platformOptions.value = options.data
    accountSelections.value = selections.data
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '加载合集失败'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.collection-workspace {
  --collection-ink: #1d2939;
  --collection-muted: #56677a;
  --collection-border: #e2e9f1;
  --collection-header: #f4f7fb;
  max-width: 1540px;
  min-width: 0;
  margin: 0 auto;
  color: var(--collection-ink);
}
.collection-page-header { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 20px; margin-bottom: 14px; }
.collection-counts { margin: 0 0 0 auto; color: var(--collection-muted); font-size: 13px; font-variant-numeric: tabular-nums; }
.collection-counts span { margin-inline: 8px; }
.collection-groups { flex: 1 1 280px; min-width: 0; }
.collection-groups :deep(.el-tabs__header) { margin: 0; }
.collection-groups :deep(.el-tabs__nav-wrap::after),
.collection-groups :deep(.el-tabs__active-bar) { display: none; }
.collection-groups :deep(.el-tabs__nav) { gap: 6px; }
.collection-groups :deep(.el-tabs__nav .el-tabs__item) {
  height: 36px;
  border: 1px solid transparent;
  border-radius: 7px;
  padding-inline: 14px;
  color: var(--collection-muted);
  font-size: 13px;
}
.collection-groups :deep(.el-tabs__item:hover) { background: #f0f5fb; }
.collection-groups :deep(.el-tabs__item.is-active) { border-color: #cfe0f5; background: #eaf3fe; color: #174d87; font-weight: 600; }
.collection-panel {
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--collection-border);
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 2px 8px #172b4d09;
}
.collection-panel > :deep(.el-alert) { border-radius: 0; }
.collection-panel :deep(.el-table) {
  --el-table-border-color: var(--collection-border);
  --el-table-header-bg-color: var(--collection-header);
  --el-table-header-text-color: var(--collection-ink);
  --el-table-text-color: var(--collection-ink);
  --el-table-row-hover-bg-color: #f4f8fe;
}
.collection-panel :deep(.el-table__header-wrapper) { background: var(--collection-header); }
.collection-panel :deep(th.el-table__cell) { padding-block: 12px; }
.collection-panel :deep(td.el-table__cell) { padding-block: 11px; }
.collection-panel :deep(.cell) { padding-inline: 12px; }
.collection-panel :deep(.collection-add-row td) { background: #fafcff; border-bottom: 0; }
.collection-panel :deep(.el-table__empty-text) { color: var(--collection-muted); line-height: 1.5; }
.collection-account { display: grid; min-width: 0; align-items: start; gap: 4px; line-height: 1.4; }
.collection-account > .collection-text { font-weight: 600; }
.collection-account small { color: var(--collection-muted); font-size: 12px; }
.collection-kinds { display: flex; flex-wrap: wrap; gap: 4px; }
.collection-kind {
  justify-self: start;
  display: inline-flex;
  align-items: center;
  border-radius: 5px;
  padding: 1px 6px;
  font-size: 12px;
  font-weight: 500;
  line-height: 19px;
  white-space: nowrap;
}
.collection-kind.is-video { background: #e8f2ff; color: #245b94; }
.collection-kind.is-note { background: #eeeafb; color: #5b4492; }
.collection-name { display: flex; align-items: center; gap: 4px; min-width: 0; }
.collection-heading { position: relative; }
.collection-heading-actions {
  position: absolute;
  inset-inline-end: 0;
  top: 50%;
  transform: translateY(-50%);
  display: flex;
  gap: 2px;
  border-radius: 5px;
  background: var(--collection-header);
  opacity: 0;
  pointer-events: none;
}
.collection-heading:hover .collection-heading-actions,
.collection-heading:focus-within .collection-heading-actions { opacity: 1; }
.collection-name span { overflow-wrap: anywhere; }
.collection-text { display: -webkit-box; min-width: 0; overflow: hidden; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.linked-collection { font-weight: 500; }
.unlinked-collection { color: var(--collection-muted); font-size: 12px; }
.collection-icon { display: inline-grid; flex: none; place-items: center; width: 30px; height: 30px; padding: 0; border: 1px solid transparent; border-radius: 6px; background: transparent; color: #337ecc; font: inherit; cursor: pointer; }
.collection-icon:focus-visible { outline: 2px solid currentColor; outline-offset: -2px; }
.collection-icon:disabled { cursor: not-allowed; opacity: .45; }
.collection-edit:hover:not(:disabled), .collection-link:hover { background: #d9ecff; }
.collection-remove { color: #b23b3b; font-size: 17px; }
.collection-remove:hover:not(:disabled) { background: #fef0f0; }
.collection-name .collection-icon { width: 26px; height: 26px; opacity: 0; pointer-events: none; }
.collection-name:hover .collection-icon, .collection-name:focus-within .collection-icon { opacity: 1; pointer-events: auto; }
@media (hover: none) {
  .collection-name .collection-icon { opacity: 1; pointer-events: auto; }
  .collection-heading-actions { position: static; transform: none; opacity: 1; }
}
.dialog-actions { display: flex; justify-content: flex-end; margin-top: 16px; }
</style>
