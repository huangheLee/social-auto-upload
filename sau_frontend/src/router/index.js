import { createRouter, createWebHashHistory } from 'vue-router'
import Workspace from '../views/Workspace.vue'
import VideoPublish from '../views/VideoPublish.vue'
import AccountManagement from '../views/AccountManagement.vue'
import MaterialManagement from '../views/MaterialManagement.vue'
import PublishCenter from '../views/PublishCenter.vue'
import About from '../views/About.vue'

const routes = [
  { path: '/', redirect: '/accounts' },
  { path: '/accounts', name: 'Accounts', component: Workspace, props: { mode: 'accounts' } },
  { path: '/publish-video', name: 'PublishVideo', component: VideoPublish },
  { path: '/publish-note', name: 'PublishNote', component: () => import('../views/NotePublish.vue') },
  { path: '/collections', name: 'Collections', component: () => import('../views/CollectionManagement.vue') },
  { path: '/api-sync', name: 'ApiSync', component: () => import('../views/ApiSync.vue') },
  {
    path: '/account-management',
    name: 'AccountManagement',
    component: AccountManagement
  },
  {
    path: '/material-management',
    name: 'MaterialManagement',
    component: MaterialManagement
  },
  {
    path: '/publish-center',
    name: 'PublishCenter',
    component: PublishCenter
  },
  {
    path: '/about',
    name: 'About',
    component: About
  }
]

const router = createRouter({
  history: createWebHashHistory(),
  routes
})

export default router
