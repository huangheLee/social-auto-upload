import { computed, ref, watch } from 'vue'

const storageKey = 'sau.globalAccountGroup'

function storedGroupId() {
  try {
    const value = JSON.parse(localStorage.getItem(storageKey))
    return Number.isInteger(value) && value >= 0 ? value : null
  } catch {
    return null
  }
}

export const globalGroupId = ref(storedGroupId())
export const globalGroups = ref([])

export function updateGlobalGroups(groups, accounts) {
  globalGroups.value = [
    ...(accounts.some(account => account.group_id === 0) ? [{ id: 0, name: '未分组' }] : []),
    ...groups,
  ]
  if (globalGroupId.value !== null && !globalGroups.value.some(group => group.id === globalGroupId.value)) {
    globalGroupId.value = null
  }
}

watch(globalGroupId, value => {
  try {
    localStorage.setItem(storageKey, JSON.stringify(value))
  } catch {
    // The selection still applies for the current page session.
  }
})

export function usePageGroupIds(availableGroups) {
  const customIds = ref(null)
  watch(globalGroupId, () => { customIds.value = null })
  return computed({
    get: () => {
      const defaults = globalGroupId.value === null ? [] : [globalGroupId.value]
      return (customIds.value ?? defaults).filter(id => availableGroups.value.some(group => group.id === id))
    },
    set: ids => { customIds.value = ids },
  })
}
