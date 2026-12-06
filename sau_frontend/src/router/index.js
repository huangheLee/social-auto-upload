import { createRouter, createWebHashHistory } from 'vue-router'
import Workspace from '../views/Workspace.vue'
import VideoPublish from '../views/VideoPublish.vue'
import AccountManagement from '../views/AccountManagement.vue'
import MaterialManagement from '../views/MaterialManagement.vue'
import PublishCenter from '../views/PublishCenter.vue'
import About from '../views/About.vue'

const routes = [
  { path: '/', redirect: '/accounts' },
  { path: '/accounts', name: 'Accounts', component: Workspace, props: { mode: 'accounts' }, meta: { title: '账号集成' } },
  { path: '/publish-video', name: 'PublishVideo', component: VideoPublish, meta: { title: '发布视频' } },
  { path: '/publish-video/queue', name: 'VideoQueue', component: () => import('../views/VideoQueue.vue'), meta: { title: '发布队列' } },
  { path: '/publish-note', name: 'PublishNote', component: () => import('../views/NotePublish.vue'), meta: { title: '发布图文' } },
  { path: '/users', name: 'Users', component: () => import('../views/UserManagement.vue'), meta: { title: '用户管理' } },
  { path: '/operations', name: 'Operations', component: () => import('../views/OperationsManagement.vue'), meta: { title: '运维管理' } },
  { path: '/groups', name: 'Groups', component: () => import('../views/GroupManagement.vue'), meta: { title: '分组管理' } },
  { path: '/collections', name: 'Collections', component: () => import('../views/AccountCollections.vue'), meta: { title: '内容合集' } },
  { path: '/author-declarations', name: 'AuthorDeclarations', component: () => import('../views/AuthorDeclarations.vue'), meta: { title: '作者声明' } },
  { path: '/platform-settings', name: 'PlatformSettings', component: () => import('../views/PlatformSettings.vue'), meta: { title: '字段处理' } },
  { path: '/publish-rules', name: 'PublishRules', component: () => import('../views/PublishRules.vue'), meta: { title: '命令行手册' } },
  { path: '/api-sync', name: 'ApiSync', component: () => import('../views/ApiSync.vue'), meta: { title: '接口对接' } },
  {
    path: '/account-management',
    name: 'AccountManagement',
    component: AccountManagement,
    meta: { title: '账号集成' }
  },
  {
    path: '/material-management',
    name: 'MaterialManagement',
    component: MaterialManagement,
    meta: { title: '素材管理' }
  },
  {
    path: '/publish-center',
    name: 'PublishCenter',
    component: PublishCenter,
    meta: { title: '发布中心' }
  },
  {
    path: '/about',
    name: 'About',
    component: About,
    meta: { title: '自媒体发布平台' }
  }
]

const router = createRouter({
  history: createWebHashHistory(),
  routes
})

export default router
