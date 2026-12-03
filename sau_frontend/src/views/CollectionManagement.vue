<template>
  <main class="collection-workspace">
    <h1>合集管理</h1>
    <el-tabs v-model="kind" aria-label="合集类型">
      <el-tab-pane label="视频" name="video" />
      <el-tab-pane label="图文" name="note" />
    </el-tabs>
    <section class="collection-panel" v-loading="loading" :aria-label="kind === 'video' ? '视频合集' : '图文合集'">
      <div class="collection-actions">
        <el-button type="primary" :disabled="loading || !!loadError" @click="edit()">添加合集</el-button>
      </div>
      <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
      <el-table :data="visibleCollections" row-key="id" empty-text="暂无合集">
        <el-table-column prop="name" label="本地合集" min-width="140" />
        <el-table-column label="平台合集" min-width="180">
          <template #default="{ row }">
            <ul v-if="Object.keys(row.mappings).length" class="mapping-list">
              <li v-for="(name, platform) in row.mappings" :key="platform">
                {{ platformLabel(platform) }} · {{ name }}
              </li>
            </ul>
            <span v-else>未关联</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="122">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="saving" @click="edit(row)">编辑</el-button>
            <el-button link type="danger" :disabled="saving" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="dialogOpen" :title="draft.id ? '编辑合集' : '添加合集'" width="min(540px, 92vw)"
      :before-close="closeDialog" :close-on-click-modal="false">
      <el-form label-position="top" :disabled="saving" @submit.prevent="save">
        <el-form-item label="本地合集名称">
          <el-input v-model="draft.name" maxlength="80" />
        </el-form-item>
        <el-form-item label="关联平台">
          <el-select v-model="draft.platforms" multiple clearable placeholder="选择平台">
            <el-option v-for="platform in eligiblePlatforms" :key="platform.key" :label="platform.label" :value="platform.key" />
          </el-select>
        </el-form-item>
        <el-form-item v-for="platform in draft.platforms" :key="platform" :label="`${platformLabel(platform)}合集`">
          <el-select v-model="draft.mappings[platform]" filterable allow-create default-first-option
            placeholder="选择已录入的合集，或输入平台已有合集的准确名称">
            <el-option v-for="name in knownNames(platform)" :key="name" :label="name" :value="name" />
          </el-select>
        </el-form-item>
        <el-alert v-if="actionError" :title="actionError" type="error" :closable="false" show-icon />
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="dialogOpen = false">取消</el-button>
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
const catalog = ref([])
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const actionError = ref('')
const dialogOpen = ref(false)
const draft = ref({ id: null, kind: 'video', name: '', platforms: [], mappings: {} })

const visibleCollections = computed(() => collections.value.filter(row => row.kind === kind.value))
const eligiblePlatforms = computed(() => catalog.value.filter(platform => platform.actions.some(action =>
  draft.value.kind === 'video'
    ? action.key === 'upload-video' && action.fields.some(field => ['collection', 'playlist'].includes(field.key))
    : ['upload-note', 'upload-article'].includes(action.key),
)))

function platformLabel(key) {
  return catalog.value.find(platform => platform.key === key)?.label || key
}

function knownNames(platform) {
  return [...new Set(collections.value.filter(row => row.kind === draft.value.kind)
    .map(row => row.mappings[platform]).filter(Boolean))]
}

function edit(row) {
  const mappings = { ...row?.mappings }
  draft.value = { id: row?.id, kind: kind.value, name: row?.name || '', platforms: Object.keys(mappings), mappings }
  actionError.value = ''
  dialogOpen.value = true
}

function closeDialog(done) {
  if (!saving.value) done()
}

async function save() {
  if (saving.value) return
  const { id, kind, name, platforms, mappings } = draft.value
  if (!name.trim() || platforms.some(platform => !mappings[platform]?.trim())) {
    actionError.value = '请填写本地合集名称和所选平台的合集名称'
    return
  }
  actionError.value = ''
  saving.value = true
  const body = { kind, name, mappings: Object.fromEntries(platforms.map(platform => [platform, mappings[platform]])) }
  try {
    const { data } = id ? await axios.put(`${endpoint}/${id}`, body, config) : await axios.post(endpoint, body, config)
    collections.value = [...collections.value.filter(row => row.id !== data.id), data]
      .sort((first, second) => first.name.localeCompare(second.name, 'zh-CN'))
    dialogOpen.value = false
  } catch (cause) {
    actionError.value = cause.response?.data?.error || '保存合集失败'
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
    const [platforms, saved] = await Promise.all([axios.get(api + '/catalog'), axios.get(endpoint)])
    catalog.value = platforms.data
    collections.value = saved.data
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
.collection-actions, .dialog-actions { display: flex; justify-content: flex-end; margin-bottom: 12px; }
.dialog-actions { margin: 16px 0 0; }
.mapping-list { padding: 0; margin: 0; list-style: none; overflow-wrap: anywhere; }
</style>
