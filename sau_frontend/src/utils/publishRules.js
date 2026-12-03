export function publishTextError(fields, values) {
  for (const field of fields) {
    const constraint = field.constraints
    const value = values[field.key]
    if (!constraint) continue
    if (constraint.maxItems && Array.isArray(value) && value.length > constraint.maxItems) {
      return `${field.label}超过数量限制。 ${field.rule}`
    }
    if (typeof value !== 'string' || (!field.required && !value)) continue
    if (constraint.symbols) {
      const invalid = [...value.replace(/[,，]/g, ' ').replace(/°c/gi, '℃')].some(char =>
        !/[\p{L}\p{N}\s]/u.test(char) && !constraint.symbols.includes(char),
      )
      if (invalid) return field.label + '含不支持的符号。' + field.rule
      continue
    }
    if (constraint.max === undefined) continue
    const chars = [...(field.key === 'title' || constraint.mode !== 'characters' ? value.trim() : value)]
    let length = chars.length
    if (constraint.mode !== 'characters') {
      length = chars.reduce((sum, char) => sum + (char.codePointAt(0) <= 255 ? .5 : 1), 0)
      if (constraint.mode === 'half-rounded') length = Math.ceil(length)
    }
    if (length < constraint.min || length > constraint.max) {
      return `${field.label}需满足：${field.rule} 当前 ${length} 字。`
    }
  }
  return ''
}
