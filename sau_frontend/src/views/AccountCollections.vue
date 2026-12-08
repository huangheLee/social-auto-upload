<template>
  <main class="collection-workspace" :class="{ embedded: embeddedKind }">
    <el-tabs v-if="!embeddedKind" v-model="selectedKind" aria-label="合集类型">
      <el-tab-pane label="视频" name="video" />
      <el-tab-pane label="图文" name="note" />
    </el-tabs>
    <el-tabs v-if="orderedGroups.length" v-model="selectedGroupId" aria-label="账号分组">
      <el-tab-pane v-for="group in orderedGroups" :key="group.id" :label="group.name" :name="group.id" />
    </el-tabs>

    <section class="collection-panel" v-loading="loading">
      <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
      <el-table :key="`${kind}:${selectedGroupId}:${visibleCollections.map(item => item.id).join(',')}`"
        :data="accountTableRows" row-key="id" empty-text="暂无可关联的账号或平台">
        <el-table-column label="账号" min-width="230" fixed="left">
          <template #header>
            <span>账号</span>
            <div v-if="collectionLinks.length" class="platform-collection-links">
              <a v-for="{ platform, href, menu } in collectionLinks" :key="platform" class="platform-collection-link"
                :href="href" target="_blank" rel="noopener noreferrer"
                :title="collectionLinkLabel(platform, menu)" :aria-label="collectionLinkLabel(platform, menu)">
                {{ platformLabel(platform) }}<el-icon aria-hidden="true"><Link /></el-icon>
              </a>
            </div>
          </template>
          <template #default="{ row: account }">
            <div v-if="account.addRow" class="collection-name">
              <el-select v-if="addingPlatform" :ref="element => { newPlatformSelect = element }" filterable automatic-dropdown
                aria-label="关联平台" placeholder="选择平台" :disabled="saving"
                no-data-text="没有可添加的平台"
                @change="addPlatform" @keydown.esc="cancelPlatform">
                <el-option v-for="platform in availablePlatforms" :key="platform.key"
                  :label="platform.label" :value="platform.key" />
              </el-select>
              <AddRowButton v-else label="添加平台" :disabled="unavailable" @click="showPlatformPicker" />
            </div>
            <div v-else class="collection-name">
              <OrderHandle v-if="orderedAccounts.length > 1" :label="`拖动排序账号 ${account.label}`"
                :data-order-key="account.id" @dragstart="accountOrder.start($event, account.id, 'row')"
                @dragend="accountOrder.end" @keydown="accountOrder.keyboard($event, account.id)" />
              <div class="collection-account">
                <span :title="account.alias">{{ account.label }}</span>
                <small>{{ platformLabel(account.platform) }}</small>
              </div>
              <button v-if="canManageSharedSettings" type="button" class="collection-icon collection-edit"
                :aria-label="`修改${platformLabel(account.platform)}合集选项`"
                title="修改平台共有的合集选项" :disabled="unavailable" @click="editPlatform(account.platform)">
                <el-icon><EditPen /></el-icon>
              </button>
              <button v-if="canManageSharedSettings" type="button"
                class="collection-icon collection-remove" :aria-label="`从内容合集移除${account.label}行`"
                title="从内容合集移除该平台行" :disabled="unavailable" @click="removePlatform(account.platform)">×</button>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-for="item in visibleCollections" :key="item.id"
          :class-name="`order-column-${item.id}`" :min-width="210">
          <template #header>
            <el-input v-if="nameDraft?.id === item.id"
              :ref="element => { nameInput = element }" v-model="nameDraft.name"
              aria-label="修改本地合集名称" maxlength="80" :disabled="saving"
              @keydown.enter="saveName(item, $event)" @keydown.esc="cancelNameEdit" />
            <div v-else class="collection-name">
              <OrderHandle v-if="visibleCollections.length > 1" :label="`拖动排序合集 ${item.name}`"
                :data-order-key="item.id" @dragstart="collectionOrder.start($event, item.id, 'column')"
                @dragend="collectionOrder.end" @keydown="collectionOrder.keyboard($event, item.id, true)" />
              <span>{{ item.name }}</span>
              <button v-if="canManageSharedSettings" type="button" class="collection-icon collection-edit" :aria-label="`修改合集名称 ${item.name}`"
                title="修改合集名称" :disabled="unavailable" @click="editName(item)">
                <el-icon><EditPen /></el-icon>
              </button>
              <button v-if="canManageSharedSettings" type="button" class="collection-icon collection-remove" :aria-label="`删除合集 ${item.name}`"
                title="删除合集" :disabled="unavailable" @click="remove(item)">×</button>
            </div>
          </template>
          <template #default="{ row: account }">
            <div v-if="!account.addRow" class="collection-name">
              <span :class="{ 'unlinked-collection': !item.mappings[account.platform] }">
                {{ item.mappings[account.platform] || '未关联' }}
              </span>
              <button v-if="canManageSharedSettings" type="button" class="collection-icon collection-edit"
                :aria-label="`修改${item.name}的${account.label}合集关联`"
                title="修改平台共有的合集关联" :disabled="unavailable" @click="editLink(item, account.platform)">
                <el-icon><EditPen /></el-icon>
              </button>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="canManageSharedSettings" key="new-collection" :width="addingRow ? 210 : 64">
          <template #header>
            <el-input v-if="addingRow" :ref="element => { newRowInput = element }" v-model="newRow.name" maxlength="80"
              aria-label="新本地合集名称" placeholder="输入合集名称" :disabled="saving"
              @keydown.enter="submitRow" @keydown.esc="cancelRow" />
            <AddRowButton v-else label="添加合集" :disabled="unavailable" @click="addRow" />
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="linkOpen" title="修改平台合集关联"
      width="min(480px, 92vw)" :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="saveLink">
        <el-form-item :label="`${linkDraft.rowName} · ${platformLabel(linkDraft.platform)}`">
          <small>同平台账号共用此关联。</small>
          <el-select v-model="linkDraft.name" automatic-dropdown filterable clearable
            aria-label="平台合集" placeholder="选择合集" no-data-text="请先在账号行录入平台合集选项">
            <el-option v-for="name in knownNames(linkDraft.platform)" :key="name" :label="name" :value="name" />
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
          <el-select automatic-dropdown v-model="platformDraft.platform" disabled>
            <el-option v-for="platform in eligiblePlatforms"
              :key="platform.key" :label="platform.label" :value="platform.key" />
          </el-select>
        </el-form-item>
        <el-form-item label="平台已有合集名称">
          <el-input v-model="platformDraft.names" type="textarea" :rows="4"
            placeholder="每行一个名称，可从平台创作后台复制粘贴" />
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
import { computed, nextTick, onMounted, ref } from 'vue'
import { EditPen, Link } from '@element-plus/icons-vue'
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
const props = defineProps({ kind: { type: String, default: '' } })
const embeddedKind = computed(() => !!props.kind)
const selectedKind = ref('video')
const kind = computed(() => props.kind || selectedKind.value)
const collections = ref([])
const platformOptions = ref([])
const catalog = ref([])
const accounts = ref([])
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
const newRow = ref(null)
const platformPicker = ref(null)
const newRowInput = ref(null)
const newPlatformSelect = ref(null)

const unavailable = computed(() => !canManageSharedSettings.value || loading.value || saving.value || !!loadError.value)
const collectionOrder = useListOrder(() => `collections:${kind.value}`,
  computed(() => collections.value.filter(row => row.kind === kind.value)), row => row.id)
const visibleCollections = collectionOrder.items
const addingRow = computed(() => newRow.value?.kind === kind.value)
const addingPlatform = computed(() => platformPicker.value?.kind === kind.value
  && platformPicker.value.groupId === selectedGroupId.value)
const visibleOptions = computed(() => platformOptions.value.filter(row => row.kind === kind.value))
const eligiblePlatforms = computed(() => catalog.value.filter(platform => platform.actions.some(action =>
  kind.value === 'video'
    ? action.key === 'upload-video' && action.fields.some(field => ['collection', 'playlist'].includes(field.key))
    : ['upload-note', 'upload-article'].includes(action.key),
)))
const configuredPlatforms = computed(() => [...new Set([
  ...visibleOptions.value.map(row => row.platform),
  ...visibleCollections.value.flatMap(row => Object.keys(row.mappings)),
])])
const accountRows = computed(() => configuredPlatforms.value.flatMap(platform => groupAccounts.value
  .filter(account => account.platform === platform)
  .map(account => ({
    ...account, id: JSON.stringify([platform, account.alias]), label: account.remark || account.alias,
  }))
))
const accountOrder = useListOrder(() => `collection-accounts:${kind.value}:${selectedGroupId.value}`, accountRows, account => account.id)
const orderedAccounts = accountOrder.items
const collectionLinks = computed(() => [...new Set(orderedAccounts.value.map(account => account.platform))].flatMap(platform => {
  const link = platformCollectionLink(platform, kind.value)
  return link ? [{ platform, ...link }] : []
}))
const availablePlatforms = computed(() => eligiblePlatforms.value.filter(platform =>
  groupAccounts.value.some(account => account.platform === platform.key)
  && !configuredPlatforms.value.includes(platform.key),
))
const accountTableRows = computed(() => canManageSharedSettings.value
  ? [...orderedAccounts.value, { id: 'add-row', addRow: true }]
  : orderedAccounts.value)

function platformLabel(key) {
  return catalog.value.find(platform => platform.key === key)?.label || key
}

function collectionLinkLabel(platform, menu) {
  return `打开${platformLabel(platform)}合集列表${menu ? `（${menu}）` : ''}，在新标签页打开`
}

function knownNames(platform) {
  return [...new Set([
    ...(visibleOptions.value.find(row => row.platform === platform)?.names || []),
    ...visibleCollections.value.map(row => row.mappings[platform]).filter(Boolean),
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

function editPlatform(platform) {
  platformDraft.value = {
    kind: kind.value, platform, names: knownNames(platform).join('\n'),
  }
  actionError.value = ''
  platformOpen.value = true
}

async function addRow() {
  newRow.value = { id: 'new', kind: kind.value, name: '', mappings: {} }
  await nextTick()
  newRowInput.value?.focus()
}

function cancelRow() {
  if (!saving.value) newRow.value = null
}

async function submitRow(event) {
  if (saving.value || event?.isComposing || event?.keyCode === 229) return
  const { kind, name, mappings } = newRow.value
  if (!name.trim()) {
    ElMessage.warning('请填写本地合集名称')
    newRowInput.value?.focus()
    return
  }
  saving.value = true
  try {
    await saveRow({ kind, name, mappings })
    newRow.value = null
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '保存合集失败')
  } finally {
    saving.value = false
    await nextTick()
    newRowInput.value?.focus()
  }
}

async function showPlatformPicker() {
  platformPicker.value = { kind: kind.value, groupId: selectedGroupId.value }
  await nextTick()
  newPlatformSelect.value?.focus()
}

function cancelPlatform() {
  if (!saving.value) platformPicker.value = null
}

async function addPlatform(platform) {
  if (saving.value || !platform) return
  saving.value = true
  try {
    await savePlatformOptions(platformPicker.value.kind, platform, [])
    platformPicker.value = null
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '关联平台失败')
  } finally {
    saving.value = false
  }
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
  const index = platformOptions.value.findIndex(row => row.kind === kind && row.platform === platform)
  if (index < 0) platformOptions.value.push(data)
  else platformOptions.value[index] = data
}

function editLink(row, platform) {
  linkDraft.value = { id: row.id, rowName: row.name, platform, name: row.mappings[platform] || '' }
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

async function removePlatform(platform) {
  const selectedKind = kind.value
  try {
    await ElMessageBox.confirm(`清除「${platformLabel(platform)}」在当前合集类型中的平台配置和关联？这会影响所有分组。`, '移除平台', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  saving.value = true
  try {
    await axios.delete(`${endpoint}/platform-options/${selectedKind}/${platform}`, config)
    platformOptions.value = platformOptions.value.filter(row => row.kind !== selectedKind || row.platform !== platform)
    for (const row of collections.value) {
      if (row.kind === selectedKind) delete row.mappings[platform]
    }
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '清除平台合集配置失败')
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  try {
    const [platforms, saved, options, maintenance] = await Promise.all([
      axios.get(api + '/catalog'), axios.get(endpoint), axios.get(endpoint + '/platform-options'),
      axios.get(api + '/account-maintenance'),
    ])
    accounts.value = maintenance.data.accounts
    groups.value = [
      ...(maintenance.data.allow_ungrouped === false ? [] : [{ id: 0, name: '未分组' }]),
      ...maintenance.data.groups,
    ]
    selectedGroupId.value = orderedGroups.value.find(group =>
      accounts.value.some(account => account.group_id === group.id),
    )?.id ?? orderedGroups.value[0]?.id
    catalog.value = platforms.data
    collections.value = saved.data
    platformOptions.value = options.data
  } catch (cause) {
    loadError.value = cause.response?.data?.error || '加载合集失败'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.collection-workspace { max-width: 1540px; margin: 0 auto; color: #182433; }
.collection-workspace.embedded { max-width: none; }
.collection-panel { padding: 16px; border: 1px solid #e0e7ed; border-radius: 12px; background: #fff; }
.collection-account { display: grid; line-height: 1.4; }
.collection-account small { color: var(--el-text-color-secondary); }
.collection-name { display: flex; align-items: center; gap: 4px; max-width: 100%; }
.collection-name span { overflow-wrap: anywhere; }
.collection-icon { display: inline-grid; flex: none; place-items: center; width: 30px; height: 30px; padding: 0; border: 1px solid transparent; border-radius: 6px; background: transparent; color: #337ecc; font: inherit; cursor: pointer; }
.collection-icon:focus-visible { outline: 2px solid currentColor; outline-offset: -2px; }
.collection-icon:disabled { cursor: not-allowed; opacity: .45; }
.collection-edit:hover:not(:disabled) { background: #d9ecff; }
.collection-remove { color: #b23b3b; font-size: 17px; }
.collection-remove:hover:not(:disabled) { background: #fef0f0; }
.collection-name .collection-icon { width: 26px; height: 26px; opacity: 0; pointer-events: none; }
.collection-name:hover .collection-icon, .collection-name:focus-within .collection-icon { opacity: 1; pointer-events: auto; }
@media (hover: none) { .collection-name .collection-icon { opacity: 1; pointer-events: auto; } }
.dialog-actions { display: flex; justify-content: flex-end; }
.platform-collection-links { display: flex; flex-wrap: wrap; gap: 2px 12px; margin-top: 4px; font-size: 12px; }
.platform-collection-link { display: inline-flex; align-items: center; gap: 4px; color: var(--el-color-primary-dark-2); }
.platform-collection-link:hover { text-decoration: underline; }
.unlinked-collection { color: #66758a; }
.dialog-actions { margin: 16px 0 0; }
</style>
