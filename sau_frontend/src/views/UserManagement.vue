<template>
  <main class="users-workspace">
    <el-alert v-if="workspaceRole === 'local'" title="请配置工作台管理员账号和密码，登录后即可管理用户。"
      type="info" :closable="false" show-icon />
    <section v-else v-loading="loading" class="users-panel" aria-label="工作台用户">
      <div class="users-heading">
        <h2>工作台用户</h2>
        <el-button type="primary" :icon="Plus" :disabled="loading" @click="editUser()">新建用户</el-button>
      </div>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <el-table :data="users" row-key="id" empty-text="暂无普通用户">
        <el-table-column label="用户名" prop="username" min-width="140" />
        <el-table-column label="菜单权限" min-width="190">
          <template #default="{ row }">{{ names(row.menus, menuNames) }}</template>
        </el-table-column>
        <el-table-column label="分组权限" min-width="150">
          <template #default="{ row }">{{ names(row.group_ids, groupNames) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150">
          <template #default="{ row }">
            <el-button text :disabled="saving" @click="editUser(row)">编辑</el-button>
            <el-button text type="danger" :disabled="saving" @click="removeUser(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="editing" :title="draft.id ? '编辑用户' : '新建用户'" width="min(560px, 94vw)"
      destroy-on-close :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
      <el-form label-position="top" @submit.prevent="saveUser">
        <el-form-item label="用户名">
          <el-input v-model.trim="draft.username" maxlength="64" autocomplete="username" aria-label="用户名" :disabled="saving" />
        </el-form-item>
        <el-form-item label="登录密码">
          <el-input v-model="draft.password" type="password" show-password maxlength="128" autocomplete="new-password"
            aria-label="登录密码" :placeholder="draft.id ? '留空保留原密码' : '至少 8 个字符'" :disabled="saving" />
        </el-form-item>
        <el-form-item label="菜单权限">
          <el-tree v-loading="saving" class="permission-tree" :data="menuTree" node-key="key" show-checkbox
            default-expand-all :default-checked-keys="draft.menus" :expand-on-click-node="false"
            check-on-click-node aria-label="菜单权限" @check="updateMenuSelection" />
        </el-form-item>
        <el-form-item label="账号分组权限">
          <el-checkbox-group v-model="draft.group_ids" aria-label="账号分组权限" :disabled="saving"
            class="permission-options" @change="updateDefaultGroup">
            <el-checkbox v-for="group in groups" :key="group.id" :value="group.id">{{ group.name }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item v-if="draft.group_ids.length > 1" label="默认全局分组">
          <el-radio-group v-model="draft.default_group_id" aria-label="默认全局分组" :disabled="saving"
            class="permission-options">
            <el-radio v-for="group in groups.filter(group => draft.group_ids.includes(group.id))"
              :key="group.id" :value="group.id">{{ group.name }}</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-alert v-if="formError" :title="formError" type="error" :closable="false" show-icon />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="editing = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving"
            :disabled="!draft.username || (!draft.id && !draft.password)">保存</el-button>
        </div>
      </el-form>
    </el-dialog>
  </main>
</template>

<script setup>
import { computed, onActivated, ref } from 'vue'
import axios from 'axios'
import { Plus } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import { workspaceRole } from '../stores/workspaceAccess'

const endpoint = (import.meta.env.VITE_API_BASE_URL || '') + '/web/users'
const config = { headers: { 'X-SAU-Web': '1' } }
const users = ref([])
const menus = ref([])
const groups = ref([])
const loading = ref(true)
const saving = ref(false)
const error = ref('')
const formError = ref('')
const editing = ref(false)
const draft = ref({ username: '', password: '', menus: [], group_ids: [], default_group_id: null })
const menuNames = computed(() => new Map(menus.value.map(menu => [menu.key, menu.label])))
const menuTree = computed(() => {
  const available = new Map(menus.value.map(menu => [menu.key, menu]))
  function branch(key, label, paths) {
    return { key, label, children: paths.map(path => available.get(path)).filter(Boolean) }
  }
  const content = branch('content', '内容', ['/publish-video', '/publish-note', '/api-sync'])
  const accounts = branch('accounts', '平台', ['/accounts', '/collections', '/author-declarations', '/platform-settings', '/publish-rules'])
  const users = branch('users', '用户', ['/groups'])
  users.children.unshift({ key: '/users', label: '用户管理（仅管理员）', disabled: true })
  return [content, accounts, users]
})

function updateMenuSelection(_node, { checkedKeys }) {
  draft.value.menus = checkedKeys.filter(key => menuNames.value.has(key))
}

const groupNames = computed(() => new Map(groups.value.map(group => [group.id, group.name])))

function updateDefaultGroup() {
  const { group_ids, default_group_id } = draft.value
  if (!group_ids.includes(default_group_id)) draft.value.default_group_id = group_ids[0] ?? null
}

function names(keys, labels) {
  return keys.map(key => labels.get(key)).filter(Boolean).join('、') || '未分配'
}

async function loadUsers() {
  if (workspaceRole.value !== 'admin') return
  loading.value = true
  error.value = ''
  try {
    const { data } = await axios.get(endpoint)
    users.value = data.users
    menus.value = data.menus
    groups.value = data.groups
  } catch (cause) {
    error.value = cause.response?.data?.error || '无法加载用户和权限选项'
  } finally {
    loading.value = false
  }
}

function editUser(user) {
  draft.value = {
    id: user?.id, username: user?.username || '', password: '',
    menus: [...(user?.menus || [])], group_ids: [...(user?.group_ids || [])],
    default_group_id: user?.default_group_id ?? null,
  }
  updateDefaultGroup()
  formError.value = ''
  editing.value = true
}

async function saveUser() {
  if (saving.value) return
  saving.value = true
  formError.value = ''
  const { id, ...body } = draft.value
  try {
    const { data } = id ? await axios.put(endpoint + '/' + id, body, config)
      : await axios.post(endpoint, body, config)
    users.value = id ? users.value.map(user => user.id === id ? data : user) : [...users.value, data]
    editing.value = false
    draft.value.password = ''
  } catch (cause) {
    formError.value = cause.response?.data?.error || '保存用户失败'
  } finally {
    saving.value = false
  }
}

async function removeUser(user) {
  try {
    await ElMessageBox.confirm(`删除用户「${user.username}」并撤销登录？`, '删除用户', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  saving.value = true
  error.value = ''
  try {
    await axios.delete(endpoint + '/' + user.id, config)
    users.value = users.value.filter(item => item.id !== user.id)
  } catch (cause) {
    error.value = cause.response?.data?.error || '删除用户失败'
  } finally {
    saving.value = false
  }
}

onActivated(loadUsers)
</script>

<style scoped>
.users-workspace { max-width: 1080px; margin: 0 auto; }
.users-panel { padding: clamp(12px, 2vw, 24px); border: 1px solid #e0e7ed; border-radius: 12px; background: #fff; }
.users-heading, .dialog-actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.users-heading { margin-bottom: 14px; }
.users-heading h2 { margin: 0; font-size: 18px; }
.users-panel .el-alert { margin-bottom: 12px; }
.dialog-actions { justify-content: flex-end; margin-top: 16px; }
.permission-tree { width: 100%; padding: 4px 8px; border: 1px solid #e0e7ed; border-radius: 8px; }
.permission-options { display: flex; flex-wrap: wrap; gap: 6px 16px; }
.permission-options :deep(.el-checkbox), .permission-options :deep(.el-radio) { margin: 0; }
</style>
