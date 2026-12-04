import { h } from 'vue'
import { ElNotification } from 'element-plus'

export function notifyPublishQueued(router, kind) {
  const isNote = kind === 'note'
  const label = isNote ? '图文' : '视频'
  const destination = { name: 'VideoQueue', query: { kind: isNote ? 'note' : 'video' } }
  const href = router.resolve(destination).href
  const notice = ElNotification({
    title: `${label}已提交`,
    message: h('span', [`${label}已进入`, h('a', { href }, '发布队列')]),
    customClass: 'publish-queue-notice',
    onClick(event) {
      if (event?.target.closest('.el-notification__closeBtn')) return
      if (event?.target.closest('a') && (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) return
      event?.preventDefault()
      notice.close()
      router.push(destination)
    },
    type: 'success',
    position: 'top-right',
    duration: 8000,
  })
}
