export function fieldRuleHint(field) {
  const rule = field.customRule || {}
  const parts = [field.rule]
  if (rule.min != null) parts.push(`生效下限 ${field.constraints?.min ?? rule.min} 字。`)
  if (rule.max != null) parts.push(`生效上限 ${field.constraints?.max ?? rule.max} 字。`)
  if (rule.replacements?.length) parts.push(`发布前按顺序替换 ${rule.replacements.length} 项文本。`)
  if (rule.description) parts.push(rule.description)
  return parts.filter(Boolean).join(' ')
}

export function publishTextError(fields, values) {
  for (const field of fields) {
    const constraint = field.constraints
    let value = values[field.key]
    if (!constraint) continue
    const hint = fieldRuleHint(field)
    if (constraint.maxItems && Array.isArray(value) && value.length > constraint.maxItems) {
      return `${field.label}超过数量限制。 ${hint}`
    }
    if (typeof value !== 'string' || (!field.required && !value && constraint.maxWithTags == null)) continue
    for (const [source, replacement] of constraint.replacements || []) {
      value = value.split(source).join(replacement)
    }
    if (constraint.collapseWhitespace) value = value.trim().replace(/\s+/g, ' ')
    if (constraint.symbols && [...value].some(char =>
      !/[\p{L}\p{N}\s]/u.test(char) && !constraint.symbols.includes(char),
    )) return field.label + '含不支持的符号。' + hint
    if (constraint.maxWithTags != null) {
      let tags = values.tags || ''
      const tagRules = fields.find(item => item.key === 'tags')?.constraints
      for (const [source, replacement] of tagRules?.replacements ?? []) {
        tags = tags.split(source).join(replacement)
      }
      const topics = tags.split(',').map(tag => tag.trim().replace(/^#+/, ''))
        .filter(Boolean).slice(0, 3).map(tag => `#${tag} `).join('')
      const length = value.length + topics.length + (value && topics ? 1 : 0)
      if (length > constraint.maxWithTags) {
        return `描述与话题合计最多 ${constraint.maxWithTags} 字，当前 ${length} 字，请缩短正文或话题。`
      }
    }
    if (constraint.min == null && constraint.max == null) continue
    const chars = [...(field.key === 'title' || (constraint.mode && constraint.mode !== 'characters') ? value.trim() : value)]
    let length = chars.length
    if (constraint.mode === 'half' || constraint.mode === 'half-rounded') {
      length = chars.reduce((sum, char) => sum + (char.codePointAt(0) <= 255 ? .5 : 1), 0)
      if (constraint.mode === 'half-rounded') length = Math.ceil(length)
    }
    if ((constraint.min != null && length < constraint.min) || (constraint.max != null && length > constraint.max)) {
      return `${field.label}需满足：${hint} 替换后当前 ${length} 字。`
    }
  }
  return ''
}
