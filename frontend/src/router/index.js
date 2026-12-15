import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth.js'
import AppShell from '../components/AppShell.vue'

const allRoles = ['admin', 'reviewer', 'user']
const adminOnly = ['admin']
const reviewRoles = ['admin', 'reviewer']

const router = createRouter({
  history: createWebHistory(),
  scrollBehavior: () => ({ top: 0 }),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/LoginView.vue'),
      meta: { public: true, title: '登录' }
    },
    {
      path: '/register',
      name: 'register',
      component: () => import('../views/RegisterView.vue'),
      meta: { public: true, title: '注册' }
    },
    {
      path: '/',
      component: AppShell,
      meta: { requiresAuth: true },
      children: [
        { path: '', redirect: { name: 'dashboard' } },
        { path: 'dashboard', name: 'dashboard', component: () => import('../views/DashboardView.vue'), meta: { roles: allRoles, title: '总览' } },
        { path: 'tasks', name: 'tasks', component: () => import('../views/TasksView.vue'), meta: { roles: allRoles, title: '任务档案' } },
        { path: 'tasks/:taskId', name: 'task-detail', component: () => import('../views/TaskDetailView.vue'), meta: { roles: allRoles, title: '任务详情' } },
        { path: 'review', name: 'review-queue', component: () => import('../views/ReviewQueueView.vue'), meta: { roles: reviewRoles, title: '复核队列' } },
        { path: 'review/:taskId', name: 'review-workspace', component: () => import('../views/ReviewWorkspaceView.vue'), meta: { roles: reviewRoles, title: '复核工作台' } },
        { path: 'intake-drafts', name: 'intake-drafts', component: () => import('../views/IntakeDraftsView.vue'), meta: { roles: reviewRoles, title: '待入库草稿' } },
        { path: 'patterns', name: 'patterns', component: () => import('../views/PatternsView.vue'), meta: { roles: reviewRoles, title: '图案与别名' } },
        { path: 'search', name: 'pattern-search', component: () => import('../views/PatternSearchView.vue'), meta: { roles: allRoles, title: '属性检索' } },
        { path: 'samples', name: 'samples', component: () => import('../views/SamplesView.vue'), meta: { roles: adminOnly, title: '样本治理' } },
        { path: 'imports', name: 'imports', component: () => import('../views/ImportsView.vue'), meta: { roles: adminOnly, title: '样本导入' } },
        { path: 'models', name: 'models', component: () => import('../views/ModelsView.vue'), meta: { roles: adminOnly, title: '模型版本' } },
        { path: 'configs', name: 'configs', component: () => import('../views/ConfigsView.vue'), meta: { roles: adminOnly, title: '配置版本' } },
        { path: 'users', name: 'users', component: () => import('../views/UsersView.vue'), meta: { roles: adminOnly, title: '用户与角色' } },
        { path: 'audit', name: 'audit', component: () => import('../views/AuditView.vue'), meta: { roles: adminOnly, title: '审计查询' } },
        { path: 'monitoring', name: 'monitoring', component: () => import('../views/MonitoringView.vue'), meta: { roles: adminOnly, title: '运行监控' } },
        { path: 'exports', name: 'exports', component: () => import('../views/ExportsView.vue'), meta: { roles: allRoles, title: '导出中心' } },
        { path: 'settings', name: 'settings', component: () => import('../views/SettingsView.vue'), meta: { roles: allRoles, title: '账号安全' } },
        { path: 'forbidden', name: 'forbidden', component: () => import('../views/ForbiddenView.vue'), meta: { roles: allRoles, title: '无权访问' } }
      ]
    },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('../views/NotFoundView.vue'), meta: { public: true, title: '页面不存在' } }
  ]
})

router.beforeEach(async to => {
  const auth = useAuthStore()
  if (!auth.ready) await auth.initialize()
  if (to.meta.public) {
    if ((to.name === 'login' || to.name === 'register') && auth.user) return { name: 'dashboard' }
    return true
  }
  if (to.matched.some(record => record.meta.requiresAuth) && !auth.user) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  const roles = to.meta.roles
  if (roles && !auth.hasRole(roles)) return { name: 'forbidden' }
  return true
})

router.afterEach(to => {
  document.title = `${to.meta.title ?? '工作区'} · 闽南花砖档案`
})

export default router