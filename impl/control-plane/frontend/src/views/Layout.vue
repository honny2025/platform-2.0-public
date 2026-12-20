<template>
  <el-container class="workspace-shell">
    <el-aside width="252px" class="workspace-sidebar">
      <router-link class="brand" to="/dashboard">
        <span class="brand-mark"><img src="/wq-bench-logo.svg" alt="WQ-Bench 标识" /></span>
        <span class="brand-copy"><strong>融合工作台</strong><small>模型评测 · 移动集群</small></span>
      </router-link>

      <div class="sidebar-caption">工作空间</div>
      <el-menu :default-active="activeMenu" router class="workspace-menu">
        <template v-for="group in navGroups" :key="group.label">
          <div class="menu-group-label">{{ group.label }}</div>
          <el-menu-item v-for="item in group.items" :key="item.path" :index="item.path">
            <el-icon><component :is="item.icon" /></el-icon>
            <span>{{ item.title }}</span>
          </el-menu-item>
        </template>
      </el-menu>

      <router-link class="sidebar-status" to="/targets">
        <span class="status-dot" :class="statusTone" />
        <span><strong>{{ statusTitle }}</strong><small>{{ statusDetail }}</small></span>
        <el-icon><ArrowRight /></el-icon>
      </router-link>
    </el-aside>

    <el-container class="workspace-content">
      <el-header class="workspace-header">
        <div class="header-heading">
          <el-button class="mobile-menu-button" text circle aria-label="打开导航" @click="mobileOpen = true">
            <el-icon :size="20"><Menu /></el-icon>
          </el-button>
          <div>
            <div class="header-eyebrow">INTEGRATED PLATFORM / 2.0</div>
            <h1>{{ pageTitle }}</h1>
          </div>
        </div>
        <div class="header-actions">
          <el-tag class="health-tag" :type="statusTone" effect="plain" round>{{ statusTitle }}</el-tag>
          <el-button class="header-icon-button" text aria-label="刷新当前页面" @click="refreshPage">
            <el-icon><Refresh /></el-icon><span>刷新</span>
          </el-button>
          <el-button class="docs-button" text @click="openDocs">
            <el-icon><Document /></el-icon><span>API 文档</span>
          </el-button>
          <el-button class="header-icon-button" text @click="openApiKey">
            <el-icon><Key /></el-icon><span>API Key</span>
            <el-tag v-if="!apiKeyConfigured" size="small" type="warning" effect="plain" class="apikey-tag">未配置</el-tag>
          </el-button>
          <el-button class="create-button" type="primary" @click="router.push('/experiments/create')">
            <el-icon><Plus /></el-icon><span>发起跑分</span>
          </el-button>
        </div>
      </el-header>

      <el-main class="workspace-main">
        <ApiKeyDialog />
        <div class="workspace-page">
          <router-view v-slot="{ Component }">
            <transition name="page-fade" mode="out-in">
              <component :is="Component" :key="`${route.fullPath}:${viewKey}`" />
            </transition>
          </router-view>
        </div>
      </el-main>
    </el-container>

    <el-drawer v-model="mobileOpen" direction="ltr" size="270px" :with-header="false" class="mobile-drawer">
      <router-link class="brand mobile-brand" to="/dashboard" @click="mobileOpen = false">
        <span class="brand-mark"><img src="/wq-bench-logo.svg" alt="WQ-Bench 标识" /></span>
        <span class="brand-copy"><strong>WQ-Bench</strong><small>推理性能评测平台</small></span>
      </router-link>
      <el-menu :default-active="activeMenu" router class="workspace-menu" @select="mobileOpen = false">
        <template v-for="group in navGroups" :key="group.label">
          <div class="menu-group-label">{{ group.label }}</div>
          <el-menu-item v-for="item in group.items" :key="item.path" :index="item.path">
            <el-icon><component :is="item.icon" /></el-icon>
            <span>{{ item.title }}</span>
          </el-menu-item>
        </template>
      </el-menu>
    </el-drawer>
  </el-container>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { DataAnalysis, Box, Plus, List, TrendCharts, Cpu, Refresh, Document, Connection, Menu, ArrowRight, Key } from '@element-plus/icons-vue'
import { api } from '@/api/client'
import ApiKeyDialog from '@/components/ApiKeyDialog.vue'
import { apiKeyConfigured, authDialogVisible } from '@/api/auth'

const route = useRoute()
const router = useRouter()
const mobileOpen = ref(false)
const viewKey = ref(0)
const checks = ref<{ ready: boolean; checks: Record<string, boolean> } | null>(null)
let healthTimer: number | undefined

const navGroups: { label: string; items: { path: string; title: string; icon: Component }[] }[] = [
  { label: '总览', items: [{ path: '/dashboard', title: '决策控制台', icon: DataAnalysis }] },
  { label: '评测流程', items: [
    { path: '/models', title: '模型资产', icon: Box },
    { path: '/models/candidates', title: '每日新模型', icon: Box },
    { path: '/experiments/create', title: '发起跑分', icon: Plus },
    { path: '/experiments', title: '任务队列', icon: List },
    { path: '/comparison', title: '横向对比', icon: TrendCharts },
  ] },
  { label: '手机集群', items: [
    { path: '/cluster', title: '节点与服务', icon: Connection },
  ] },
  { label: '运行环境', items: [
    { path: '/targets', title: '评测目标', icon: Connection },
    { path: '/hardware', title: '硬件遥测', icon: Cpu },
  ] },
]

const activeMenu = computed(() => route.path.startsWith('/experiments/') && route.path !== '/experiments/create' ? '/experiments' : route.path)
const pageTitle = computed(() => String(route.meta.title || '决策控制台'))
const statusTone = computed<'success' | 'warning' | 'danger' | 'info'>(() => {
  if (!checks.value) return 'info'
  if (!checks.value.ready) return 'danger'
  return checks.value.checks.worker ? 'success' : 'warning'
})
const statusTitle = computed(() => {
  if (!checks.value) return '检查平台状态'
  if (!checks.value.ready) return '任务队列不可用'
  return checks.value.checks.worker ? '任务队列就绪' : 'Worker 暂未响应'
})
const statusDetail = computed(() => checks.value?.ready ? '目标连通性请在评测目标页测试' : '检查数据库与 Redis')

async function fetchStatus() {
  try {
    const response = await api.get('/system/status', { silent: true })
    checks.value = response.data
  } catch {
    checks.value = null
  }
}

function refreshPage() {
  viewKey.value += 1
  fetchStatus()
}

function openDocs() {
  // 控制面后端已迁移到 8010（契约第 1 节）
  window.open('http://localhost:8010/api/v1/docs', '_blank', 'noopener')
}

function openApiKey() {
  authDialogVisible.value = true
}

onMounted(() => {
  fetchStatus()
  healthTimer = window.setInterval(fetchStatus, 30000)
})
onUnmounted(() => {
  if (healthTimer !== undefined) window.clearInterval(healthTimer)
})
</script>

<style scoped lang="scss">
.workspace-shell { min-height: 100vh; background: var(--bg-dark); }
.workspace-sidebar {
  position: sticky; top: 0; height: 100vh; display: flex; flex-direction: column;
  background: #0b1220; border-right: 1px solid var(--border-color);
}
.brand {
  display: flex; align-items: center; gap: 12px; padding: 27px 22px 24px;
  color: inherit; text-decoration: none;
}
.brand-mark {
  width: 40px; height: 40px; display: grid; place-items: center; flex: none;
  border-radius: 12px; background: #101e31;
  border: 1px solid rgba(69, 174, 229, .18);
}
.brand-mark img { display: block; width: 37px; height: 37px; object-fit: contain; }
.brand-copy { display: flex; flex-direction: column; line-height: 1.3; }
.brand-copy strong { color: #f8fafc; font-size: 17px; letter-spacing: -.025em; }
.brand-copy small { margin-top: 4px; color: #8291a7; font-size: 11px; }
.sidebar-caption { padding: 0 23px 12px; color: #536781; font-size: 10px; font-weight: 800; letter-spacing: .16em; }
.workspace-menu { flex: 1; overflow-y: auto; border-right: 0; background: transparent; padding: 0 10px; }
.menu-group-label { padding: 20px 13px 7px; color: #70839d; font-size: 11px; font-weight: 700; letter-spacing: .07em; }
.workspace-menu :deep(.el-menu-item) {
  height: 43px; line-height: 43px; margin: 2px 0; border-radius: 9px; color: #9cacc1;
  transition: color .18s, background .18s;
}
.workspace-menu :deep(.el-menu-item:hover) { background: #17263b; color: #f6fbff; }
.workspace-menu :deep(.el-menu-item.is-active) {
  background: linear-gradient(90deg, rgba(22, 189, 203, .19), rgba(39, 95, 176, .08));
  color: #67e4ea; font-weight: 700;
}
.workspace-menu :deep(.el-menu-item.is-active::before) {
  content: ''; position: absolute; left: 0; top: 10px; bottom: 10px; width: 3px;
  border-radius: 3px; background: #32d4df;
}
.sidebar-status {
  display: flex; align-items: center; gap: 10px; margin: 12px; padding: 14px 12px;
  border: 1px solid var(--border-color); border-radius: 12px; background: #111d30;
  color: inherit; text-decoration: none;
}
.sidebar-status span:nth-child(2) { display: flex; flex: 1; flex-direction: column; min-width: 0; }
.sidebar-status strong { color: #dbe8f5; font-size: 12px; }
.sidebar-status small { margin-top: 3px; color: #8193aa; font-size: 10px; }
.sidebar-status .el-icon { color: #7d91a9; }
.status-dot { width: 9px; height: 9px; flex: none; border-radius: 50%; background: #8193aa; }
.status-dot.success { background: #2fd49a; box-shadow: 0 0 0 4px rgba(47, 212, 154, .1); }
.status-dot.warning { background: #f1b65e; }
.status-dot.danger { background: #f26b75; }
.workspace-content { min-width: 0; background: var(--bg-dark); }
.workspace-header {
  position: sticky; top: 0; z-index: 20; display: flex; justify-content: space-between; align-items: center;
  height: 72px; padding: 0 30px; border-bottom: 1px solid var(--border-color);
  background: rgba(12, 19, 32, .93); backdrop-filter: blur(16px);
}
.header-heading { display: flex; align-items: center; gap: 10px; min-width: 0; }
.header-eyebrow { color: #6b829d; font-size: 10px; font-weight: 800; letter-spacing: .13em; }
.header-heading h1 { margin: 2px 0 0; color: #f1f7fb; font-size: 19px; line-height: 1.15; font-weight: 740; }
.header-actions { display: flex; align-items: center; gap: 9px; }
.apikey-tag { margin-left: 6px; }
.header-actions .el-button { margin-left: 0; }
.health-tag { margin-right: 4px; }
.create-button { padding: 0 16px; border-radius: 9px; font-weight: 700; }
.mobile-menu-button { display: none; color: #c9d6e5; }
.workspace-main { padding: 28px 30px 48px; overflow: visible; }
.workspace-page { width: 100%; max-width: 1580px; margin: 0 auto; }
.page-fade-enter-active, .page-fade-leave-active { transition: opacity .16s ease; }
.page-fade-enter-from, .page-fade-leave-to { opacity: 0; }
.mobile-brand { padding: 22px 18px; }
:deep(.mobile-drawer .el-drawer__body) { padding: 0; background: #0b1220; }

@media (max-width: 1080px) {
  .workspace-sidebar { display: none; }
  .mobile-menu-button { display: inline-flex; }
  .workspace-header { padding: 0 20px; }
  .workspace-main { padding: 22px 20px 40px; }
}
@media (max-width: 690px) {
  .workspace-header { height: 64px; padding: 0 14px; }
  .workspace-main { padding: 16px 14px 32px; }
  .header-eyebrow, .health-tag, .docs-button, .header-icon-button span, .create-button span { display: none; }
  .header-heading h1 { font-size: 17px; }
  .create-button { width: 34px; padding: 0; }
}
</style>
