<template>
  <el-button size="small" plain :disabled="!text" @click="copyLog">{{ copied ? '已拷贝' : '拷贝日志' }}</el-button>
</template>

<script setup>
import { onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { copyText } from '../utils/copyText'

const props = defineProps({ text: { type: String, default: '' } })
const copied = ref(false)
let reset

async function copyLog() {
  try {
    await copyText(props.text)
    copied.value = true
    clearTimeout(reset)
    reset = setTimeout(() => { copied.value = false }, 1800)
  } catch {
    ElMessage.error('无法拷贝日志')
  }
}

onUnmounted(() => clearTimeout(reset))
</script>
