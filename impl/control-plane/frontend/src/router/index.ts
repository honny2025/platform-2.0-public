import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: () => import('@/views/Layout.vue'),
    children: [
      { path: '', redirect: '/dashboard' },
      { path: 'cluster', component: () => import('@/views/Cluster.vue'), meta: { title: '手机集群' } },
      { path: 'dashboard', name: 'Dashboard', component: () => import('@/views/Dashboard.vue'), meta: { title: '决策控制台' } },
      { path: 'targets', name: 'Targets', component: () => import('@/views/Targets.vue'), meta: { title: '评测目标' } },
      { path: 'models', name: 'Models', component: () => import('@/views/Models.vue'), meta: { title: '模型资产' } },
      { path: 'models/candidates', name: 'ModelCandidates', component: () => import('@/views/ModelCandidates.vue'), meta: { title: '每日新模型' } },
      { path: 'experiments/create', name: 'CreateExperiment', component: () => import('@/views/CreateExperiment.vue'), meta: { title: '发起跑分' } },
      { path: 'experiments', name: 'Experiments', component: () => import('@/views/Experiments.vue'), meta: { title: '任务队列' } },
      { path: 'experiments/:id', name: 'ExperimentDetail', component: () => import('@/views/ExperimentDetail.vue'), meta: { title: '实验详情' } },
      { path: 'comparison', name: 'Comparison', component: () => import('@/views/Comparison.vue'), meta: { title: '横向对比' } },
      { path: 'hardware', name: 'Hardware', component: () => import('@/views/Hardware.vue'), meta: { title: '硬件遥测' } },
      // 旧入口：单目标扁平配置页已被多目标模型取代，页面内重定向到「评测目标」
      { path: 'settings/remote', name: 'RemoteSettings', component: () => import('@/views/RemoteSettings.vue'), meta: { title: '评测目标' } },
    ],
  },
]

const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to, _from, next) => {
  if (to.meta.title) document.title = `${to.meta.title} · 融合工作台`
  next()
})

export default router
