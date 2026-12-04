<template>
  <section v-loading="loading" class="field-rules" aria-label="发布字段规则">
    <h2>发布字段规则</h2>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div class="filters">
      <el-select v-model="platformKey" filterable aria-label="规则平台">
        <el-option v-for="item in platforms" :key="item.key" :label="item.label" :value="item.key" />
      </el-select>
      <el-select v-model="actionKey" aria-label="发布类型">
        <el-option v-for="item in actions" :key="item.key" :label="item.label" :value="item.key" />
      </el-select>
    </div>
    <el-table :data="currentAction?.fields || []" row-key="key">
      <el-table-column prop="label" label="字段" min-width="125" />
      <el-table-column label="填写要求" min-width="300">
        <template #default="{ row }">
          <div>{{ row.required ? '必填' : '选填' }} · {{ fieldRuleHint(row) }}</div>
          <small v-if="row.choices.length">{{ row.choices.join('、') }}</small>
        </template>
      </el-table-column>
      <el-table-column v-if="editable" label="操作" width="84">
        <template #default="{ row }">
          <el-button text :aria-label="`编辑${row.label}规则`" @click="edit(row)">编辑</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="editing" :title="`${selectedField?.label || ''}规则`" width="min(560px, 94vw)">
      <el-form label-position="top" @submit.prevent="save">
        <p v-if="selectedField?.rule" class="default-rule">{{ selectedField.rule }}</p>
        <div v-if="isTextField" class="filters">
          <el-form-item label="最短字符数">
            <el-input-number v-model="draft.min" :min="0" :max="100000" :precision="0" aria-label="最短字符数" />
          </el-form-item>
          <el-form-item label="最长字符数">
            <el-input-number v-model="draft.max" :min="0" :max="100000" :precision="0" aria-label="最长字符数" />
          </el-form-item>
        </div>
        <el-form-item v-if="isTextField" label="文本替换">
          <div class="replacement-list">
            <div v-for="(pair, index) in draft.replacements" :key="pair.id" class="replacement">
              <el-input v-model="pair.source" placeholder="替换前" :aria-label="`第 ${index + 1} 项替换前`" maxlength="200" />
              <el-input v-model="pair.target" placeholder="替换后（留空即删除）" :aria-label="`第 ${index + 1} 项替换后`" maxlength="200" />
              <el-button text type="danger" @click="draft.replacements.splice(index, 1)">移除</el-button>
            </div>
            <el-button plain :disabled="draft.replacements.length >= 30" @click="addReplacement">添加替换</el-button>
          </div>
        </el-form-item>
        <el-form-item label="规则说明">
          <el-input v-model="draft.description" type="textarea" :rows="3" maxlength="1000" aria-label="规则说明" />
        </el-form-item>
        <el-alert v-if="saveError" :title="saveError" type="error" :closable="false" />
        <div class="actions">
          <el-button :disabled="saving" @click="editing = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving">保存</el-button>
        </div>
      </el-form>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, onActivated, ref, watch } from 'vue'
import axios from 'axios'
import { canManageSharedSettings as editable } from '../stores/workspaceAccess'
import { fieldRuleHint } from '../utils/publishRules'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const platforms = ref([])
const platformKey = ref('')
const actionKey = ref('')
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const saveError = ref('')
const editing = ref(false)
const selectedField = ref(null)
const draft = ref({})
let replacementId = 0
const actions = computed(() => platforms.value.find(item => item.key === platformKey.value)?.actions || [])
const currentAction = computed(() => actions.value.find(item => item.key === actionKey.value))
const isTextField = computed(() => selectedField.value?.kind === 'text' && selectedField.value.key !== 'account'
  && !selectedField.value.multiple)
watch(actions, list => {
  if (!list.some(item => item.key === actionKey.value)) actionKey.value = list[0]?.key || ''
})

function addReplacement() {
  draft.value.replacements.push({ id: replacementId++, source: '', target: '' })
}

function edit(field) {
  selectedField.value = field
  const rule = field.customRule || {}
  draft.value = {
    min: rule.min ?? null, max: rule.max ?? null, description: rule.description || '',
    replacements: (rule.replacements || []).map(([source, target]) => ({ id: replacementId++, source, target })),
  }
  saveError.value = ''
  editing.value = true
}

async function save() {
  if (saving.value) return
  const field = selectedField.value
  const { min, max, description, replacements } = draft.value
  saving.value = true
  try {
    const { data } = await axios.put(`${api}/platform-field-rules/${platformKey.value}/${actionKey.value}/${field.key}`, {
      min: min ?? null, max: max ?? null, description, replacements: replacements.map(({ source, target }) => [source, target]),
    }, { headers: { 'X-SAU-Web': '1' } })
    field.customRule = data.rule
    field.constraints = data.constraints
    editing.value = false
  } catch (cause) {
    saveError.value = cause.response?.data?.error || '保存字段规则失败'
  } finally {
    saving.value = false
  }
}

onActivated(async () => {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const { data } = await axios.get(api + '/catalog')
    const publish = new Set(['upload-video', 'upload-note', 'upload-article'])
    platforms.value = data.map(item => ({ ...item, actions: item.actions.filter(action => publish.has(action.key)) }))
      .filter(item => item.actions.length)
    if (!platformKey.value) platformKey.value = platforms.value[0]?.key || ''
  } catch (cause) {
    error.value = cause.response?.data?.error || '无法读取发布字段'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.field-rules { margin-top: 24px; }
.field-rules h2 { margin: 0 0 12px; font-size: 17px; }
.filters, .replacement { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.filters { margin-bottom: 12px; }
.filters > .el-select { width: min(220px, 100%); }
.replacement-list { display: grid; gap: 8px; width: 100%; justify-items: start; }
.replacement { width: 100%; }
.replacement .el-input { flex: 1 1 130px; }
.default-rule { margin-top: 0; color: #526174; }
.actions { display: flex; justify-content: flex-end; margin-top: 12px; }
</style>
