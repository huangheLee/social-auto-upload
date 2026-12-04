import { h } from 'vue'
import { ElNotification } from 'element-plus'

export function notifyPublishQueued(router, kind) {
  const isNote = kind === 'note'
  const label = isNote ? '图文' : '视频'
  const href = router.resolve({ name: 'VideoQueue', query: { kind: isNote ? 'note' : 'video' } }).href
  const notice = ElNotification({
    title: `${label}已提交`,
    message: h('span', [`${label}已进入`, h('a', { href, onClick: () => notice.close() }, '发布队列')]),
    type: 'success',
    position: 'top-right',
    duration: 8000,
  })
}
