<template>
  <main class="groups-workspace">
    <section v-loading="loading" class="groups-panel" aria-label="账号分组">
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <el-table :data="tableGroups" row-key="id" empty-text="暂无分组">
        <el-table-column label="分组名称" min-width="160">
          <template #default="{ row }">
            <template v-if="row.addGroup">
              <el-input v-if="adding" :ref="element => { nameInput = element }" v-model="name"
                aria-label="分组名称" placeholder="输入分组名称" maxlength="60" :disabled="!!saving"
                @keydown.enter="confirmGroup($event)" @keydown.esc="cancelGroup" />
              <AddRowButton v-else label="新建分组" :disabled="loading || !!saving" @click="startGroup" />
            </template>
            <div v-else class="group-name">
              <OrderHandle v-if="row.id && orderedGroups.length > 1" :label="`拖动排序分组 ${row.name}`"
                :data-order-key="row.id" @dragstart="order.start($event, row.id, 'row')" @dragend="order.end"
                @keydown="order.keyboard($event, row.id)" />
              <span>{{ row.name }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="账号数" width="110">
          <template #default="{ row }">{{ row.addGroup ? '' : (counts.get(row.id) || 0) }}</template>
        </el-table-column>
        <el-table-column label="备注" min-width="180">
          <template #default="{ row }">
            <el-input v-if="row.addGroup && adding" v-model="remark" aria-label="分组备注" placeholder="备注（选填）"
              maxlength="120" :disabled="!!saving" @keydown.enter="confirmGroup($event)" @keydown.esc="cancelGroup" />
            <div v-else-if="canManageSharedSettings && row.id && !row.addGroup" class="group-remark">
              <template v-if="editingRemark === row.id">
                <el-input :ref="element => { remarkInput = element }" v-model="remarkDraft"
                  :aria-label="`分组备注 ${row.name}`" maxlength="120" :disabled="!!saving"
                  @keydown.enter="confirmRemark(row, $event)" @keydown.esc.stop="cancelRemark" />
                <el-button text size="small" :disabled="!!saving" @click="saveRemark(row)">保存</el-button>
                <el-button text size="small" :disabled="!!saving" @click="cancelRemark">取消</el-button>
              </template>
              <template v-else>
                <span>{{ row.remark || '—' }}</span>
                <button type="button" class="remark-edit" :aria-label="`修改分组备注 ${row.name}`" title="修改备注"
                  :disabled="!!saving" @click="startRemark(row)"><el-icon><EditPen /></el-icon></button>
              </template>
            </div>
            <span v-else>{{ row.remark }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="canManageSharedSettings" label="操作" min-width="150">
          <template #default="{ row }">
            <template v-if="row.addGroup && adding">
              <el-button type="primary" size="small" :loading="saving === 'add'" :disabled="!name.trim()" @click="addGroup">保存</el-button>
              <el-button text size="small" :disabled="!!saving" @click="cancelGroup">取消</el-button>
            </template>
            <el-button v-else-if="row.id && !row.addGroup" type="danger" text size="small" :loading="saving === row.id"
              :disabled="!!saving || !!counts.get(row.id)" :aria-label="`删除分组 ${row.name}`"
              :title="counts.get(row.id) ? '请先移出分组中的账号' : '删除分组'" @click="deleteGroup(row)">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </section>
  </main>
</template>

<script setup>
import { computed, nextTick, onActivated, ref } from 'vue'
import axios from 'axios'
import { EditPen } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import AddRowButton from '../components/AddRowButton.vue'
import OrderHandle from '../components/OrderHandle.vue'
import { canManageSharedSettings } from '../stores/workspaceAccess'
import { updateGlobalGroups } from '../stores/globalGroup'
import { useListOrder } from '../utils/listOrder'

const endpoint = (import.meta.env.VITE_API_BASE_URL || '') + '/web/account-maintenance'
const config = { headers: { 'X-SAU-Web': '1' } }
const groups = ref([])
const accounts = ref([])
const name = ref('')
const remark = ref('')
const editingRemark = ref(null)
const remarkDraft = ref('')
const remarkInput = ref(null)
const adding = ref(false)
const nameInput = ref(null)
const loading = ref(true)
const saving = ref(null)
const error = ref('')
const order = useListOrder('account-groups', groups, group => group.id)
const orderedGroups = order.items
const counts = computed(() => {
  const totals = new Map()
  for (const account of accounts.value) totals.set(account.group_id, (totals.get(account.group_id) || 0) + 1)
  return totals
})
const tableGroups = computed(() => [
  ...orderedGroups.value,
  ...(counts.value.has(0) ? [{ id: 0, name: '未分组' }] : []),
  ...(canManageSharedSettings.value ? [{ id: 'add-group', addGroup: true }] : []),
])

async function startGroup() {
  adding.value = true
  await nextTick()
  nameInput.value?.focus()
}

function cancelGroup() {
  if (saving.value) return
  adding.value = false
  name.value = ''
  remark.value = ''
  error.value = ''
}

function confirmGroup(event) {
  if (!event.isComposing && event.keyCode !== 229) addGroup()
}

async function startRemark(group) {
  editingRemark.value = group.id
  remarkDraft.value = group.remark || ''
  error.value = ''
  await nextTick()
  remarkInput.value?.focus()
}

function cancelRemark() {
  if (!saving.value) editingRemark.value = null
}

function confirmRemark(group, event) {
  if (!event.isComposing && event.keyCode !== 229) saveRemark(group)
}

async function saveRemark(group) {
  if (loading.value || saving.value || editingRemark.value !== group.id) return
  saving.value = 'remark'
  error.value = ''
  try {
    const { data } = await axios.put(`${endpoint}/groups/${group.id}/remark`, { remark: remarkDraft.value }, config)
    group.remark = data.remark
    editingRemark.value = null
  } catch (cause) {
    error.value = cause.response?.data?.error || '保存分组备注失败'
  } finally {
    saving.value = null
  }
}

async function refreshGroups() {
  if (saving.value) return
  loading.value = true
  error.value = ''
  try {
    const { data } = await axios.get(endpoint)
    groups.value = data.groups
    accounts.value = data.accounts
    updateGlobalGroups(groups.value, accounts.value, data.allow_ungrouped)
  } catch (cause) {
    error.value = cause.response?.data?.error || '加载账号分组失败'
  } finally {
    loading.value = false
  }
}

async function addGroup() {
  const label = name.value.trim()
  if (!label || loading.value || saving.value) return
  saving.value = 'add'
  error.value = ''
  try {
    const { data } = await axios.post(endpoint + '/groups', { name: label, remark: remark.value.trim() }, config)
    groups.value = [...groups.value, data]
    updateGlobalGroups(groups.value, accounts.value)
    name.value = ''
    remark.value = ''
    adding.value = false
  } catch (cause) {
    error.value = cause.response?.data?.error || '新建分组失败'
  } finally {
    saving.value = null
  }
}

async function deleteGroup(group) {
  if (loading.value || saving.value || counts.value.get(group.id)) return
  try {
    await ElMessageBox.confirm(`删除空分组「${group.name}」？`, '删除分组', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  saving.value = group.id
  error.value = ''
  try {
    await axios.delete(endpoint + '/groups/' + group.id, config)
    groups.value = groups.value.filter(item => item.id !== group.id)
    updateGlobalGroups(groups.value, accounts.value)
  } catch (cause) {
    error.value = cause.response?.data?.error || '删除分组失败'
  } finally {
    saving.value = null
  }
}

onActivated(refreshGroups)
</script>

<style scoped>
.groups-workspace { max-width: 980px; margin: 0 auto; }
.groups-panel { padding: clamp(12px, 2vw, 24px); border: 1px solid #e0e7ed; border-radius: 12px; background: #fff; }
.group-name { display: flex; align-items: center; gap: 8px; }
.groups-panel .el-alert { margin-bottom: 12px; }
.group-name span { overflow-wrap: anywhere; }
.group-remark { display: flex; align-items: center; gap: 6px; }
.group-remark span { overflow-wrap: anywhere; }
.group-remark .el-button { margin: 0; }
.remark-edit { display: grid; place-items: center; background: transparent; border: 0; color: #526174; cursor: pointer; opacity: 0; }
.group-remark:hover .remark-edit, .remark-edit:focus-visible { opacity: 1; }
@media (hover: none) { .remark-edit { opacity: 1; } }
</style>
