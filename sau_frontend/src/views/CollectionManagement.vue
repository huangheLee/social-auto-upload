<template>
  <main class="collection-workspace">
    <h1>合集管理</h1>
    <el-tabs v-model="kind" aria-label="合集类型">
      <el-tab-pane label="视频" name="video" />
      <el-tab-pane label="图文" name="note" />
    </el-tabs>

    <section class="collection-panel" v-loading="loading">
      <div class="collection-actions">
        <el-button type="primary" :disabled="unavailable" @click="editName()">添加本地合集</el-button>
        <el-button :disabled="unavailable || !availablePlatforms.length" @click="editPlatform()">添加平台列</el-button>
      </div>
      <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
      <el-table :data="visibleCollections" row-key="id" empty-text="暂无本地合集">
        <el-table-column prop="name" label="本地合集" min-width="160" />
        <el-table-column v-for="platform in columns" :key="platform" :min-width="210">
          <template #header>
            <div class="platform-heading">
              <span>{{ platformLabel(platform) }}</span>
              <el-button link type="primary" :disabled="unavailable" @click="editPlatform(platform)">维护选项</el-button>
            </div>
          </template>
          <template #default="{ row }">
            <el-select :model-value="row.mappings[platform]" filterable clearable
              :aria-label="`${row.name}的${platformLabel(platform)}合集`"
              :disabled="unavailable" :placeholder="knownNames(platform).length ? '选择合集' : '请先维护选项'"
              @change="linkCollection(row, platform, $event)">
              <el-option v-for="name in knownNames(platform)" :key="name" :label="name" :value="name" />
              <template #empty>
                <div class="empty-options">
                  <el-button link type="primary" @click="editPlatform(platform)">录入平台合集名称</el-button>
                </div>
              </template>
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="122">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="unavailable" @click="editName(row)">改名</el-button>
            <el-button link type="danger" :disabled="unavailable" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="nameOpen" :title="nameDraft.id ? '修改本地合集名称' : '添加本地合集'"
      width="min(480px, 92vw)" :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="saveName">
        <el-form-item label="本地合集名称">
          <el-input v-model="nameDraft.name" maxlength="80" />
        </el-form-item>
        <el-alert v-if="actionError" :title="actionError" type="error" :closable="false" show-icon />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="nameOpen = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="saving">保存</el-button>
        </div>
      </el-form>
    </el-dialog>

    <el-dialog v-model="platformOpen" :title="platformDraft.existing ? '维护平台合集选项' : '添加平台列'"
      width="min(480px, 92vw)" :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="savePlatform">
        <el-form-item label="平台">
          <el-select v-model="platformDraft.platform" :disabled="platformDraft.existing" placeholder="选择平台">
            <el-option v-for="platform in platformDraft.existing ? eligiblePlatforms : availablePlatforms"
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
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'

const api = (import.meta.env.VITE_API_BASE_URL || '') + '/web'
const endpoint = api + '/collections'
const config = { headers: { 'X-SAU-Web': '1' } }
const kind = ref('video')
const collections = ref([])
const platformOptions = ref([])
const catalog = ref([])
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const actionError = ref('')
const nameOpen = ref(false)
const platformOpen = ref(false)
const nameDraft = ref({})
const platformDraft = ref({})

const unavailable = computed(() => loading.value || saving.value || !!loadError.value)
const visibleCollections = computed(() => collections.value.filter(row => row.kind === kind.value))
const visibleOptions = computed(() => platformOptions.value.filter(row => row.kind === kind.value))
const eligiblePlatforms = computed(() => catalog.value.filter(platform => platform.actions.some(action =>
  kind.value === 'video'
    ? action.key === 'upload-video' && action.fields.some(field => ['collection', 'playlist'].includes(field.key))
    : ['upload-note', 'upload-article'].includes(action.key),
)))
const columns = computed(() => [...new Set([
  ...visibleOptions.value.map(row => row.platform),
  ...visibleCollections.value.flatMap(row => Object.keys(row.mappings)),
])])
const availablePlatforms = computed(() => eligiblePlatforms.value.filter(platform => !columns.value.includes(platform.key)))

function platformLabel(key) {
  return catalog.value.find(platform => platform.key === key)?.label || key
}

function knownNames(platform) {
  return [...new Set([
    ...(visibleOptions.value.find(row => row.platform === platform)?.names || []),
    ...visibleCollections.value.map(row => row.mappings[platform]).filter(Boolean),
  ])]
}

function editName(row) {
  nameDraft.value = row ? { ...row } : { kind: kind.value, name: '', mappings: {} }
  actionError.value = ''
  nameOpen.value = true
}

function editPlatform(platform) {
  platformDraft.value = {
    kind: kind.value, platform, existing: !!platform,
    names: platform ? knownNames(platform).join('\n') : '',
  }
  actionError.value = ''
  platformOpen.value = true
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

async function saveName() {
  if (saving.value) return
  if (!nameDraft.value.name.trim()) {
    actionError.value = '请填写本地合集名称'
    return
  }
  saving.value = true
  try {
    await saveRow(nameDraft.value)
    nameOpen.value = false
  } catch (cause) {
    actionError.value = cause.response?.data?.error || '保存合集失败'
  } finally {
    saving.value = false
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
    const { data } = await axios.put(`${endpoint}/platform-options/${kind}/${platform}`,
      { names: names.split(/\r?\n/).map(name => name.trim()).filter(Boolean) }, config)
    const index = platformOptions.value.findIndex(row => row.kind === kind && row.platform === platform)
    if (index < 0) platformOptions.value.push(data)
    else platformOptions.value[index] = data
    platformOpen.value = false
  } catch (cause) {
    actionError.value = cause.response?.data?.error || '保存平台合集选项失败'
  } finally {
    saving.value = false
  }
}

async function linkCollection(row, platform, name) {
  if (saving.value) return
  const mappings = { ...row.mappings }
  if (name) mappings[platform] = name
  else delete mappings[platform]
  saving.value = true
  try {
    await saveRow({ ...row, mappings })
  } catch (cause) {
    ElMessage.error(cause.response?.data?.error || '保存平台关联失败')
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

onMounted(async () => {
  try {
    const [platforms, saved, options] = await Promise.all([
      axios.get(api + '/catalog'), axios.get(endpoint), axios.get(endpoint + '/platform-options'),
    ])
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
h1 { margin: 0 0 12px; font-size: clamp(28px, 3vw, 42px); }
.collection-panel { padding: 16px; border: 1px solid #e0e7ed; border-radius: 12px; background: #fff; }
.collection-actions, .dialog-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; margin-bottom: 12px; }
.platform-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.empty-options { padding: 10px; text-align: center; }
.dialog-actions { margin: 16px 0 0; }
</style>
