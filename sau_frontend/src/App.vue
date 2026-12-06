<template>
  <div id="app">
    <el-container>
      <el-aside :width="isCollapse ? '64px' : '200px'">
        <div class="sidebar">
          <div class="logo">
            <img v-show="isCollapse" src="/vite.svg" alt="Logo" class="logo-img">
            <h2 v-show="!isCollapse">自媒体发布平台</h2>
          </div>
          <el-menu
            :router="true"
            :default-active="activeMenu"
            :default-openeds="['content', 'account-maintenance', 'user']"
            :collapse="isCollapse"
            class="sidebar-menu"
            background-color="#001529"
            text-color="#fff"
            active-text-color="#409EFF"
          >
            <el-sub-menu v-if="accessReady && hasMenu(['/publish-video', '/publish-note', '/api-sync'])" index="content">
              <template #title>
                <el-icon><Files /></el-icon>
                <span>内容</span>
              </template>
              <el-menu-item v-if="canOpenWorkspaceMenu('/publish-video')" index="/publish-video">
                <el-icon><VideoCamera /></el-icon>
                <span>发布视频</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/publish-note')" index="/publish-note">
                <el-icon><Picture /></el-icon>
                <span>发布图文</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/publish-video/queue')" index="/publish-video/queue">
                <el-icon><Document /></el-icon>
                <span>任务队列</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/api-sync')" index="/api-sync">
                <el-icon><Connection /></el-icon>
                <span>接口对接</span>
              </el-menu-item>
            </el-sub-menu>
            <el-sub-menu v-if="accessReady && hasMenu(['/accounts', '/collections', '/author-declarations', '/platform-settings', '/publish-rules'])" index="account-maintenance">
              <template #title>
                <el-icon><Setting /></el-icon>
                <span>平台</span>
              </template>
              <el-menu-item v-if="canOpenWorkspaceMenu('/accounts')" index="/accounts">
                <el-icon><User /></el-icon>
                <span>账号集成</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/collections')" index="/collections">
                <el-icon><Folder /></el-icon>
                <span>内容合集</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/author-declarations')" index="/author-declarations">
                <el-icon><Document /></el-icon>
                <span>作者声明</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/platform-settings')" index="/platform-settings">
                <el-icon><Setting /></el-icon>
                <span>字段处理</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/publish-rules')" index="/publish-rules">
                <el-icon><Document /></el-icon>
                <span>命令行手册</span>
              </el-menu-item>
            </el-sub-menu>
            <el-sub-menu v-if="accessReady && hasMenu(['/users', '/groups'])" index="user">
              <template #title>
                <el-icon><UserFilled /></el-icon>
                <span>用户</span>
              </template>
              <el-menu-item v-if="canOpenWorkspaceMenu('/users')" index="/users">
                <el-icon><User /></el-icon>
                <span>用户管理</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/groups')" index="/groups">
                <el-icon><Folder /></el-icon>
                <span>分组管理</span>
              </el-menu-item>
              <el-menu-item v-if="canOpenWorkspaceMenu('/operations')" index="/operations">
                <el-icon><Setting /></el-icon>
                <span>运维管理</span>
              </el-menu-item>
            </el-sub-menu>
          </el-menu>
        </div>
      </el-aside>
      <el-container>
        <el-header>
          <div class="header-content">
            <div class="header-left">
              <el-icon class="toggle-sidebar" @click="toggleSidebar"><Fold /></el-icon>
              <h1 v-if="accessReady && canOpenWorkspaceMenu(route.path) && route.meta.title" class="page-title">{{ route.meta.title }}</h1>
            </div>
            <div class="header-right">
              <el-dropdown v-if="globalGroupLabel" trigger="click" @command="globalGroupId = $event">
                <button type="button" class="global-group-button" :title="globalGroupLabel"
                  :aria-label="`全局分组：${globalGroupLabel}`">
                  <span>{{ globalGroupLabel }}</span>
                  <el-icon><ArrowDown /></el-icon>
                </button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item v-for="group in globalGroups" :key="group.id" :command="group.id"
                      :disabled="globalGroupId === group.id">{{ group.name }}</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
              <form v-if="hasSession" action="/sign-out" method="post">
                <el-button native-type="submit" text>退出登录</el-button>
              </form>
            </div>
          </div>
        </el-header>
        <nav v-if="openTabs.length" class="workspace-tabs" aria-label="工作台标签页">
          <router-link v-for="tab in openTabs" :key="tab.path" :to="tab.path" class="workspace-tab">
            {{ tab.title }}
          </router-link>
        </nav>
        <el-main>
          <el-alert v-if="accessError" :title="accessError" type="error" :closable="false" show-icon />
          <el-empty v-if="accessReady && workspaceRole === 'member' && !workspaceMenus.length"
            description="尚未分配菜单权限，请联系管理员" />
          <router-view v-if="accessReady" v-slot="{ Component, route: currentRoute }">
            <KeepAlive>
              <component v-if="canOpenWorkspaceMenu(currentRoute.path)" :is="Component" :key="currentRoute.path" />
            </KeepAlive>
          </router-view>
        </el-main>
      </el-container>
    </el-container>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowDown, Connection, Document, Files, Fold, Folder, Picture, Setting, User, UserFilled, VideoCamera } from '@element-plus/icons-vue'
import { globalGroupId, globalGroups, setMemberDefaultGroup, updateGlobalGroups } from './stores/globalGroup'
import { canOpenWorkspaceMenu, workspaceMenus, workspaceRole } from './stores/workspaceAccess'

const route = useRoute()
const router = useRouter()
const openTabs = ref([])
const accessReady = ref(false)
const accessError = ref('')
const hasSession = ref(false)
const globalGroupLabel = computed(() => globalGroups.value.find(group => group.id === globalGroupId.value)?.name)

function hasMenu(paths) {
  return paths.some(canOpenWorkspaceMenu)
}

watch([() => route.path, accessReady], ([path, ready]) => {
  if (!ready) return
  if (!canOpenWorkspaceMenu(path)) {
    const firstMenu = workspaceRole.value === 'member' ? workspaceMenus.value[0] : '/accounts'
    if (firstMenu) router.replace(firstMenu)
    return
  }
  const title = route.meta.title
  if (title && !openTabs.value.some(tab => tab.path === path)) openTabs.value.push({ path, title })
})

onMounted(async () => {
  const base = import.meta.env.VITE_API_BASE_URL || ''
  try {
    const response = await fetch(base + '/web/access', { cache: 'no-store' })
    if (response.status === 401) {
      window.location.replace('/sign-in')
      return
    }
    if (!response.ok) throw new Error('无法读取工作台访问权限')
    hasSession.value = response.headers.get('X-SAU-Session') === 'active'
    workspaceRole.value = response.headers.get('X-SAU-Role') || 'local'
    if (workspaceRole.value === 'member') {
      workspaceMenus.value = JSON.parse(response.headers.get('X-SAU-Menus') || '[]')
      setMemberDefaultGroup(JSON.parse(response.headers.get('X-SAU-Default-Group') || 'null'))
    }
    accessReady.value = true
    const maintenance = await fetch(base + '/web/account-maintenance')
    if (maintenance.ok) {
      const { groups, accounts, allow_ungrouped } = await maintenance.json()
      updateGlobalGroups(groups, accounts, allow_ungrouped)
    }
  } catch {
    if (!accessReady.value) accessError.value = '无法读取工作台访问权限，请刷新页面重试'
  }
})

// 当前激活的菜单项
const activeMenu = computed(() => {
  return route.path
})

// 侧边栏折叠状态
const isCollapse = ref(window.innerWidth < 760)

// 切换侧边栏折叠状态
const toggleSidebar = () => {
  isCollapse.value = !isCollapse.value
}
</script>

<style lang="scss" scoped>
@use '@/styles/variables.scss' as *;

#app {
  min-height: 100vh;
}

.el-container {
  height: 100vh;
  min-width: 0;
}

.el-aside {
  background-color: #001529;
  color: #fff;
  height: 100vh;
  overflow: hidden;
  transition: width 0.3s;
  
  .sidebar {
    display: flex;
    flex-direction: column;
    height: 100%;
    
    .logo {
      height: 60px;
      padding: 0 16px;
      display: flex;
      align-items: center;
      background-color: #002140;
      overflow: hidden;
      
      .logo-img {
        width: 32px;
        height: 32px;
        margin-right: 12px;
      }
      
      h2 {
        color: #fff;
        font-size: 16px;
        font-weight: 600;
        white-space: nowrap;
        margin: 0;
      }
    }
    
    .sidebar-menu {
      border-right: none;
      flex: 1;
      
      .el-menu-item {
        display: flex;
        align-items: center;
        
        .el-icon {
          margin-right: 10px;
          font-size: 18px;
        }
      }
    }
  }
}

.el-header {
  background-color: #fff;
  box-shadow: 0 1px 4px rgba(0, 21, 41, 0.08);
  padding: 0;
  height: 60px;
  
  .header-content {
    display: flex;
    justify-content: space-between;
    align-items: center;
    height: 100%;
    padding: 0 16px;
    
    .header-left {
      display: flex;
      align-items: center;
      gap: 12px;
      min-width: 0;

      .page-title {
        margin: 0;
        font-size: 20px;
        font-weight: 650;
        color: $text-primary;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }

      .toggle-sidebar {
        flex: none;
        font-size: 20px;
        cursor: pointer;
        color: $text-regular;
        
        &:hover {
          color: $primary-color;
        }
      }
    }
    
    .header-right {
      display: flex;
      align-items: center;
      gap: 6px;
      flex: none;

      .global-group-button {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        max-width: clamp(92px, 20vw, 220px);
        padding: 5px 6px;
        border: 0;
        border-radius: 5px;
        background: transparent;
        color: $text-primary;
        font: inherit;
        font-size: 16px;
        font-weight: 600;
        white-space: nowrap;
        cursor: pointer;

        span { overflow: hidden; text-overflow: ellipsis; }
        .el-icon { flex: none; font-size: 13px; }
        &:hover { color: $primary-color; }
      }
      .user-dropdown {
        display: flex;
        align-items: center;
        cursor: pointer;
        
        .username {
          margin: 0 8px;
          color: $text-regular;
        }
        
        .el-icon {
          font-size: 12px;
          color: $text-secondary;
        }
      }
    }
  }
}


.workspace-tabs {
  display: flex;
  flex: none;
  gap: 6px;
  padding: 6px 16px 0;
  overflow-x: auto;
  border-bottom: 1px solid #dfe7ed;
  background: #fff;
}

.workspace-tab {
  flex: none;
  padding: 8px 12px;
  border: 1px solid transparent;
  border-radius: 6px 6px 0 0;
  color: $text-regular;
  font-size: 14px;
  text-decoration: none;
  white-space: nowrap;

  &:hover { background: #f2f6fc; }
  &[aria-current="page"] {
    border-color: #dfe7ed;
    background: $bg-color-page;
    color: $primary-color;
    font-weight: 600;
  }
}

.el-main {
  background-color: $bg-color-page;
  padding: 20px;
  overflow-y: auto;
}
</style>
