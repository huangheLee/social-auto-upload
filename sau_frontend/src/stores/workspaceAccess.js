import { computed, ref } from 'vue'

export const workspaceRole = ref('local')
export const workspaceMenus = ref([])
export const canManageSharedSettings = computed(() => workspaceRole.value !== 'member')

export function canOpenWorkspaceMenu(path) {
  if (path === '/operations') return workspaceRole.value === 'admin'
  if (path === '/users') return workspaceRole.value !== 'member'
  if (path === '/publish-video/queue' && workspaceRole.value === 'member') {
    return workspaceMenus.value.some(menu => menu === '/publish-video' || menu === '/publish-note')
  }
  return workspaceRole.value !== 'member' || workspaceMenus.value.includes(path)
}
