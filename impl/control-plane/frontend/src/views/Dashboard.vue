<template>
  <div class="dashboard-page">
    <el-alert
      v-if="systemStatus && !systemStatus.ready"
      type="error"
      :closable="false"
      show-icon
      class="mt-24"
      title="平台任务队列未就绪"
      :description="systemIssue"
    />
    <el-alert
      v-else-if="systemStatus?.checks.worker === false"
      type="warning"
      :closable="false"
      show-icon
      class="mt-24"
      title="Celery worker 暂未响应"
      description="可能正在执行跑分；若队列长时间没有进展，请检查 worker 进程。"
    />
    <!-- Hero 标语面板 -->
    <div class="hero-banner">
      <div class="hero-text">
        <span class="hero-kicker">WQ-BENCH · GPU BENCHMARK WORKSPACE</span>
        <h1>推理性能决策中枢</h1>
        <p>从模型登记到真实跑分，再到报告与同口径对比，在这里完成整条评测流程。</p>
      </div>
      <div class="hero-actions">
        <el-button type="primary" size="large" @click="$router.push('/experiments/create')">
          <el-icon><Plus /></el-icon> 发起跑分矩阵
        </el-button>
      </div>
    </div>

    <div class="workflow-strip" aria-label="评测流程快捷入口">
      <router-link to="/models" class="flow-step"><span>01</span><strong>登记模型</strong><small>核对 legacy 已加载模型</small></router-link>
      <router-link to="/experiments/create" class="flow-step"><span>02</span><strong>配置跑分</strong><small>选择并发与场景</small></router-link>
      <router-link to="/experiments" class="flow-step"><span>03</span><strong>查看队列</strong><small>跟踪任务与日志</small></router-link>
      <router-link to="/comparison" class="flow-step"><span>04</span><strong>分析结果</strong><small>同口径对比与导出</small></router-link>
    </div>

    <el-card v-if="activeExperiment" shadow="never" class="active-task-card">
      <div class="active-task-main">
        <span class="active-pulse" />
        <div><span class="active-kicker">当前任务 · {{ activeExperiment.status === 'Running' ? '正在跑分' : '等待调度' }}</span><strong>{{ activeExperiment.name }}</strong></div>
      </div>
      <div class="active-progress"><el-progress :percentage="activeExperiment.progress ?? 0" :stroke-width="7" /><small>{{ activeExperiment.progress_message || '等待任务更新' }}</small></div>
      <el-button type="primary" plain @click="$router.push('/experiments')">查看任务</el-button>
    </el-card>

    <!-- 统计卡片阵列 -->
    <el-row :gutter="16" class="stat-grid">
      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-box cyan">
          <div class="stat-body">
            <span class="stat-number">{{ stats.models || 0 }}</span>
            <span class="stat-name">台账模型</span>
          </div>
          <el-icon class="stat-bg-icon"><Box /></el-icon>
        </el-card>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-box blue">
          <div class="stat-body">
            <span class="stat-number">{{ stats.experiments || 0 }}</span>
            <span class="stat-name">累计评测矩阵</span>
          </div>
          <el-icon class="stat-bg-icon"><DataAnalysis /></el-icon>
        </el-card>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-box amber">
          <div class="stat-body">
            <span class="stat-number">{{ stats.running || 0 }}</span>
            <span class="stat-name">运行中任务</span>
          </div>
          <el-icon class="stat-bg-icon"><Loading /></el-icon>
        </el-card>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
        <el-card shadow="never" class="stat-box emerald">
          <div class="stat-body">
            <span class="stat-number">{{ stats.succeeded || 0 }}</span>
            <span class="stat-name">已结束任务成功率 ({{ successRate }}%)</span>
          </div>
          <el-icon class="stat-bg-icon"><CircleCheck /></el-icon>
        </el-card>
      </el-col>
    </el-row>

    <!-- 实时硬件遥测大屏卡片 -->
    <el-card shadow="never" class="panel-card mt-24">
      <template #header>
        <div class="panel-header">
          <div class="header-title">
            <el-icon color="#06b6d4"><Cpu /></el-icon>
            <span>平台所在主机遥测（legacy 跑分硬件数据见实验报告）</span>
          </div>
          <el-button size="small" @click="fetchHardware" :loading="hwLoading">
            <el-icon><Refresh /></el-icon> 刷新硬件
          </el-button>
        </div>
      </template>

      <div v-if="hardware">
        <div v-if="hardware.gpu.gpu_count > 0" class="gpu-table-container">
          <el-table :data="hardware.gpu.gpus" stripe style="width: 100%">
            <el-table-column prop="index" label="Card #" width="90" />
            <el-table-column prop="name" label="GPU 型号" min-width="220" />
            <el-table-column label="GPU 算力利用率" width="200">
              <template #default="{ row }">
                <el-progress :percentage="row.util_pct" :color="progressColor(row.util_pct)" />
              </template>
            </el-table-column>
            <el-table-column label="显存 VRAM" width="220">
              <template #default="{ row }">
                <div class="vram-info">
                  <span>{{ row.vram_used_gb.toFixed(2) }} / {{ row.vram_total_gb.toFixed(2) }} GB</span>
                  <el-progress :percentage="Math.round((row.vram_used_gb/row.vram_total_gb)*100)" :show-text="false" :color="progressColor((row.vram_used_gb/row.vram_total_gb)*100)" />
                </div>
              </template>
            </el-table-column>
            <el-table-column label="功耗 Power" width="130">
              <template #default="{ row }">
                <code>{{ row.power_w.toFixed(1) }} W</code>
              </template>
            </el-table-column>
            <el-table-column label="温度 Temp" width="110">
              <template #default="{ row }">
                <el-tag :type="tempTag(row.temp_c)">{{ row.temp_c.toFixed(0) }}°C</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-else class="system-fallback">
          <el-alert type="info" :closable="false" show-icon title="独立服务器节点未检测到 GPU 物理驱动 (nvidia-smi)">
            <p>生产集群开启真实的评测引擎命令后，硬件监控模块将从标准输出协议中提取真实的物理采样时序。不伪造虚拟负载。</p>
          </el-alert>
        </div>

        <el-row :gutter="24" class="host-metrics mt-16">
          <el-col :xs="24" :md="12">
            <div class="host-box">
              <div class="box-label">Host CPU Utilization</div>
              <div class="box-flex">
                <span class="box-num">{{ hardware.cpu.util_pct.toFixed(1) }}%</span>
                <span class="box-sub">{{ hardware.cpu.cores }} Logical Cores</span>
              </div>
              <el-progress :percentage="hardware.cpu.util_pct" :color="progressColor(hardware.cpu.util_pct)" :stroke-width="8" />
            </div>
          </el-col>
          <el-col :xs="24" :md="12">
            <div class="host-box">
              <div class="box-label">Host System Memory (RAM)</div>
              <div class="box-flex">
                <span class="box-num">{{ hardware.memory.used_gb.toFixed(2) }} GB</span>
                <span class="box-sub">Total {{ hardware.memory.total_gb.toFixed(2) }} GB ({{ hardware.memory.util_pct.toFixed(1) }}%)</span>
              </div>
              <el-progress :percentage="hardware.memory.util_pct" :color="progressColor(hardware.memory.util_pct)" :stroke-width="8" />
            </div>
          </el-col>
        </el-row>
      </div>
    </el-card>

    <!-- 图表 + 列表 联合展示区 -->
    <el-row :gutter="24" class="mt-24">
      <el-col :xs="24" :xl="14">
        <el-card shadow="never" class="panel-card">
          <template #header>
            <div class="panel-header">
              <div class="header-title">
                <el-icon color="#3b82f6"><TrendCharts /></el-icon>
                <span>最近实验吞吐趋势 (System Throughput)</span>
              </div>
            </div>
          </template>
          <div v-if="hasThroughputData" ref="chartRef" class="echarts-container"></div>
          <el-empty v-else description="暂无真实跑分吞吐数据" />
        </el-card>
      </el-col>

      <el-col :xs="24" :xl="10">
        <el-card shadow="never" class="panel-card">
          <template #header>
            <div class="panel-header">
              <div class="header-title">
                <el-icon color="#10b981"><List /></el-icon>
                <span>最近测试记录</span>
              </div>
              <el-button size="small" link @click="$router.push('/experiments')">查看全部</el-button>
            </div>
          </template>

          <el-table :data="recentExperiments" stripe style="width: 100%">
            <el-table-column prop="id" label="实验 ID" width="180" show-overflow-tooltip />
            <el-table-column prop="name" label="配置" min-width="120" show-overflow-tooltip />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag :type="statusTag(row.status)" size="small">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="80">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="$router.push(`/experiments/${row.id}`)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue'
import {
  Box,
  DataAnalysis,
  Loading,
  CircleCheck,
  Cpu,
  Refresh,
  TrendCharts,
  List,
  Plus
} from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import { hardwareApi, type HardwareStatus } from '@/api/hardware'
import { experimentApi, hydrateExperimentResults } from '@/api/experiments'
import { modelApi } from '@/api/models'
import { api } from '@/api/client'

const stats = ref({ models: 0, experiments: 0, running: 0, succeeded: 0, failed: 0 })
const successRate = computed(() => {
  const finished = stats.value.succeeded + stats.value.failed
  return finished ? Math.round((stats.value.succeeded / finished) * 100) : 0
})

const hardware = ref<HardwareStatus | null>(null)
const systemStatus = ref<{ ready: boolean; checks: Record<string, boolean> } | null>(null)
const systemIssue = computed(() => {
  const missing = Object.entries(systemStatus.value?.checks || {}).filter(([name, ok]) => name !== 'worker' && !ok).map(([name]) => ({
    database: '数据库', redis: 'Redis',
  }[name] || name))
  return `不可用组件：${missing.join('、')}。请检查服务后再提交跑分。`
})
const hwLoading = ref(false)
const recentExperiments = ref<any[]>([])
const activeExperiment = computed(() => recentExperiments.value.find(e => e.status === 'Running' || e.status === 'Pending'))
const hasThroughputData = computed(() => recentExperiments.value.some(e =>
  e.status === 'Done' && e.result_json?.result_source !== 'simulation' &&
  !String(e.result_json?.hardware?.gpu_model ?? '').startsWith('Simulation') &&
  e.result_json?.scenarios_results?.some((s: any) => s.benchmarks?.length)
))

const chartRef = ref<HTMLDivElement | null>(null)
let chartInstance: echarts.ECharts | null = null
let hardwareTimer: number | undefined
let systemTimer: number | undefined
let experimentTimer: number | undefined

const fetchSystemStatus = async () => {
  try {
    const response = await api.get('/system/status', { silent: true })
    systemStatus.value = response.data
  } catch {
    systemStatus.value = null
  }
}

const loadStats = async () => {
  try {
    const [mRes, eRes] = await Promise.all([modelApi.stats(), experimentApi.stats()])
    stats.value.models = mRes.data.total
    stats.value.experiments = eRes.data.total
    stats.value.running = eRes.data.by_status?.Running || 0
    stats.value.succeeded = eRes.data.by_status?.Done || 0
    stats.value.failed = eRes.data.by_status?.Failed || 0
  } catch (e) {
    console.error('Stats error:', e)
  }
}

const fetchHardware = async () => {
  hwLoading.value = true
  try {
    const r = await hardwareApi.getStatus()
    hardware.value = r.data
  } catch (e) {
    console.error('Hardware error:', e)
  } finally {
    hwLoading.value = false
  }
}

const loadRecentExperiments = async () => {
  try {
    const r = await experimentApi.list({ page: 1, page_size: 6 })
    recentExperiments.value = r.data.items
    // 列表瘦身（契约 3.6）后不再返回 result_json，需要吞吐曲线的实验在此补齐详情
    await hydrateExperimentResults(recentExperiments.value)
    renderChart()
  } catch (e) {
    console.error('Experiments error:', e)
  }
}

const renderChart = async () => {
  await nextTick()
  if (!chartRef.value) return
  if (!chartInstance) {
    chartInstance = echarts.init(chartRef.value, 'dark')
  }

  // 提取已完成实验中的真实吞吐数据
  const doneExps = recentExperiments.value.filter(e => e.status === 'Done' && e.result_json &&
    e.result_json.result_source !== 'simulation' &&
    !String(e.result_json.hardware?.gpu_model ?? '').startsWith('Simulation'))
  const series: any[] = []

  doneExps.slice(0, 4).forEach((exp) => {
    const scenario = exp.result_json?.scenarios_results?.[0]
    if (scenario) {
      const data = scenario.benchmarks.map((b: any) => [b.concurrency, b.system_throughput_tokens_s])
      series.push({
        name: exp.name || exp.id,
        type: 'line',
        smooth: true,
        data: data,
        lineStyle: { width: 3 }
      })
    }
  })

  const option: echarts.EChartsOption = {
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis' },
    legend: { textStyle: { color: '#94a3b8' }, top: 0 },
    grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
    xAxis: {
      type: 'value',
      name: '并发数',
      axisLine: { lineStyle: { color: '#334155' } },
      splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } }
    },
    yAxis: {
      type: 'value',
      name: 'Tokens/s',
      axisLine: { lineStyle: { color: '#334155' } },
      splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } }
    },
    series
  }

  chartInstance.setOption(option)
}

const progressColor = (v: number) => v > 85 ? '#f43f5e' : v > 65 ? '#f59e0b' : '#10b981'
const tempTag = (t: number) => t > 78 ? 'danger' : t > 65 ? 'warning' : 'success'
const statusTag = (s: string): 'success' | 'warning' | 'danger' | 'info' =>
  ({ Done: 'success', Running: 'warning', Failed: 'danger', Pending: 'info' }[s] as any || 'info')

onMounted(() => {
  loadStats()
  fetchHardware()
  fetchSystemStatus()
  loadRecentExperiments()
  hardwareTimer = window.setInterval(fetchHardware, 5000)
  systemTimer = window.setInterval(fetchSystemStatus, 30000)
  experimentTimer = window.setInterval(() => { loadStats(); loadRecentExperiments() }, 12000)
})

onUnmounted(() => {
  if (hardwareTimer !== undefined) window.clearInterval(hardwareTimer)
  if (systemTimer !== undefined) window.clearInterval(systemTimer)
  if (experimentTimer !== undefined) window.clearInterval(experimentTimer)
  chartInstance?.dispose()
  chartInstance = null
})
</script>

<style scoped lang="scss">
.dashboard-page {
  .hero-banner {
    background: radial-gradient(circle at 78% 12%, rgba(32, 183, 205, .19), transparent 34%), linear-gradient(135deg, #14283b, #101a2c 72%);
    border: 1px solid var(--border-color);
    border-radius: 18px;
    padding: 34px 36px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;

    .hero-kicker { display: block; margin-bottom: 10px; color: #62d6de; font-size: 10px; font-weight: 800; letter-spacing: .16em; }
    
    h1 {
      margin: 0;
      font-size: clamp(25px, 3vw, 35px);
      font-weight: 800;
      color: #f8fafc;
    }
    p {
      margin: 10px 0 0;
      color: var(--text-muted);
      font-size: 14px;
    }
  }

  .workflow-strip {
    display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 16px;
    .flow-step {
      display: grid; grid-template-columns: 30px 1fr; column-gap: 9px; align-items: center;
      min-width: 0; padding: 13px 14px; border: 1px solid var(--border-color); border-radius: 12px;
      background: #111d2d; color: inherit; text-decoration: none;
      transition: border-color .18s, transform .18s, background .18s;
      &:hover { border-color: rgba(57, 205, 218, .5); background: #17293e; transform: translateY(-2px); }
      span { grid-row: 1 / 3; color: var(--accent-cyan); font-size: 13px; font-weight: 800; }
      strong { overflow: hidden; color: #edf5fb; font-size: 13px; white-space: nowrap; text-overflow: ellipsis; }
      small { overflow: hidden; color: var(--text-muted); font-size: 11px; white-space: nowrap; text-overflow: ellipsis; }
    }
  }

  .active-task-card {
    margin-bottom: 16px; border-color: rgba(57, 205, 218, .32);
    :deep(.el-card__body) { display: flex; align-items: center; gap: 20px; padding: 16px 20px; }
    .active-task-main { display: flex; align-items: center; gap: 11px; flex: 1; min-width: 0; }
    .active-task-main > div { display: flex; flex-direction: column; min-width: 0; }
    .active-task-main strong { overflow: hidden; color: #eef7fb; font-size: 14px; white-space: nowrap; text-overflow: ellipsis; }
    .active-kicker { margin-bottom: 3px; color: var(--accent-cyan); font-size: 11px; font-weight: 700; }
    .active-pulse { width: 9px; height: 9px; flex: none; border-radius: 50%; background: var(--accent-cyan); box-shadow: 0 0 0 5px rgba(57, 205, 218, .1); }
    .active-progress { flex: 1; min-width: 180px; }
    .active-progress small { display: block; overflow: hidden; margin-top: 3px; color: var(--text-muted); font-size: 11px; white-space: nowrap; text-overflow: ellipsis; }
  }

  .stat-grid {
    .stat-box {
      position: relative;
      overflow: hidden;
      
      .stat-body {
        position: relative;
        z-index: 2;
      }
      
      .stat-number {
        display: block;
        font-size: 36px;
        font-weight: 800;
        line-height: 1;
        margin-bottom: 6px;
      }
      
      .stat-name {
        font-size: 13px;
        color: var(--text-muted);
      }
      
      .stat-bg-icon {
        position: absolute;
        right: -10px;
        bottom: -10px;
        font-size: 80px;
        opacity: 0.06;
        z-index: 1;
      }

      &.cyan .stat-number { color: var(--accent-cyan); }
      &.blue .stat-number { color: var(--accent-blue); }
      &.amber .stat-number { color: var(--accent-amber); }
      &.emerald .stat-number { color: var(--accent-emerald); }
    }
  }

  .panel-card {
    .panel-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      
      .header-title {
        display: flex;
        align-items: center;
        gap: 8px;
        font-weight: 700;
        font-size: 15px;
      }
    }
  }

  .vram-info {
    font-size: 12px;
    span { display: block; margin-bottom: 4px; }
  }

  .host-metrics {
    .host-box {
      background-color: var(--bg-surface);
      border-radius: 10px;
      padding: 16px;
      
      .box-label {
        font-size: 12px;
        color: var(--text-muted);
        margin-bottom: 6px;
      }
      .box-flex {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        margin-bottom: 8px;
      }
      .box-num {
        font-size: 22px;
        font-weight: 700;
        color: #f8fafc;
      }
      .box-sub {
        font-size: 12px;
        color: var(--text-muted);
      }
    }
  }

  .echarts-container {
    height: 320px;
    width: 100%;
  }

  @media (max-width: 860px) {
    .workflow-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .active-task-card :deep(.el-card__body) { flex-wrap: wrap; }
    .active-task-card .active-progress { order: 3; flex-basis: 100%; }
  }
  @media (max-width: 550px) {
    .hero-banner { flex-direction: column; align-items: flex-start; gap: 18px; padding: 24px; }
    .workflow-strip { gap: 7px; }
    .workflow-strip .flow-step { padding: 10px; grid-template-columns: 23px 1fr; }
    .workflow-strip .flow-step small { display: none; }
    .active-task-card .active-task-main { flex-basis: 100%; }
  }
}
</style>
