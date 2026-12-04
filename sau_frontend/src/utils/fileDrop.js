function hasFiles(transfer) {
  return Array.from(transfer?.types || []).includes('Files')
    || Array.from(transfer?.items || []).some(item => item.kind === 'file')
    || Boolean(transfer?.files?.length)
}

export function droppedFiles(transfer) {
  const files = Array.from(transfer?.files || [])
  return files.length ? files : Array.from(transfer?.items || [])
    .filter(item => item.kind === 'file')
    .map(item => item.getAsFile())
    .filter(Boolean)
}

const zones = new WeakMap()

export const vFileDrop = {
  mounted(element, binding) {
    const zone = { receive: binding.value }
    function dragover(event) {
      if (!hasFiles(event.dataTransfer)) return
      event.preventDefault()
      event.dataTransfer.dropEffect = zone.receive ? 'copy' : 'none'
      element.classList.toggle('is-file-over', Boolean(zone.receive))
    }
    function dragleave(event) {
      if (!element.contains(event.relatedTarget)) element.classList.remove('is-file-over')
    }
    function drop(event) {
      if (!hasFiles(event.dataTransfer)) return
      event.preventDefault()
      event.stopPropagation()
      element.classList.remove('is-file-over')
      const files = droppedFiles(event.dataTransfer)
      if (files.length) zone.receive?.(files, event)
    }
    const listeners = { dragover, dragleave, drop }
    for (const [event, listener] of Object.entries(listeners)) element.addEventListener(event, listener, true)
    zone.dispose = () => {
      for (const [event, listener] of Object.entries(listeners)) element.removeEventListener(event, listener, true)
    }
    zones.set(element, zone)
  },
  updated(element, binding) {
    zones.get(element).receive = binding.value
    if (!binding.value) element.classList.remove('is-file-over')
  },
  unmounted(element) {
    zones.get(element).dispose()
    zones.delete(element)
  },
}
