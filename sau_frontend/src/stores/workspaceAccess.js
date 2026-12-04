import { computed, ref } from 'vue'

export const workspaceRole = ref('local')
export const workspaceMenus = ref([])
export const canManageSharedSettings = computed(() => workspaceRole.value !== 'member')

export function canOpenWorkspaceMenu(path) {
  if (path === '/operations') return workspaceRole.value === 'admin'
  if (path === '/users') return workspaceRole.value !== 'member'
  if (path === '/publish-video/queue') path = '/publish-video'
  return workspaceRole.value !== 'member' || workspaceMenus.value.includes(path)
}
