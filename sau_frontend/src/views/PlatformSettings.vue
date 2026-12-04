<template>
  <main class="platform-settings" aria-label="平台配置">
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <p class="platform-settings-note">发布页的选择会映射为各平台支持的选项。下载或原创设为「无」时跳过该项，选择 AI 生成时使用平台对应的作者声明。</p>
    <el-table v-loading="loading" :data="platforms" row-key="key" border>
      <el-table-column label="平台" prop="label" min-width="140" />
      <el-table-column v-for="field in fields" :key="field.key" :label="field.label"
        :min-width="field.key === 'author_declaration' ? 240 : field.key === 'multi_device_online' ? 135 : 115">
        <template #default="{ row }">
          <el-select v-if="workspaceRole !== 'member' && row.choices[field.key].length > 1"
            :model-value="row.settings[field.key]" :aria-label="`${row.label} ${field.label}`"
            :disabled="saving.has(row.key)" @change="saveSetting(row, field.key, $event)">
            <el-option v-for="option in row.choices[field.key]" :key="option.value"
              :value="option.value" :label="option.label" />
          </el-select>
          <span v-else>{{ row.choices[field.key].find(option => option.value === row.settings[field.key])?.label }}</span>
        </template>
      </el-table-column>
    </el-table>
    <PlatformFieldRules />
  </main>
</template>

<script setup>
import { onActivated, reactive, ref } from 'vue'
import axios from 'axios'
import { workspaceRole } from '../stores/workspaceAccess'
import PlatformFieldRules from '../components/PlatformFieldRules.vue'

const endpoint = (import.meta.env.VITE_API_BASE_URL || '') + '/web/video-platform-preferences'
const platforms = ref([])
const fields = ref([])
const loading = ref(false)
const saving = reactive(new Set())
const error = ref('')

async function loadSettings() {
  if (loading.value || saving.size) return
  loading.value = true
  error.value = ''
  try {
    const { data } = await axios.get(endpoint)
    platforms.value = data.platforms
    fields.value = data.fields
  } catch (cause) {
    error.value = cause.response?.data?.error || '无法读取平台配置'
  } finally {
    loading.value = false
  }
}

async function saveSetting(platform, field, value) {
  if (saving.has(platform.key)) return
  saving.add(platform.key)
  error.value = ''
  try {
    const { data } = await axios.put(endpoint + '/' + platform.key, { ...platform.settings, [field]: value }, {
      headers: { 'X-SAU-Web': '1' },
    })
    platform.settings = data
  } catch (cause) {
    error.value = cause.response?.data?.error || '保存平台配置失败'
  } finally {
    saving.delete(platform.key)
  }
}

onActivated(loadSettings)
</script>

<style scoped>
.platform-settings { max-width: 1080px; margin: 0 auto; padding: clamp(12px, 2vw, 24px); border: 1px solid #e0e7ed; border-radius: 12px; background: #fff; }
.platform-settings-note { margin: 0 0 14px; color: #526174; font-size: 14px; }
.platform-settings .el-alert { margin-bottom: 12px; }
.platform-settings .el-select { width: 100%; }
</style>
