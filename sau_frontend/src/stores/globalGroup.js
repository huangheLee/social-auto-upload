import { computed, ref, watch } from 'vue'
import { useListOrder } from '../utils/listOrder'

const storageKey = 'sau.globalAccountGroup'

function storedGroupId() {
  try {
    const value = JSON.parse(localStorage.getItem(storageKey))
    return Number.isInteger(value) && value >= 0 ? value : null
  } catch {
    return null
  }
}

const preferredGroupId = ref(storedGroupId())
const memberSelection = ref(null)
const memberDefault = ref(null)
let managedMember = false
const namedGroups = ref([])
const hasUngroupedAccounts = ref(false)
const allowUngrouped = ref(true)
const ungrouped = { id: 0, name: '未分组' }
const { items: orderedGroups } = useListOrder('account-groups', namedGroups, group => group.id)

export const globalGroups = computed(() => allowUngrouped.value && (memberDefault.value === 0 || hasUngroupedAccounts.value || !orderedGroups.value.length)
  ? [...orderedGroups.value, ungrouped] : orderedGroups.value)

export const globalGroupId = computed({
  get: () => {
    const selection = managedMember ? memberSelection.value : preferredGroupId.value
    const preferred = globalGroups.value.find(group => group.id === selection)
    const defaultGroup = globalGroups.value.find(group => group.id === memberDefault.value)
      || orderedGroups.value.find(group => group.name === '紫荆') || globalGroups.value[0]
    return (preferred || defaultGroup)?.id
  },
  set: id => {
    if (!globalGroups.value.some(group => group.id === id)) return
    if (managedMember) memberSelection.value = id
    else preferredGroupId.value = id
  },
})

export function setMemberDefaultGroup(id) {
  managedMember = true
  memberDefault.value = id
}

export function updateGlobalGroups(groups, accounts, ungroupedAllowed = true) {
  allowUngrouped.value = ungroupedAllowed
  namedGroups.value = groups
  hasUngroupedAccounts.value = accounts.some(account => account.group_id === 0)
  const selection = managedMember ? memberSelection : preferredGroupId
  if (selection.value !== null && !globalGroups.value.some(group => group.id === selection.value)) {
    selection.value = null
  }
}

watch(preferredGroupId, value => {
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
      return (customIds.value ?? [globalGroupId.value]).filter(id => availableGroups.value.some(group => group.id === id))
    },
    set: ids => { customIds.value = ids },
  })
}
