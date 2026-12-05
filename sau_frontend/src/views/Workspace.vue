<template>
  <div class="workspace">
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <section v-if="mode === 'accounts'" class="panel groups-panel">
      <div class="section-heading group-heading">
        <h2>账号与分组</h2>
        <div class="group-actions">
          <el-button v-show="false" :disabled="loading || running || maintenance.checking" @click="openSessionUpload()">上传会话</el-button>
        </div>
      </div>
      <el-alert v-if="maintenanceError" :title="maintenanceError" type="error" :closable="false" show-icon />
      <details class="terminal-login">
        <summary>视频号终端登录</summary>
        <p>在有桌面的电脑上运行以下命令，用微信扫描 Chrome 窗口里的二维码。未分组账号登录后会归入同名分组。</p>
        <pre><code>uv run sau tencent login --account '视频号长夜' --headed</code></pre>
      </details>
      <div class="group-strip" role="group" aria-label="账号分组">
        <div class="group-list">
          <div v-for="group in orderedGroups" :key="group.id" class="group-item">
            <OrderHandle v-if="orderedGroups.length > 1" :label="`拖动排序分组 ${group.name}`"
              :data-order-key="group.id"
              @dragstart="groupOrder.start($event, group.id, 'group')" @dragend="groupOrder.end"
              @keydown="groupOrder.keyboard($event, group.id, true)" />
            <button type="button" class="group-choice" :aria-pressed="accountPageGroupIds.includes(group.id)"
              @click="tableGroup = group.id">{{ group.name }}</button>
            <button v-if="canManageSharedSettings && !occupiedGroups.has(group.id)" type="button" class="group-delete"
              :aria-label="`删除分组 ${group.name}`" :title="`删除分组 ${group.name}`"
              :disabled="savingGroup" @click="deleteGroup(group)">×</button>
          </div>
        </div>
        <div class="group-list group-filters">
          <button v-if="occupiedGroups.has(0)" type="button" class="group-choice" :aria-pressed="accountPageGroupIds.includes(0)"
            @click="tableGroup = 0">未分组</button>
          <button type="button" class="group-choice" :aria-pressed="tableGroup === 'all'"
            @click="tableGroup = 'all'">所有分组</button>
        </div>
      </div>
      <el-table class="group-accounts-table" :data="accountTableRows" :row-key="accountRowKey"
        :span-method="accountCellSpan" empty-text="当前分组还没有账号">
        <el-table-column label="平台" min-width="120">
          <template #default="{ row }">
            <div v-if="row.addAccount" class="add-account-row">
              <el-select automatic-dropdown v-if="addingAccount" ref="addAccountSelect" :model-value="inlineLoginPlatform"
                class="add-account-platform" aria-label="新账号平台" placeholder="选择平台" filterable
                :disabled="submitting || running || maintenance.checking" @change="loginNewAccount"
                @keydown.esc="cancelAddAccount">
                <el-option v-for="item in loginPlatforms" :key="item.key" :label="item.label" :value="item.key" />
              </el-select>
              <AddRowButton v-else label="添加账号" :disabled="loading || running || submitting || maintenance.checking || !loginPlatforms.length"
                @click="addAccount" />
              <small v-if="inlineLoginStatus" class="hint" role="status">{{ inlineLoginStatus }}</small>
            </div>
            <div v-else class="account-order-cell">
              <OrderHandle v-if="!row.loginState && sortableAccounts.length > 1" :label="`拖动排序账号 ${accountRemark(row)}`"
                :data-order-key="accountRowKey(row)"
              @dragstart="accountOrder.start($event, accountRowKey(row), 'row')" @dragend="accountOrder.end"
                @keydown="accountOrder.keyboard($event, accountRowKey(row), false, sortableAccounts)" />
              <span>{{ platformLabel(row.platform) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="备注" min-width="170">
          <template #default="{ row }">
            <span v-if="row.loginState">{{ accountRemark(row) }}</span>
            <div v-else class="account-edit-cell">
              <input v-if="editingRemark === accountRowKey(row)" :ref="input => { remarkInput = input }"
                class="account-remark" :value="accountRemark(row)" :aria-label="`账号备注 ${row.alias}`"
                :title="row.alias" maxlength="120" @blur="finishRemarkEdit(row, $event)"
                @keydown.enter="blurRemarkInput" @keydown.esc.stop="editingRemark = null" />
              <span v-else class="account-field-value" :title="row.alias">{{ accountRemark(row) }}</span>
              <button v-if="editingRemark !== accountRowKey(row)" type="button" class="account-field-edit"
                :aria-label="`修改账号备注 ${row.alias}`" title="修改备注"
                :disabled="savingRemarks.has(accountRowKey(row))" @click="startRemarkEdit(row)">
                <el-icon><EditPen /></el-icon>
              </button>
              <a v-if="platformWorks(row.platform)" class="account-works-link" :href="platformWorks(row.platform)"
                target="_blank" rel="noopener noreferrer" :title="accountWorksLabel(row)"
                :aria-label="accountWorksLabel(row)">
                <el-icon><Link /></el-icon>
              </a>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="分组" min-width="140">
          <template #default="{ row }">
            <span v-if="row.loginState">{{ accountGroupName(row.group_id) }}</span>
            <div v-else class="account-edit-cell">
              <el-select v-if="editingMembership === accountRowKey(row)" :ref="select => { membershipSelect = select }"
                automatic-dropdown :model-value="row.group_id" aria-label="调整账号分组"
                @change="moveAccount(row, $event)" @visible-change="visible => { if (!visible) closeMembershipEdit(row) }"
                @keydown.esc="closeMembershipEdit(row)">
                <el-option v-for="group in groups" :key="group.id" :value="group.id" :label="group.name" />
              </el-select>
              <template v-else>
                <span class="account-field-value">{{ accountGroupName(row.group_id) }}</span>
                <button type="button" class="account-field-edit" :aria-label="`修改账号分组 ${row.alias}`"
                  title="修改分组" @click="startMembershipEdit(row)">
                  <el-icon><EditPen /></el-icon>
                </button>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="登录状态" min-width="110">
          <template #default="{ row }">{{ accountStatus(row) }}</template>
        </el-table-column>
        <el-table-column label="最近检测" min-width="155">
          <template #default="{ row }">
            <span class="account-check-time" :class="{ 'is-fresh': hasFreshCheck(row) }">
              {{ row.checked_at ? new Date(row.checked_at * 1000).toLocaleString() : '未检测' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="操作" min-width="215">
          <template #default="{ row }">
            <el-button text size="small" :disabled="running || submitting" @click="updateSession(row)">{{ row.loginState ? '重新登录' : '更新会话' }}</el-button>
            <el-button v-if="row.platform !== 'bilibili'" v-show="false" text size="small"
              :disabled="running || maintenance.checking" @click="openSessionUpload(row)">上传会话</el-button>
            <el-button v-if="!row.loginState" text size="small" :disabled="running || submitting || maintenance.checking" @click="checkAccount(row)">检查</el-button>
            <el-button v-if="canManageSharedSettings && !row.loginState" text type="danger" size="small"
              :disabled="running || submitting || maintenance.checking || removingAccount" @click="removeAccount(row)">移除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <p class="hint account-check-note">{{ maintenance.checking ? '正在自动检查账号' : '每 1 小时自动检查登录状态' }}</p>
      <el-dialog v-model="sessionUploadOpen" :title="sessionUpload.replace ? '替换账号会话' : '上传本地会话'"
        width="min(510px, 94vw)" :close-on-click-modal="!uploadingSession" append-to-body>
        <el-form label-position="top" @submit.prevent="uploadSession">
          <el-form-item label="平台">
            <el-select automatic-dropdown v-model="sessionUpload.platform" :disabled="sessionUpload.replace" aria-label="会话平台">
              <el-option v-for="item in sessionPlatforms" :key="item.key" :label="item.label" :value="item.key" />
            </el-select>
          </el-form-item>
          <el-form-item label="分组">
            <el-select automatic-dropdown v-model="sessionUpload.group_id" :disabled="sessionUpload.replace" aria-label="会话分组">
              <el-option v-for="group in groups" :key="group.id" :label="group.name" :value="group.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="账号别名">
            <el-input v-model.trim="sessionUpload.alias" :disabled="sessionUpload.replace" aria-label="会话账号别名" />
          </el-form-item>
          <el-form-item label="Cookie 会话文件" for="local-cookie">
            <input :key="sessionUploadKey" id="local-cookie" type="file" accept=".json,application/json"
              @change="sessionUpload.cookie = $event.target.files[0]">
          </el-form-item>
          <el-form-item v-if="requiresIdentity" label="账号绑定文件（.identity.json）" for="local-identity">
            <input :key="sessionUploadKey" id="local-identity" type="file" accept=".json,application/json"
              @change="sessionUpload.identity = $event.target.files[0]">
          </el-form-item>
          <el-alert v-if="sessionUploadError" :title="sessionUploadError" type="error" show-icon :closable="false" />
          <el-button type="primary" native-type="submit" :loading="uploadingSession"
            :disabled="!sessionUpload.platform || !sessionUpload.alias || !sessionUpload.cookie || (requiresIdentity && !sessionUpload.identity)">
            {{ sessionUpload.replace ? '替换并检查' : '上传并检查' }}
          </el-button>
        </el-form>
      </el-dialog>
    </section>
    <div v-loading="loading" class="workspace-grid" :class="{ 'account-history': mode === 'accounts' }">
      <component :is="mode === 'accounts' ? ElDialog : 'section'" v-bind="formContainer">
        <h2 v-if="mode !== 'accounts'" id="command-heading">新任务</h2>
        <el-alert v-if="mode === 'note' && maintenanceError" :title="maintenanceError" type="error" :closable="false" show-icon />
        <p v-if="mode === 'note' && !loading && !loadError && !maintenanceError && !eligiblePlatforms.length" class="hint">
          暂无可发布图文的账号，请先在<router-link to="/accounts">账号维护</router-link>中添加。
        </p>
        <el-form v-if="operations.length" label-position="top" @submit.prevent="submit">
          <div class="selectors">
            <el-form-item label="平台">
              <el-select automatic-dropdown v-model="platform" filterable aria-label="平台" :disabled="!!editingAccount || submitting">
                <el-option v-for="item in eligiblePlatforms" :key="item.key" :value="item.key" :label="item.label" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="mode === 'accounts'" label="分组">
              <el-select automatic-dropdown v-model="accountGroup" filterable :allow-create="canManageSharedSettings" default-first-option
                aria-label="账号分组" placeholder="选择分组或输入新分组名" :disabled="!!editingAccount || submitting">
                <el-option v-for="group in groups" :key="group.id" :value="group.id" :label="group.name" />
              </el-select>
              <small v-if="!editingAccount" class="hint">输入新分组名后按回车。</small>
            </el-form-item>
          </div>

          <p v-if="command?.help && operation !== 'login'" class="hint">{{ command.help }}</p>
          <el-alert v-if="publishAction && ['douyin', 'kuaishou'].includes(platform)"
            type="warning" :closable="false" show-icon title="此操作会提交发布。填写定时时间时会提交定时发布。" />

          <p v-for="group in command?.groups" :key="group.join()" class="hint">
            以下参数任选一项填写：{{ group.map(key => labels[key] || key).join(' / ') }}
          </p>
          <div :key="platform + operation" class="fields">
            <template v-for="field in visibleFields" :key="field.key">
              <el-form-item :label="fieldLabel(field)" :required="field.required && (field.key !== 'account' || mode !== 'accounts')" :for="'field-' + field.key">
                <template v-if="field.key === 'account'">
                  <el-select automatic-dropdown v-if="mode === 'note'" v-model="accountGroup" id="field-account" aria-label="账号分组">
                    <el-option v-for="group in formGroups" :key="group.id" :value="group.id" :label="group.name" />
                  </el-select>
                  <output v-else id="field-account">{{ accountAlias }}</output>
                  <p v-if="mode === 'note' && accounts.length" class="hint">发布至 {{ accounts.length }} 个账号</p>
                  <div v-if="oldAccounts.length && !editingAccount" class="legacy-controls">
                    <el-select automatic-dropdown v-model="legacyAccount" placeholder="选择旧版账号" aria-label="旧版账号" clearable>
                      <el-option v-for="item in oldAccounts" :key="item.id" :label="item.name" :value="item.id" />
                    </el-select>
                    <el-button native-type="button" :disabled="!legacyAccount || !accountAlias || running" :loading="importing"
                      @click="importAccount">迁移会话</el-button>
                  </div>
                </template>
                <el-checkbox v-else-if="field.kind === 'checkbox'" v-model="values[field.key]"
                  :id="'field-' + field.key">{{ fieldLabel(field) }}</el-checkbox>
                <el-select automatic-dropdown v-else-if="field.kind === 'select' || field.kind === 'browser'"
                  v-model="values[field.key]" :id="'field-' + field.key" :clearable="!field.required">
                  <template v-if="field.kind === 'browser'">
                    <el-option label="显示浏览器窗口" value="headed" />
                    <el-option label="后台运行" value="headless" />
                  </template>
                  <el-option v-for="choice in field.choices" :key="choice" :label="String(choice)" :value="choice" />
                </el-select>
                <template v-else-if="field.key === 'file' && oldMaterials.length">
                  <el-select automatic-dropdown v-model="legacyMaterial" placeholder="选择旧版素材，或在下方上传" filterable clearable>
                    <el-option v-for="item in oldMaterials" :key="item.id" :label="item.name" :value="item.id" />
                  </el-select>
                  <input v-if="!legacyMaterial" type="file" id="field-file" :accept="fileAccept('file')" required
                    @change="files.file = Array.from($event.target.files)" />
                </template>
                <input v-else-if="field.kind === 'file'" type="file" :id="'field-' + field.key"
                  :accept="fileAccept(field.key)" :required="field.required" :multiple="field.multiple"
                  @change="files[field.key] = Array.from($event.target.files)" />
                <input v-else-if="field.kind === 'schedule'" type="datetime-local" :id="'field-' + field.key"
                  v-model="values[field.key]" />
                <el-input v-else v-model="values[field.key]" :id="'field-' + field.key"
                  :type="field.kind === 'number' && !field.multiple ? 'number' : ['note', 'desc', 'expected_text'].includes(field.key) ? 'textarea' : 'text'"
                  :placeholder="field.multiple ? '用空格或逗号分隔' : undefined"
                  :show-password="field.key === 'proxy'" :disabled="field.key === 'proxy' && directConnection" />
                <el-checkbox v-if="field.key === 'proxy'" v-model="directConnection">忽略环境代理，直接连接</el-checkbox>
                <small v-if="field.help && !(mode === 'accounts' && ['account', 'debug'].includes(field.key))"
                  class="hint">{{ field.help }}</small>
              </el-form-item>
            </template>

            <el-form-item v-if="visibleFields.some(field => field.key === 'content_file')"
              label="正文配图目录" for="article-attachments">
              <input id="article-attachments" type="file" webkitdirectory multiple
                @change="attachments = Array.from($event.target.files)" />
              <small class="hint">选择配图目录，目录名和子目录结构需与原稿中的相对路径一致。</small>
            </el-form-item>
          </div>
          <el-alert v-if="submitError" :title="submitError" type="error" show-icon :closable="false" />
          <el-button type="primary" native-type="submit" :loading="submitting"
            :disabled="running || !command || (mode === 'note' && !accounts.length)">{{ submitLabel }}</el-button>
          <small v-if="submissionStatus" class="hint busy" role="status">{{ submissionStatus }}</small>
          <small v-else-if="running" class="hint busy">已有任务正在运行</small>
        </el-form>
      </component>

      <section class="panel history" aria-labelledby="history-heading">
        <div class="section-heading">
          <h2 id="history-heading">任务记录</h2>
          <div class="history-actions">
            <CopyLogButton v-if="mode === 'accounts'" :text="selected ? cleanLog(currentLog) : ''" />
            <el-button v-if="mode === 'accounts'" text type="danger" :loading="clearingHistory"
              :disabled="!visibleJobs.some(job => !['running', 'queued'].includes(job.state))" @click="clearHistory">清空记录</el-button>
            <el-button text @click="refresh">刷新</el-button>
          </div>
        </div>
        <p v-if="mode === 'accounts'" class="hint">遇到安全验证时，请选择密码登录，避免使用短信验证或人脸识别。</p>
        <p v-if="historyError" class="hint">{{ historyError }}</p>
        <p v-if="!visibleJobs.length" class="hint">执行任务后，结果会显示在这里。</p>
        <div v-for="job in visibleJobs" :key="job.id" class="job-row" :class="{ 'selected-job': selected?.id === job.id }">
          <button type="button" class="job" :aria-pressed="selected?.id === job.id" @click="selectedId = job.id">
            <span>{{ jobLabel(job) }}</span>
            <el-tag :type="job.state === 'failed' ? 'danger' : job.state === 'running' ? 'warning' : 'success'" size="small">
              {{ job.state === 'finished' && job.action === 'login'
                ? '登录成功'
                : { running: '运行中', finished: '命令完成', failed: '失败', cancelled: '已结束认证' }[job.state] }}
            </el-tag>
          </button>
          <div v-if="selected?.id === job.id && showLoginBrowser" :id="`login-actions-${job.id}`" class="job-actions" />
        </div>
        <template v-if="selected">
          <LoginBrowser v-if="showLoginBrowser" :actions-target="`#login-actions-${selected.id}`"
            :large-preview="selected.platform === 'douyin'"
            :key="selected.id" :keyboard="selected.platform !== 'tencent'" :endpoint="`${api}/jobs/${selected.id}/login-browser`"
            :cancel-endpoint="`${api}/jobs/${selected.id}/cancel-login`" />
          <div v-if="selected.state === 'running' && qrVersion" class="login-qr">
            <img :src="`${api}/jobs/${selected.id}/login-qrcode?v=${qrVersion}`" :alt="`${platformLabel(selected.platform)}登录二维码`" />
            <p>请使用{{ qrScanner(selected.platform) }}扫码。部分平台会自动刷新二维码；若二维码过期后没有更新，请重新发起登录。</p>
          </div>
          <TaskLog :text="cleanLog(currentLog)" :hide-copy="mode === 'accounts'"
            :endpoint="selected.state === 'running' && selected.action.startsWith('upload-') ? `${api}/jobs/${selected.id}/task-browser` : undefined">
            <pre class="log" aria-label="任务日志">{{ cleanLog(currentLog) || '正在读取任务日志…' }}</pre>
          </TaskLog>
          <a v-for="name in selected.artifacts" :key="name" class="artifact"
            :href="api + '/jobs/' + selected.id + '/files/' + name" download>
            {{ name === 'sau-rendered.html' ? '下载渲染后的 HTML' : name === 'article.zip' ? '下载 HTML 和配图' : '下载结果 JSON' }}
          </a>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup>
import TaskLog from '../components/TaskLog.vue'
import CopyLogButton from '../components/CopyLogButton.vue'
import { computed, nextTick, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElDialog, ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import LoginBrowser from '../components/LoginBrowser.vue'
import AddRowButton from '../components/AddRowButton.vue'
import OrderHandle from '../components/OrderHandle.vue'
import { canManageSharedSettings } from '../stores/workspaceAccess'
import { updateGlobalGroups, usePageGroupIds } from '../stores/globalGroup'
import { EditPen, Link } from '@element-plus/icons-vue'
import { useListOrder } from '../utils/listOrder'
import { platformWorks, platformWorksMenu } from '../utils/platformLinks'

const { mode } = defineProps({ mode: { type: String, required: true } })
const actionsByMode = { accounts: ['login', 'check'], note: ['upload-note', 'upload-article'] }
const actionKeys = actionsByMode[mode]
const maintenance = ref({ groups: [], accounts: [], checking: false })
const groupOrder = useListOrder('account-groups', computed(() => maintenance.value.groups), group => group.id)
const orderedGroups = groupOrder.items
const groups = computed(() => [
  ...(maintenance.value.allow_ungrouped === false ? [] : [{ id: 0, name: '未分组' }]),
  ...orderedGroups.value,
])
const accountGroup = ref(0)
const occupiedGroups = computed(() => new Set(maintenance.value.accounts.map(row => row.group_id)))
const accountFilters = computed(() => groups.value.filter(group => group.id !== 0 || occupiedGroups.value.has(0)))
const accountPageGroupIds = usePageGroupIds(accountFilters)
const tableGroup = computed({
  get: () => accountPageGroupIds.value[0] ?? 'all',
  set: groupId => { accountPageGroupIds.value = groupId === 'all' ? [] : [groupId] },
})
const accountDialog = ref(false)
const editingAccount = ref(null)
const formContainer = computed(() => mode === 'accounts' ? {
  modelValue: accountDialog.value,
  'onUpdate:modelValue': value => { accountDialog.value = value },
  title: editingAccount.value ? `更新会话 · ${editingAccount.value.alias}` : '添加账号',
  width: 'min(560px, 94vw)',
  appendToBody: true,
} : { class: 'panel', 'aria-labelledby': 'command-heading' })
const savingGroup = ref(false)
const maintenanceError = ref('')
const removingAccount = ref(false)
const clearingHistory = ref(false)
const statusLabels = { unchecked: '待检查', pending: '登录后待复查', valid: '有效', invalid: '已失效', error: '检查失败' }
const checkClock = ref(Date.now())
const checkFreshness = 60 * 60 * 1000
const accountOrder = useListOrder('accounts', computed(() => maintenance.value.accounts), accountRowKey)
const tableAccounts = computed(() => {
  const rows = [...accountOrder.items.value]
  const saved = new Set(rows.map(accountRowKey))
  for (const job of jobs.value) {
    if (job.action !== 'login' || !job.account || job.group_id == null) continue
    if (!groups.value.some(group => group.id === job.group_id)) continue
    const row = { platform: job.platform, alias: job.account, group_id: job.group_id, loginState: job.state }
    const key = accountRowKey(row)
    if (saved.has(key)) continue
    saved.add(key)
    if (!['cancelled', 'finished'].includes(job.state)) rows.push(row)
  }
  return rows.filter(row => !accountPageGroupIds.value.length || accountPageGroupIds.value.includes(row.group_id))
})
const sortableAccounts = computed(() => tableAccounts.value.filter(row => !row.loginState))
const canAddAccount = computed(() => maintenance.value.groups.some(group => group.id === tableGroup.value))
const accountTableRows = computed(() => canAddAccount.value
  ? [...tableAccounts.value, { addAccount: true }] : tableAccounts.value)
const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const savingRemarks = ref(new Set())
const editingRemark = ref(null)
const remarkInput = ref(null)
const editingMembership = ref(null)
const membershipSelect = ref(null)
const catalog = ref([])
const addingAccount = ref(false)
const addAccountSelect = ref(null)
const inlineLoginPlatform = ref('')
const inlineLoginStatus = ref('')
const loginPlatforms = computed(() => catalog.value.filter(item => item.enabled !== false
  && item.actions.some(action => action.key === 'login')))
const sessionUploadOpen = ref(false)
const sessionUpload = ref({})
const sessionUploadKey = ref(0)
const sessionUploadError = ref('')
const uploadingSession = ref(false)
const sessionPlatforms = computed(() => catalog.value.filter(item =>
  item.key !== 'bilibili' && item.actions.some(action => action.key === 'login')))
const requiresIdentity = computed(() => ['dayu', 'wechat', 'xueqiu', 'zhihu'].includes(sessionUpload.value.platform))
const accounts = computed(() => maintenance.value.accounts
  .filter(row => row.platform === platform.value && row.group_id === selectedGroupId.value)
  .map(row => row.alias))
const oldAccounts = ref([])
const oldMaterials = ref([])
const legacyAccount = ref()
const legacyMaterial = ref()
const importing = ref(false)
const directConnection = ref(false)
const legacyPlatforms = ['xiaohongshu', 'tencent', 'douyin', 'kuaishou']
const jobs = ref([])
const platform = ref('')
const selectedId = ref('')
const currentLog = ref('')
const qrVersion = ref('')
const values = ref({})
const files = ref({})
const attachments = ref([])
const loading = ref(true)
const submitting = ref(false)
const submissionStatus = ref('')
const loadError = ref('')
const submitError = ref('')
const historyError = ref('')
let timer
let polling = false
let jobsRevision = 0
let maintenanceRevision = 0

const labels = {
  account: '账号别名', file: '视频', title: '标题', desc: '简介', note: '正文',
  tags: '标签（逗号分隔）', schedule: '定时发布', thumbnail: '封面',
  thumbnail_landscape: '横版封面', thumbnail_portrait: '竖版封面', cover: '封面',
  product_link: '商品链接', product_title: '商品标题', declaration: '创作声明',
  collection: '合集', images: '图片素材', notef: '正文文件', bgm: '背景音乐',
  content_file: '文章原稿', tid: '分区 ID', category: '分类 / 领域', headless: '浏览器模式',
  debug: '调试模式', draft: '保存草稿', prepare_only: '仅准备', show_options: '查看选项',
  result: '结果 JSON', timeout: '等待时间（秒）', theme: '文章主题', source: '来源',
  source_url: '原文链接', originality: '原创声明', visibility: '可见范围', page: '公共主页',
  author: '作者', digest: '摘要', no_broadcast: '发表时关闭群发通知', proxy: '代理地址',
  playlist: '播放列表', short_title: '短标题', video_mark: '视频标记',
  cover_indices: '正文封面序号', upload_timeout: '上传等待时间（秒）',
  qr_timeout: '扫码等待时间（秒）', expected_name: '预期账号昵称', expected_text: '原作品正文',
  post_url: '作品链接', owner_id: '作者 ID', page_id: '公共主页 ID', public: '公开核验',
  type: '作品类型', content_id: '作品 ID', origin_id: '原始 ID',
  from_trash: '从垃圾箱核验', permanent: '永久删除', deleted: '查询删除状态', scheduled: '定时作品',
}

const eligiblePlatforms = computed(() => catalog.value
  .filter(item => item.actions.some(action => actionKeys.includes(action.key)))
  .filter(item => mode === 'accounts' || maintenance.value.accounts.some(row => row.platform === item.key)))
const operations = computed(() => (eligiblePlatforms.value.find(item => item.key === platform.value)?.actions || [])
  .filter(action => actionKeys.includes(action.key)))
const formGroups = computed(() => mode === 'accounts' ? groups.value : groups.value.filter(group =>
  maintenance.value.accounts.some(row => row.platform === platform.value && row.group_id === group.id)))
const selectedGroupId = computed(() => typeof accountGroup.value === 'string'
  ? groups.value.find(group => group.name === accountGroup.value.trim())?.id
  : accountGroup.value)
const accountAlias = computed(() => {
  if (editingAccount.value) return editingAccount.value.alias
  const groupName = typeof accountGroup.value === 'string' ? accountGroup.value.trim()
    : groups.value.find(group => group.id === accountGroup.value)?.name
  if (!groupName || !platform.value) return ''
  return (platformLabel(platform.value) + groupName).replace(/[\\\/<>:"|?*\x00-\x1f]|\.+$/g, '_')
})
const operation = computed(() => operations.value[0]?.key || '')
const visibleJobs = computed(() => {
  const visible = jobs.value.filter(job => actionKeys.includes(job.action))
  return mode === 'accounts' ? visible.sort((left, right) => (right.created_at || 0) - (left.created_at || 0)) : visible
})
const command = computed(() => operations.value.find(item => item.key === operation.value))
const visibleFields = computed(() => command.value?.fields.filter(field => field.kind !== 'output') || [])
const running = computed(() => jobs.value.some(job => job.state === 'running'))
const selected = computed(() => visibleJobs.value.find(job => job.id === selectedId.value) || visibleJobs.value[0])
const showLoginBrowser = computed(() => selected.value?.state === 'running' && selected.value.action === 'login'
  && catalog.value.find(item => item.key === selected.value.platform)?.actions.some(action => action.webBrowserLogin))
const publishAction = computed(() => operation.value.startsWith('upload-'))
const submitLabel = computed(() => {
  if (values.value.prepare_only) return '仅准备内容'
  if (values.value.show_options) return '查看平台选项'
  if (values.value.draft) return '保存草稿'
  if (publishAction.value && values.value.schedule) return '提交定时发布'
  return command.value?.label || '执行'
})

function fieldLabel(field) {
  if (mode === 'note' && field.key === 'account') return '账号分组'
  return labels[field.key] || field.flag
}

function fileAccept(key) {
  if (key === 'file') return 'video/*,.mkv'
  if (key === 'result') return '.json'
  if (key === 'notef') return '.txt,.md'
  if (key === 'content_file') return '.md,.markdown,.html,.htm,.txt'
  return 'image/*'
}

function platformLabel(key) {
  return catalog.value.find(platform => platform.key === key)?.label || key
}

function qrScanner(platform) {
  const apps = { tencent: '微信', alipay: '支付宝', baijiahao: '百度 App', hupu: 'QQ 手机版' }
  return apps[platform] || `${platformLabel(platform)} App`
}

function jobLabel(job) {
  const item = catalog.value.find(platform => platform.key === job.platform)
  const action = item?.actions.find(action => action.key === job.action)
  const operation = job.origin === 'automatic' ? '自动检测登录状态'
    : job.origin === 'import' ? '导入会话文件' : action?.label || job.action
  return [platformLabel(job.platform), operation].join(' · ')
}

function cleanLog(log) {
  return log.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '')
}

async function request(url, options) {
  const response = await fetch(api + url, options)
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(body.error || `请求失败（HTTP ${response.status}）`)
  }
  return response.json()
}

watch(eligiblePlatforms, available => {
  if (!available.some(item => item.key === platform.value)) platform.value = available[0]?.key || ''
})

watch(formGroups, available => {
  if (mode === 'note' && !available.some(group => group.id === accountGroup.value)) {
    accountGroup.value = available[0]?.id
  }
})

watch([platform, catalog], async ([key], _previous, onCleanup) => {
  oldAccounts.value = []
  legacyAccount.value = undefined
  if (mode !== 'accounts' || !catalog.value.length || !legacyPlatforms.includes(key)) return
  let current = true
  onCleanup(() => { current = false })
  const legacy = await request('/legacy/accounts/' + key).catch(() => [])
  if (current) oldAccounts.value = legacy
})

async function refreshMaintenance(reportError = false) {
  const revision = maintenanceRevision
  checkClock.value = Date.now()
  try {
    const updated = await request('/account-maintenance')
    if (revision !== maintenanceRevision) return
    maintenance.value = updated
    updateGlobalGroups(updated.groups, updated.accounts, updated.allow_ungrouped)
  } catch (error) {
    if (reportError) maintenanceError.value = error.message
  }
}

function jsonOptions(method, body) {
  return { method, headers: { 'Content-Type': 'application/json', 'X-SAU-Web': '1' }, body: JSON.stringify(body) }
}

async function deleteGroup(group) {
  if (savingGroup.value || occupiedGroups.value.has(group.id)) return
  maintenanceError.value = ''
  savingGroup.value = true
  try {
    await request(`/account-maintenance/groups/${group.id}`, {
      method: 'DELETE', headers: { 'X-SAU-Web': '1' },
    })
    maintenance.value.groups = maintenance.value.groups.filter(item => item.id !== group.id)
    updateGlobalGroups(maintenance.value.groups, maintenance.value.accounts)
    if (tableGroup.value === group.id) tableGroup.value = 'all'
    if (accountGroup.value === group.id) accountGroup.value = 0
  } catch (error) {
    maintenanceError.value = error.message
    await refreshMaintenance()
  } finally {
    savingGroup.value = false
  }
}

async function saveAccountGroup(name) {
  const { data: group } = await axios.post(api + '/account-maintenance/groups', { name }, {
    headers: { 'X-SAU-Web': '1' },
  })
  if (!maintenance.value.groups.some(item => item.id === group.id)) {
    maintenance.value.groups.push(group)
    updateGlobalGroups(maintenance.value.groups, maintenance.value.accounts)
  }
  return group
}

async function resolveSelectedGroup() {
  if (selectedGroupId.value != null) return selectedGroupId.value
  const name = typeof accountGroup.value === 'string' ? accountGroup.value.trim() : ''
  if (!name || name.length > 60) throw new Error('分组名称需为 1–60 个字符')
  try {
    const group = await saveAccountGroup(name)
    return group.id
  } catch (error) {
    if (error.response?.status !== 409) throw error
    await refreshMaintenance()
    const existing = groups.value.find(group => group.name === name)
    if (!existing) throw error
    return existing.id
  }
}

function accountGroupName(groupId) {
  return groups.value.find(group => group.id === groupId)?.name || '未分组'
}

async function startMembershipEdit(row) {
  editingMembership.value = accountRowKey(row)
  await nextTick()
  membershipSelect.value?.focus()
}

function closeMembershipEdit(row) {
  if (editingMembership.value === accountRowKey(row)) editingMembership.value = null
}

async function moveAccount(row, groupId) {
  closeMembershipEdit(row)
  if (groupId === row.group_id) return
  maintenanceError.value = ''
  try {
    await request('/account-maintenance/membership', jsonOptions('PUT', {
      platform: row.platform, alias: row.alias, group_id: groupId,
    }))
    await refreshMaintenance(true)
  } catch (error) {
    maintenanceError.value = error.message
  }
}

function accountStatus(row) {
  if (row.loginState) {
    return { running: '等待登录', queued: '等待登录', finished: '登录成功，正在同步', failed: '登录失败' }[row.loginState]
  }
  const active = jobs.value.find(job => job.state === 'running' && job.platform === row.platform && job.account === row.alias)
  if (active) return active.action === 'login' ? '正在更新会话' : '检查中'
  return statusLabels[row.state] || statusLabels.unchecked
}

function hasFreshCheck(row) {
  const age = checkClock.value - row.checked_at * 1000
  return row.state === 'valid' && !!row.checked_at && age >= 0 && age <= checkFreshness
}

function accountRowKey(row) {
  return row.addAccount ? 'add' : `${row.platform}/${row.alias}`
}

function defaultAccountRemark(platform, groupId) {
  return platformLabel(platform) + accountGroupName(groupId)
}

function accountWorksLabel(row) {
  const menu = platformWorksMenu(row.platform)
  return `查看${accountRemark(row)}的作品${menu ? `（${menu}）` : ''}，在新标签页打开`
}

function accountRemark(row) {
  return row.remark || defaultAccountRemark(row.platform, row.group_id)
}

async function startRemarkEdit(row) {
  editingRemark.value = accountRowKey(row)
  await nextTick()
  remarkInput.value?.focus()
  remarkInput.value?.select()
}

function blurRemarkInput(event) {
  if (!event.isComposing && event.keyCode !== 229) event.target.blur()
}

async function finishRemarkEdit(row, event) {
  const key = accountRowKey(row)
  if (editingRemark.value !== key) return
  editingRemark.value = null
  const remark = event.target.value.trim()
  if (savingRemarks.value.has(key) || remark === accountRemark(row)) return
  savingRemarks.value.add(key)
  maintenanceError.value = ''
  try {
    const saved = await request('/account-maintenance/remark', jsonOptions('PUT', {
      platform: row.platform, alias: row.alias, remark,
    }))
    maintenanceRevision++
    const account = maintenance.value.accounts.find(item => accountRowKey(item) === key)
    if (account) account.remark = saved.remark
  } catch (error) {
    maintenanceError.value = error.message
  } finally {
    savingRemarks.value.delete(key)
  }
}

function openSessionUpload(row) {
  sessionUpload.value = {
    platform: row?.platform || 'tencent', alias: row?.alias || '',
    group_id: row?.group_id ?? (canAddAccount.value ? tableGroup.value : 0), replace: !!row,
  }
  sessionUploadKey.value++
  sessionUploadError.value = ''
  sessionUploadOpen.value = true
}

async function uploadSession() {
  if (uploadingSession.value) return
  uploadingSession.value = true
  sessionUploadError.value = ''
  const { platform, alias, group_id, replace, cookie, identity } = sessionUpload.value
  const body = new FormData()
  body.append('platform', platform)
  body.append('alias', alias)
  body.append('group_id', group_id)
  body.append('replace', replace ? '1' : '0')
  body.append('cookie', cookie)
  if (requiresIdentity.value && identity) body.append('identity', identity)
  try {
    const result = await request('/account-maintenance/session', { method: 'POST', headers: { 'X-SAU-Web': '1' }, body })
    if (result.job) trackJob(result.job)
    sessionUploadOpen.value = false
    sessionUpload.value = {}
    ElMessage.success('会话已上传，等待自动检查')
    await refreshMaintenance(true)
  } catch (error) {
    sessionUploadError.value = error.message
  } finally {
    uploadingSession.value = false
  }
}

function accountCellSpan({ row, columnIndex }) {
  if (row.addAccount) return columnIndex === 0 ? [1, 6] : [0, 0]
}

async function addAccount() {
  addingAccount.value = true
  maintenanceError.value = ''
  await nextTick()
  addAccountSelect.value?.focus()
}

function cancelAddAccount() {
  addingAccount.value = false
  inlineLoginPlatform.value = ''
  inlineLoginStatus.value = ''
}

watch(tableGroup, () => {
  cancelAddAccount()
  editingRemark.value = null
  editingMembership.value = null
})

function newAccountAlias(platform, groupId) {
  const base = defaultAccountRemark(platform, groupId).replace(/[\\\/<>:"|?*\x00-\x1f]|\.+$/g, '_')
  const aliases = new Set(maintenance.value.accounts.filter(row => row.platform === platform).map(row => row.alias))
  let alias = Array.from(base).slice(0, 80).join('').replace(/\.+$/, '_')
  for (let index = 2; aliases.has(alias); index++) {
    const suffix = `_${index}`
    alias = Array.from(base).slice(0, 80 - suffix.length).join('') + suffix
  }
  return alias
}

async function loginNewAccount(key) {
  if (!canAddAccount.value || submitting.value || running.value || maintenance.value.checking) return
  const login = loginPlatforms.value.find(item => item.key === key)?.actions.find(action => action.key === 'login')
  if (!login) return
  inlineLoginPlatform.value = key
  inlineLoginStatus.value = ''
  maintenanceError.value = ''
  const groupId = tableGroup.value
  const alias = newAccountAlias(key, groupId)
  const data = new FormData()
  data.append('platform', key)
  data.append('action', 'login')
  data.append('account', alias)
  data.append('account_group', groupId)
  if (login.fields.some(field => field.kind === 'browser')) data.append('headless', loginBrowserMode(login))
  submitting.value = true
  inlineLoginStatus.value = '正在启动登录…'
  try {
    const job = await request('/jobs', { method: 'POST', body: data, headers: { 'X-SAU-Web': '1' } })
    trackJob(job)
    cancelAddAccount()
    await nextTick()
    document.querySelector('#history-heading')?.scrollIntoView({ block: 'nearest' })
  } catch (error) {
    inlineLoginPlatform.value = ''
    inlineLoginStatus.value = ''
    maintenanceError.value = error.message
  } finally {
    submitting.value = false
  }
}

function updateSession(row) {
  editingAccount.value = row
  platform.value = row.platform
  accountGroup.value = row.group_id
  submitError.value = ''
  accountDialog.value = true
}

async function removeAccount(row) {
  if (removingAccount.value) return
  try {
    await ElMessageBox.confirm(`移除「${row.alias}」并删除已保存的登录会话？`, '移除账号', {
      type: 'warning', confirmButtonText: '移除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  removingAccount.value = true
  maintenanceError.value = ''
  try {
    await request('/account-maintenance/account', jsonOptions('DELETE', { platform: row.platform, alias: row.alias }))
    maintenanceRevision++
    maintenance.value.accounts = maintenance.value.accounts.filter(account => accountRowKey(account) !== accountRowKey(row))
    await refreshMaintenance(true)
  } catch (error) {
    maintenanceError.value = error.message
  } finally {
    removingAccount.value = false
  }
}

async function clearHistory() {
  if (clearingHistory.value) return
  try {
    await ElMessageBox.confirm('清空已结束的登录和检查记录？进行中的任务会保留。', '清空任务记录', {
      type: 'warning', confirmButtonText: '清空', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  clearingHistory.value = true
  try {
    const { removed } = await request('/account-maintenance/jobs', {
      method: 'DELETE', headers: { 'X-SAU-Web': '1' },
    })
    jobsRevision++
    jobs.value = jobs.value.filter(job => !removed.includes(job.id))
    await refresh()
  } catch (error) {
    historyError.value = error.message
  } finally {
    clearingHistory.value = false
  }
}

function trackJob(job) {
  jobsRevision++
  jobs.value = [job, ...jobs.value.filter(item => item.id !== job.id)]
  selectedId.value = job.id
}

async function checkAccount(row) {
  if (submitting.value || running.value || maintenance.value.checking) return
  const check = catalog.value.find(item => item.key === row.platform)?.actions.find(action => action.key === 'check')
  if (!check) return
  const data = new FormData()
  data.append('platform', row.platform)
  data.append('action', 'check')
  data.append('account', row.alias)
  if (check.fields.some(field => field.kind === 'browser')) data.append('headless', 'headless')
  submitting.value = true
  maintenanceError.value = ''
  try {
    const job = await request('/jobs', { method: 'POST', body: data, headers: { 'X-SAU-Web': '1' } })
    trackJob(job)
  } catch (error) {
    maintenanceError.value = error.message
  } finally {
    submitting.value = false
  }
}

function loginBrowserMode(action) {
  return action.webBrowserLogin || action.webQrLogin ? 'headless' : 'headed'
}

watch(command, next => {
  values.value = Object.fromEntries(next?.fields.map(field => [
    field.key, field.kind === 'browser'
      ? (operation.value === 'login' ? loginBrowserMode(next) : (field.default === false ? 'headed' : 'headless'))
      : field.default ?? '',
  ]) || [])
  files.value = {}
  legacyMaterial.value = undefined
  directConnection.value = false
  attachments.value = []
  submitError.value = ''
})

async function refreshLog(id) {
  if (!id) return
  try {
    const detail = await request('/jobs/' + id)
    if (selected.value?.id === id) {
      currentLog.value = detail.log
      qrVersion.value = detail.qr_version || ''
    }
  } catch (error) {
    if (selected.value?.id === id) currentLog.value = error.message
  }
}

watch(() => selected.value?.id, id => {
  currentLog.value = selected.value?.log || ''
  qrVersion.value = ''
  refreshLog(id)
})

async function refresh() {
  const revision = jobsRevision
  try {
    const updated = await request('/jobs')
    if (revision !== jobsRevision) return
    jobs.value = updated
    await refreshLog(selected.value?.id)
    historyError.value = ''
  } catch (error) {
    historyError.value = error.message
  }
}

async function importAccount() {
  if (importing.value || !legacyAccount.value) return
  const key = platform.value
  const row = oldAccounts.value.find(item => item.id === legacyAccount.value)
  const alias = accountAlias.value
  importing.value = true
  submitError.value = ''
  try {
    const groupId = await resolveSelectedGroup()
    await request('/legacy/accounts/' + key, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-SAU-Web': '1' },
      body: JSON.stringify({ id: row.id, account: alias }),
    })
    if (platform.value === key) {
      await request('/account-maintenance/membership', jsonOptions('PUT', {
        platform: key, alias, group_id: groupId,
      }))
      await refreshMaintenance(true)
      legacyAccount.value = undefined
    }
  } catch (error) {
    if (platform.value === key) submitError.value = error.response?.data?.error || error.message
  } finally {
    importing.value = false
  }
}

async function submit() {
  if (submitting.value || running.value || !command.value) return
  submitError.value = ''
  const data = new FormData()
  data.append('platform', platform.value)
  data.append('action', operation.value)
  const publishAccounts = mode === 'note' ? [...accounts.value] : []
  if (mode === 'note') {
    if (!publishAccounts.length) return
    data.append('account_group', accountGroup.value)
    for (const alias of publishAccounts) data.append('publish_account', alias)
  }
  for (const field of visibleFields.value) {
    if (mode === 'note' && field.key === 'account') continue
    const value = field.key === 'account' ? accountAlias.value : values.value[field.key]
    if (field.key === 'proxy' && directConnection.value) {
      data.append(field.key, '')
    } else if (field.key === 'file' && legacyMaterial.value) {
      data.append('legacy_material', legacyMaterial.value)
    } else if (field.kind === 'file') {
      for (const file of files.value[field.key] || []) data.append(field.key, file)
    } else if (field.kind === 'schedule' && value) {
      data.append(field.key, value.replace('T', ' '))
    } else if (field.multiple) {
      for (const part of String(value || '').split(/[\s,，]+/).filter(Boolean)) data.append(field.key, part)
    } else if (value !== '' && value != null) {
      data.append(field.key, value)
    }
  }
  for (const file of attachments.value) data.append('attachments', file, file.webkitRelativePath)
  for (const field of visibleFields.value) {
    if (mode === 'note' && field.key === 'account') continue
    if (field.required && !data.has(field.key) && !(field.key === 'file' && legacyMaterial.value)) {
      submitError.value = `请填写${fieldLabel(field)}`
      return
    }
  }
  submitting.value = true
  try {
    if (operation.value === 'login') data.append('account_group', await resolveSelectedGroup())
    if (publishAction.value || operation.value === 'delete') {
      await ElMessageBox.confirm(
        `确认在${platformLabel(platform.value)}执行「${submitLabel.value}」？账号：${publishAccounts.join('、') || accountAlias.value}`,
        '确认操作', { confirmButtonText: '执行', cancelButtonText: '取消', type: 'warning' },
      )
      data.append('confirmed', '1')
    }
    const hasFiles = Array.from(data.values()).some(value => value instanceof File)
    submissionStatus.value = hasFiles ? '正在上传本地素材…' : '正在提交任务…'
    const { data: job } = await axios.post(api + '/jobs', data, {
      headers: { 'X-SAU-Web': '1' },
      ...(hasFiles && { onUploadProgress: ({ progress }) => {
        if (progress == null) return
        submissionStatus.value = progress >= 1
          ? '素材已传输，等待服务器接收任务…'
          : `正在上传本地素材 ${Math.floor(progress * 100)}%`
      } }),
    })
    trackJob(job)
    if (mode === 'accounts') {
      accountDialog.value = false
      await nextTick()
      document.querySelector('#history-heading')?.scrollIntoView({ block: 'nearest' })
    }
  } catch (error) {
    if (error instanceof Error) submitError.value = error.response?.data?.error || error.message
  } finally {
    submissionStatus.value = ''
    submitting.value = false
  }
}

onMounted(() => {
  timer = setInterval(async () => {
    if (polling) return
    polling = true
    try {
      const wasRunning = running.value
      await refresh()
      if (mode === 'accounts' || (wasRunning && !running.value)) await refreshMaintenance()
    } finally {
      polling = false
    }
  }, 2000)
})
onActivated(async () => {
  try {
    const [platforms, materials] = await Promise.all([
      request('/catalog'), request('/legacy/materials').catch(() => []),
    ])
    catalog.value = platforms
    oldMaterials.value = materials
    await Promise.all([refresh(), refreshMaintenance(true)])
  } catch (error) {
    loadError.value = error.message
  } finally {
    loading.value = false
  }
})
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.workspace { max-width: 1260px; margin: 0 auto; color: #202939; }
.terminal-login { margin: 12px 0 16px; color: #465569; font-size: 14px; }
.terminal-login summary { cursor: pointer; color: #245c9f; }
.terminal-login pre { padding: 10px 12px; overflow-x: auto; background: #f3f6fa; border-radius: 6px; }
header { margin-bottom: 24px; }
h2 { font-size: 18px; margin: 0 0 18px; }
.hint { color: #5d697a; }
.workspace-grid { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 20px; align-items: start; }
.account-history { grid-template-columns: minmax(0, 1fr); }
.panel { background: #fff; border: 1px solid #e3e8ef; border-radius: 12px; padding: 22px; min-width: 0; }
.selectors { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.legacy-controls { display: flex; gap: 8px; margin-top: 8px; width: 100%; }
.groups-panel { margin-bottom: 20px; }
.group-heading { flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.group-heading h2 { margin-bottom: 0; }
.group-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.account-check-note { margin: 8px 0 0; text-align: end; }
.account-check-time { color: #b42318; }
.account-check-time.is-fresh { color: #207443; }
.add-account-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; }
.add-account-row .add-account-platform { width: min(240px, 100%); }
.account-remark { box-sizing: border-box; width: 100%; min-height: 32px; padding: 4px 10px; border: 1px solid #dcdfe6; border-radius: 4px; background: #fff; color: inherit; font: inherit; }
.account-edit-cell { display: flex; align-items: center; gap: 6px; min-height: 32px; }
.account-edit-cell .account-remark { min-width: 0; }
.account-field-value { overflow-wrap: anywhere; }
.account-field-edit { display: inline-grid; flex: 0 0 26px; place-items: center; height: 28px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: var(--el-color-primary-dark-2); cursor: pointer; opacity: 0; pointer-events: none; }
.group-accounts-table :deep(.el-table__cell:hover) .account-field-edit, .account-edit-cell:focus-within .account-field-edit { opacity: 1; pointer-events: auto; }
.account-field-edit:hover, .account-field-edit:focus-visible { background: var(--el-color-primary-light-9); }
.account-field-edit:disabled { cursor: wait; }
@media (hover: none) { .account-field-edit { opacity: 1; pointer-events: auto; } }
.account-works-link { display: inline-flex; align-items: center; justify-content: center; flex: 0 0 28px; height: 30px; color: var(--el-color-primary-dark-2); border-radius: 4px; }
.account-works-link:hover, .account-works-link:focus-visible { background: var(--el-color-primary-light-9); }
.account-remark:focus { outline: 1px solid #409eff; outline-offset: -1px; }
.group-strip { display: flex; align-items: end; gap: 8px; margin: 12px 0 0; border-bottom: 1px solid var(--el-border-color-light); }
.group-list { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; min-width: 0; }
.group-filters { flex: none; flex-wrap: nowrap; margin-inline-start: auto; }
.group-item { position: relative; display: flex; align-items: center; max-width: 100%; }
.account-order-cell { display: flex; align-items: center; gap: 6px; min-height: 30px; }
.group-choice { min-height: 40px; max-width: 100%; padding: 6px 10px 4px; border: 0; border-bottom: 2px solid transparent; border-radius: 4px 4px 0 0; background: transparent; color: var(--el-text-color-regular); font: inherit; font-weight: 600; overflow-wrap: anywhere; cursor: pointer; }
.group-choice:hover { color: var(--el-color-primary-dark-2); background: var(--el-color-primary-light-9); }
.group-choice[aria-pressed="true"] { color: var(--el-color-primary-dark-2); border-bottom-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.group-accounts-table { --el-table-header-bg-color: #f5f7fa; --el-table-header-text-color: #45556a; }
.group-delete { position: absolute; inset-block-start: -6px; inset-inline-end: -5px; display: grid; place-items: center; width: 18px; height: 18px; padding: 0; border: 1px solid #fbc4c4; border-radius: 50%; background: #fff; color: #a52d2d; font-size: 14px; line-height: 1; cursor: pointer; opacity: 0; pointer-events: none; }
.group-item:hover .group-delete, .group-item:focus-within .group-delete { opacity: 1; pointer-events: auto; }
@media (hover: none) { .group-item:has(.group-choice[aria-pressed="true"]) .group-delete { opacity: 1; pointer-events: auto; } }
.selectors .el-select { width: 100%; }
.fields { margin: 18px 0; }
.el-select, .el-input { width: 100%; }
.el-alert { margin-bottom: 12px; }
.hint { display: block; font-size: 13px; line-height: 1.5; margin-top: 4px; }
.busy { display: inline-block; margin-left: 10px; }
input[type='file'], input[type='datetime-local'] { max-width: 100%; font: inherit; }
.section-heading { display: flex; justify-content: space-between; align-items: baseline; }
.history-actions { display: flex; align-items: center; gap: 4px; }
.history-actions :deep(.el-button + .el-button) { margin-left: 0; }
.job-row { display: flex; flex-wrap: wrap; align-items: center; margin-bottom: 6px; border: 1px solid #e3e8ef; border-radius: 6px; background: white; }
.selected-job { border-color: #409eff; background: #f2f8ff; }
.job { display: flex; flex: 1 1 160px; justify-content: space-between; gap: 8px; align-items: center; text-align: left; padding: 10px; border: 0; border-radius: 6px; background: transparent; color: inherit; cursor: pointer; }
.job-actions { display: flex; flex-wrap: wrap; gap: 8px; padding: 4px 10px; }
.job-actions :deep(.el-button + .el-button) { margin-left: 0; }
.log { margin: 16px 0 0; padding: 14px; max-height: 420px; overflow: auto; background: #162332; color: #f2f6fa; border-radius: 8px; font-size: 12px; line-height: 1.55; white-space: pre; }
.artifact { display: inline-block; margin: 12px 12px 0 0; color: #175eae; }
.login-qr { margin-top: 16px; text-align: center; }
.login-qr img { width: 200px; max-width: 100%; height: auto; image-rendering: pixelated; }
.login-qr p { margin: 6px 0; color: #5d697a; }
@media (max-width: 1060px) { .workspace-grid { grid-template-columns: 1fr; } }
@media (max-width: 570px) { .selectors { grid-template-columns: 1fr; } .panel { padding: 14px; } }
</style>
