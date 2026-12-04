<template>
  <main class="rules-page">
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <section v-loading="loading" class="rules-panel" aria-label="平台字段规则">
      <div class="rules-filters">
        <label>平台
          <el-select v-model="platformKey" filterable aria-label="平台">
            <el-option v-for="platform in platforms" :key="platform.key" :label="platform.label" :value="platform.key" />
          </el-select>
        </label>
        <label>发布类型
          <el-select v-model="actionKey" aria-label="发布类型">
            <el-option v-for="action in actions" :key="action.key" :label="action.label" :value="action.key" />
          </el-select>
        </label>
      </div>
      <p class="rules-note">规则与发布页的提交检查共用。登录状态、素材审核和平台临时要求由发布时的页面确认。</p>
      <el-table :data="selectedAction?.fields || []" row-key="key">
        <el-table-column label="字段" min-width="135">
          <template #default="{ row }">{{ row.label }}<small class="field-flag">{{ row.flag }}</small></template>
        </el-table-column>
        <el-table-column label="填写要求" min-width="105">
          <template #default="{ row }">{{ row.required ? '必填' : '选填' }}{{ row.multiple ? ' · 可多项' : '' }}</template>
        </el-table-column>
        <el-table-column label="内容规则" min-width="270">
          <template #default="{ row }">
            <span>{{ fieldRuleHint(row) }}</span>
            <small v-if="row.help" class="rule-detail">{{ row.help }}</small>
            <details v-if="row.choices.length" class="rule-detail">
              <summary>可选值（{{ row.choices.length }}）</summary>
              {{ row.choices.join('、') }}
            </details>
            <small v-if="row.default !== null && row.default !== ''" class="rule-detail">
              默认：{{ typeof row.default === 'boolean' ? (row.default ? '开启' : '关闭') : row.default }}
            </small>
          </template>
        </el-table-column>
      </el-table>
    </section>
  </main>
</template>

<script setup>
import { computed, onActivated, ref, watch } from 'vue'
import axios from 'axios'
import { fieldRuleHint } from '../utils/publishRules'

const publishActions = new Set(['upload-video', 'upload-note', 'upload-article'])
const platforms = ref([])
const platformKey = ref('')
const actionKey = ref('')
const loading = ref(true)
const error = ref('')
const actions = computed(() => platforms.value.find(platform => platform.key === platformKey.value)?.actions || [])
const selectedAction = computed(() => actions.value.find(action => action.key === actionKey.value))

watch(actions, list => {
  if (!list.some(action => action.key === actionKey.value)) actionKey.value = list[0]?.key || ''
}, { flush: 'sync' })

onActivated(async () => {
  try {
    const { data } = await axios.get((import.meta.env.VITE_API_BASE_URL || '') + '/web/catalog')
    platforms.value = data.map(platform => ({
      ...platform, actions: platform.actions.filter(action => publishActions.has(action.key)),
    })).filter(platform => platform.actions.length)
    platformKey.value = platforms.value[0]?.key || ''
  } catch (cause) {
    error.value = cause.response?.data?.error || '无法加载平台发布规则'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.rules-page { max-width: 1250px; margin: 0 auto; color: #182433; }
.rules-panel { padding: clamp(12px, 2vw, 24px); border: 1px solid #e0e7ed; border-radius: 12px; background: #fff; }
.rules-filters { display: flex; flex-wrap: wrap; gap: 12px; }
.rules-filters label { display: grid; gap: 6px; width: min(230px, 100%); }
.rules-note, .field-flag, .rule-detail { color: #526677; font-size: 13px; }
.field-flag, .rule-detail { display: block; margin-top: 4px; overflow-wrap: anywhere; }
.rule-detail summary { cursor: pointer; }
</style>
