import { computed, ref, toValue } from 'vue'

const storageKey = 'sau.listOrder'
const preferences = ref(readPreferences())

function readPreferences() {
  try {
    return JSON.parse(localStorage.getItem(storageKey)) || {}
  } catch {
    return {}
  }
}

export function useListOrder(scope, source, identify = value => value) {
  const dragging = ref(null)
  const target = ref(null)
  const items = computed(() => {
    const saved = preferences.value[toValue(scope)]
    if (!Array.isArray(saved)) return source.value
    const rank = new Map(saved.map((id, index) => [id, index]))
    const position = item => rank.get(identify(item)) ?? saved.length
    return [...source.value].sort((a, b) => position(a) - position(b))
  })

  function move(id, destination, after) {
    const keys = items.value.map(identify)
    if (id === destination || !keys.includes(id) || !keys.includes(destination)) return
    keys.splice(keys.indexOf(id), 1)
    keys.splice(keys.indexOf(destination) + Number(after), 0, id)
    preferences.value = { ...preferences.value, [toValue(scope)]: keys }
    try {
      localStorage.setItem(storageKey, JSON.stringify(preferences.value))
    } catch {
      // Keep the reordered list usable even when browser storage is unavailable.
    }
  }

  function start(event, id) {
    dragging.value = id
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', String(id))
  }

  function over(event, id) {
    if (dragging.value === null || dragging.value === id) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'move'
    target.value = id
  }

  function end() {
    dragging.value = null
    target.value = null
  }

  function drop(event, id, horizontal = false) {
    if (dragging.value === null) return
    event.preventDefault()
    const bounds = event.currentTarget.getBoundingClientRect()
    const after = horizontal ? event.clientX > bounds.left + bounds.width / 2 : event.clientY > bounds.top + bounds.height / 2
    move(dragging.value, id, after)
    end()
  }

  function keyboard(event, id, horizontal = false, visible = items.value) {
    const previous = horizontal ? 'ArrowLeft' : 'ArrowUp'
    const next = horizontal ? 'ArrowRight' : 'ArrowDown'
    if (event.key !== previous && event.key !== next) return
    event.preventDefault()
    const forward = event.key === next
    const index = visible.findIndex(item => identify(item) === id)
    const destination = visible[index + (forward ? 1 : -1)]
    if (destination !== undefined) move(id, identify(destination), forward)
  }

  return { items, isTarget: id => target.value === id, start, over, drop, end, keyboard }
}
