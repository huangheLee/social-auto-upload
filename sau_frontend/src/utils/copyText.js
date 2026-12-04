export async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
  } else {
    const input = document.createElement('textarea')
    input.value = text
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
}
