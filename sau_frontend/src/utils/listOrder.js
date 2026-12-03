import { computed, onBeforeUnmount, ref, toValue } from 'vue'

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

  return { items, ...useDragOrder(items, identify, move), keyboard }
}

export function useDragOrder(items, identify, move, movingIds = id => [id]) {
  let cleanup

  function end() {
    cleanup?.()
    cleanup = undefined
  }

  function start(event, id, mode) {
    end()
    const handle = event.currentTarget
    const isGroup = mode === 'group'
    const isColumn = mode === 'column'
    const isVideo = mode === 'video'
    const moving = new Set(movingIds(id))
    const selector = isGroup ? '.group-item' : isColumn ? 'td, th' : isVideo ? '.video-row' : 'tr'
    const horizontal = isGroup || isColumn
    const root = handle.closest(isGroup ? '.group-list' : isVideo ? '.video-rows' : '.el-table')
    const sourceElement = handle.closest(selector)
    const columnClass = element => [...element.classList].find(name => name.startsWith('order-column-'))
    const columnCells = name => [...root.getElementsByClassName(name)]
      .filter(cell => !cell.closest('.order-preview'))
    const elementsFor = element => {
      if (isGroup || isVideo) return [element]
      if (isColumn) return columnCells(columnClass(element))
      return [...element.cells]
    }
    const sourceElements = elementsFor(sourceElement)
    const movingElements = isVideo
      ? [...root.querySelectorAll(selector)].filter(element => {
        const key = element.querySelector('[data-order-key]')?.dataset.orderKey
        return [...moving].some(id => String(id) === key)
      })
      : sourceElements
    const preview = createDragPreview(sourceElements, mode)
    if (isVideo && moving.size > 1) {
      preview.querySelector('legend').textContent += ` · 共 ${moving.size} 条`
    }
    const bounds = sourceElements[0].getBoundingClientRect()
    for (const element of preview.querySelectorAll('[id]')) element.removeAttribute('id')
    root.append(preview)
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', String(id))
    event.dataTransfer.setDragImage(preview, event.clientX - bounds.left, event.clientY - bounds.top)

    let marked = []
    function clearTarget() {
      for (const element of marked) element.removeAttribute('data-order-insert')
      marked = []
    }

    function destination(event) {
      let element = event.target.closest(selector)
      if (isColumn && element) {
        const name = columnClass(element)
        element = name && columnCells(name).find(cell => cell.tagName === 'TH')
      }
      const key = element?.querySelector('[data-order-key]')?.dataset.orderKey
      if (key === undefined) return
      const item = items.value.find(item => String(identify(item)) === key)
      if (item === undefined || moving.has(identify(item))) return
      const bounds = element.getBoundingClientRect()
      const after = horizontal
        ? event.clientX > bounds.left + bounds.width / 2
        : event.clientY > bounds.top + bounds.height / 2
      return { element, id: identify(item), after }
    }

    function over(event) {
      clearTarget()
      const target = destination(event)
      if (!target) return
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
      const edge = horizontal ? (target.after ? 'right' : 'left') : (target.after ? 'bottom' : 'top')
      marked = elementsFor(target.element)
      for (const element of marked) element.dataset.orderInsert = edge
    }

    function leave(event) {
      if (!root.contains(event.relatedTarget)) clearTarget()
    }

    function drop(event) {
      const target = destination(event)
      if (target) {
        event.preventDefault()
        move(id, target.id, target.after, moving)
      }
      end()
    }

    root.addEventListener('dragover', over)
    root.addEventListener('dragleave', leave)
    root.addEventListener('drop', drop)
    cleanup = () => {
      root.removeEventListener('dragover', over)
      root.removeEventListener('dragleave', leave)
      root.removeEventListener('drop', drop)
      clearTarget()
      preview.remove()
      for (const element of movingElements) element.removeAttribute('data-order-source')
    }
    // Let the browser capture the preview before styling the original cells.
    requestAnimationFrame(() => {
      if (!preview.isConnected) return
      for (const element of movingElements) element.dataset.orderSource = ''
    })
  }

  onBeforeUnmount(end)

  return { start, end }
}

function createDragPreview(elements, mode) {
  const preview = document.createElement('div')
  preview.className = 'order-preview'
  preview.setAttribute('aria-hidden', 'true')
  preview.inert = true
  if (mode === 'group' || mode === 'video') {
    const element = elements[0]
    if (mode === 'video') {
      preview.style.width = `${element.getBoundingClientRect().width}px`
      preview.classList.add('video-order-preview')
    }
    preview.append(element.cloneNode(true))
    return preview
  }

  const table = document.createElement('table')
  const body = table.createTBody()
  const row = body.insertRow()
  for (const [index, element] of elements.entries()) {
    const cell = element.cloneNode(true)
    const { width, height } = element.getBoundingClientRect()
    cell.style.width = `${width}px`
    cell.style.height = `${height}px`
    cell.style.backgroundColor = 'var(--el-bg-color)'
    const destination = mode === 'column' && index > 0 ? body.insertRow() : row
    destination.append(cell)
  }
  preview.append(table)
  return preview
}
