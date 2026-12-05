import { ElNotification } from 'element-plus'

export function openPublishQueue(router, kind) {
  const label = kind === 'note' ? '图文' : '视频'
  ElNotification({
    title: `${label}已提交`,
    message: `${label}已进入发布队列`,
    type: 'success',
    position: 'top-right',
    duration: 8000,
  })
  return router.push({ name: 'VideoQueue', query: { kind } })
}
