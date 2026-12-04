<template>
  <el-button size="small" plain :disabled="!text" @click="copyLog">{{ copied ? '已拷贝' : '拷贝日志' }}</el-button>
</template>

<script setup>
import { onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'

const props = defineProps({ text: { type: String, default: '' } })
const copied = ref(false)
let reset

async function copyLog() {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(props.text)
    } else {
      const input = document.createElement('textarea')
      input.value = props.text
      input.style.position = 'fixed'
      input.style.opacity = '0'
      input.readOnly = true
      document.body.append(input)
      try {
        input.select()
        if (!document.execCommand('copy')) throw new Error('copy failed')
      } finally {
        input.remove()
      }
    }
    copied.value = true
    clearTimeout(reset)
    reset = setTimeout(() => { copied.value = false }, 1800)
  } catch {
    ElMessage.error('无法拷贝日志')
  }
}

onUnmounted(() => clearTimeout(reset))
</script>
