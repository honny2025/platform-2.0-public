<template>
  <div class="comparison-page">
    <el-card shadow="never" class="header-card">
      <div class="header-content">
        <div>
          <h2>横向对比 & Pareto 决策矩阵</h2>
          <p class="subtitle">选择 2 个或以上跑分完成的实验，自动推演系统瓶颈与 Pareto 最优推荐</p>
        </div>
        <el-button
          type="primary"
          size="large"
          :disabled="selectedIds.length < 2"
          :loading="analyzing"
          @click="runAnalysis"
        >
          <el-icon><TrendCharts /></el-icon>
          生成对比报告
        </el-button>
      </div>
    </el-card>

    <!-- 实验选择列表 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <div class="card-head">
          <span class="head-title">步骤 1：勾选要对比的跑分实验（至少 2 个）</span>
          <span class="head-sub">请选择使用相同 Prompt、输入输出长度、并发梯度及测算轮数的真实跑分实验</span>
        </div>
      </template>

      <el-table
        v-loading="loading"
        :data="experiments"
        @selection-change="onSelectionChange"
        stripe
        style="width: 100%"
      >
        <el-table-column type="selection" width="55" />
        <el-table-column prop="id" label="实验 ID" width="220" show-overflow-tooltip />
        <el-table-column prop="name" label="实验配置" min-width="200" show-overflow-tooltip />
        <el-table-column label="模型" width="160" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tag size="small" type="info">{{ row.task_json?.model_name || '-' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="引擎" width="100">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.task_json?.engine || '-' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusTag(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="完成时间" width="180">
          <template #default="{ row }">{{ formatTime(row.finished_at || row.created_at) }}</template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 分析结果图表与表格展示 -->
    <template v-if="comparisonRows.length > 0">
      <!-- 性能对比 ECharts 图表 -->
      <el-row :gutter="16" class="mt-20">
        <el-col :span="12">
          <el-card shadow="never" class="chart-card">
            <template #header><span class="head-title">并发 - 吞吐趋势 (Throughput vs Concurrency)</span></template>
            <div ref="throughputChartRef" class="echart-box"></div>
          </el-card>
        </el-col>
        <el-col :span="12">
          <el-card shadow="never" class="chart-card">
            <template #header><span class="head-title">并发 - TTFT P95 首Token延迟 (ms)</span></template>
            <div ref="latencyChartRef" class="echart-box"></div>
          </el-card>
        </el-col>
      </el-row>

      <el-row :gutter="16" class="mt-20">
        <el-col :span="12">
          <el-card shadow="never" class="chart-card">
            <template #header><span class="head-title">并发 - 峰值显存占用 VRAM (GB)</span></template>
            <div ref="vramChartRef" class="echart-box"></div>
          </el-card>
        </el-col>
        <el-col :span="12">
          <el-card shadow="never" class="chart-card">
            <template #header><span class="head-title">Pareto 效率前沿 (Throughput vs TTFT Latency)</span></template>
            <div ref="paretoChartRef" class="echart-box"></div>
          </el-card>
        </el-col>
      </el-row>

      <!-- 同口径数据对比表格 -->
      <el-card shadow="never" class="block-card mt-20">
        <template #header>
          <div class="card-head between">
            <span class="head-title">步骤 2：全量指标横向对比明细</span>
            <el-button size="small" @click="exportCSV" :loading="exporting">
              <el-icon><Download /></el-icon> 导出 CSV 报表
            </el-button>
          </div>
        </template>

        <el-table :data="comparisonRows" border stripe style="width: 100%" size="small">
          <el-table-column prop="experiment_name" label="实验配置" min-width="180" show-overflow-tooltip />
          <el-table-column prop="scenario" label="测试场景" min-width="160" show-overflow-tooltip />
          <el-table-column prop="concurrency" label="并发" width="70" align="center" />
          <el-table-column label="吞吐(tokens/s)" width="130" align="right">
            <template #default="{ row }">
              <b>{{ (row.throughput_tokens_s ?? 0).toFixed(2) }}</b>
            </template>
          </el-table-column>
          <el-table-column label="QPS" width="90" align="right">
            <template #default="{ row }">{{ (row.qps ?? 0).toFixed(2) }}</template>
          </el-table-column>
          <el-table-column label="TTFT P95(ms)" width="120" align="right">
            <template #default="{ row }">{{ (row.ttft_p95_ms ?? 0).toFixed(2) }}</template>
          </el-table-column>
          <el-table-column label="TPOT P95(ms)" width="120" align="right">
            <template #default="{ row }">{{ (row.tpot_p95_ms ?? 0).toFixed(2) }}</template>
          </el-table-column>
          <el-table-column label="E2E P95(ms)" width="120" align="right">
            <template #default="{ row }">{{ (row.e2e_p95_ms ?? 0).toFixed(2) }}</template>
          </el-table-column>
          <el-table-column label="显存 VRAM(GB)" width="110" align="right">
            <template #default="{ row }">{{ (row.vram_gb ?? 0).toFixed(2) }}</template>
          </el-table-column>
          <el-table-column label="GPU利用率(%)" width="110" align="right">
            <template #default="{ row }">{{ (row.gpu_util_pct ?? 0).toFixed(1) }}</template>
          </el-table-column>
          <el-table-column label="功耗(W)" width="90" align="right">
            <template #default="{ row }">{{ (row.power_w ?? 0).toFixed(1) }}</template>
          </el-table-column>
        </el-table>
      </el-card>

      <!-- Pareto 推荐与场景部署建议 -->
      <el-card shadow="never" class="block-card mt-20" v-if="recommendationMap">
        <template #header>
          <span class="head-title">步骤 3：系统智能化部署决策推荐</span>
        </template>

        <el-row :gutter="16">
          <el-col :span="6" v-for="(rec, key) in recommendationMap" :key="key">
            <div class="rec-card">
              <div class="rec-badge">{{ recTitle(String(key)) }}</div>
              <div class="rec-exp">{{ rec.experiment || rec.name || '-' }}</div>
              <div class="rec-val">{{ rec.metric_value ?? 0 }} <small>{{ rec.metric_unit || '' }}</small></div>
              <div class="rec-desc">{{ rec.scenario || '' }}</div>
            </div>
          </el-col>
        </el-row>
      </el-card>
    </template>

    <div v-else-if="!loading" class="empty-holder">
      <el-empty description="在上方勾选至少 2 个完成状态的跑分实验，然后点击「生成对比报告」" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { ElMessage } from 'element-plus'
import { TrendCharts, Download } from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import { api } from '@/api/client'
import { hydrateExperimentResults, type ExperimentSummary } from '@/api/experiments'

const loading = ref(false)
const analyzing = ref(false)
const exporting = ref(false)

const experiments = ref<any[]>([])
const selectedIds = ref<string[]>([])
const analyzedIds = ref<string[]>([])
const comparisonRows = ref<any[]>([])
const paretoFrontier = ref<any[]>([])
const recommendationMap = ref<Record<string, any> | null>(null)

// ECharts DOM refs
const throughputChartRef = ref<HTMLDivElement | null>(null)
const latencyChartRef = ref<HTMLDivElement | null>(null)
const vramChartRef = ref<HTMLDivElement | null>(null)
const paretoChartRef = ref<HTMLDivElement | null>(null)

let throughputChart: echarts.ECharts | null = null
let latencyChart: echarts.ECharts | null = null
let vramChart: echarts.ECharts | null = null
let paretoChart: echarts.ECharts | null = null

onMounted(fetchExperiments)
onBeforeUnmount(disposeCharts)

function disposeCharts() {
  throughputChart?.dispose()
  latencyChart?.dispose()
  vramChart?.dispose()
  paretoChart?.dispose()
  throughputChart = null
  latencyChart = null
  vramChart = null
  paretoChart = null
}

function clearAnalysis() {
  disposeCharts()
  comparisonRows.value = []
  paretoFrontier.value = []
  recommendationMap.value = null
  analyzedIds.value = []
}

async function fetchExperiments() {
  loading.value = true
  try {
    const r = await api.get('/experiments', { params: { page_size: 50, status: 'Done' } })
    const items = (r.data.items ?? []) as ExperimentSummary[]
    // 列表瘦身（契约 3.6）后不再返回 result_json，这里补齐详情才能判断是否为真实跑分
    await hydrateExperimentResults(items)
    experiments.value = items.filter((exp: any) =>
      exp.result_json && exp.result_json.result_source !== 'simulation' &&
      !String(exp.result_json.hardware?.gpu_model ?? '').startsWith('Simulation')
    )
  } catch (e) {
    ElMessage.error('加载可对比实验失败')
  } finally {
    loading.value = false
  }
}

function onSelectionChange(rows: any[]) {
  const nextIds = rows.map((r) => r.id)
  if (nextIds.join(',') !== selectedIds.value.join(',')) clearAnalysis()
  selectedIds.value = nextIds
}

async function runAnalysis() {
  if (selectedIds.value.length < 2) {
    ElMessage.warning('请至少选择 2 个实验')
    return
  }

  analyzing.value = true
  const ids = selectedIds.value.join(',')
  clearAnalysis()

  try {
    const [cmpRes, parRes, recRes] = await Promise.all([
      api.get('/analysis/compare', { params: { experiment_ids: ids } }),
      api.get('/analysis/pareto', { params: { experiment_ids: ids } }),
      api.get('/analysis/recommendations', { params: { experiment_ids: ids } }),
    ])
    if (ids !== selectedIds.value.join(',')) return

    comparisonRows.value = cmpRes.data.comparison_data ?? []
    paretoFrontier.value = parRes.data.pareto_front ?? []
    recommendationMap.value = recRes.data.recommendations ?? null
    analyzedIds.value = [...selectedIds.value]

    await nextTick()
    renderAllCharts()
    ElMessage.success('已完成多维跑分对比与 Pareto 推演')
  } catch (e) {
    console.error('Analysis error:', e)
    // API interceptor displays the server's specific validation message.
  } finally {
    analyzing.value = false
  }
}

function renderAllCharts() {
  if (!comparisonRows.value.length) return

  // 按实验分组数据
  const grouped: Record<string, any[]> = {}
  comparisonRows.value.forEach((r) => {
    const name = r.experiment_name || r.experiment_id
    if (!grouped[name]) grouped[name] = []
    grouped[name].push(r)
  })

  // 1. 吞吐折线图
  if (throughputChartRef.value) {
    if (!throughputChart) throughputChart = echarts.init(throughputChartRef.value, 'dark')
    const series = Object.keys(grouped).map((name) => ({
      name,
      type: 'line',
      smooth: true,
      data: grouped[name].map((item) => [item.concurrency ?? 1, item.throughput_tokens_s ?? 0]),
      lineStyle: { width: 3 }
    }))
    throughputChart.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis' },
      legend: { textStyle: { color: '#94a3b8' } },
      xAxis: { type: 'value', name: '并发梯度', splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      yAxis: { type: 'value', name: 'Tokens/s', splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      series
    }, true)
  }

  // 2. 延迟折线图 (TTFT P95)
  if (latencyChartRef.value) {
    if (!latencyChart) latencyChart = echarts.init(latencyChartRef.value, 'dark')
    const series = Object.keys(grouped).map((name) => ({
      name,
      type: 'line',
      smooth: true,
      data: grouped[name].map((item) => [item.concurrency ?? 1, item.ttft_p95_ms ?? 0]),
      lineStyle: { width: 3 }
    }))
    latencyChart.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis' },
      legend: { textStyle: { color: '#94a3b8' } },
      xAxis: { type: 'value', name: '并发梯度', splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      yAxis: { type: 'value', name: 'ms', splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      series
    }, true)
  }

  // 3. 显存折线图 (VRAM)
  if (vramChartRef.value) {
    if (!vramChart) vramChart = echarts.init(vramChartRef.value, 'dark')
    const series = Object.keys(grouped).map((name) => ({
      name,
      type: 'line',
      smooth: true,
      data: grouped[name].map((item) => [item.concurrency ?? 1, item.vram_gb ?? 0]),
      lineStyle: { width: 3 }
    }))
    vramChart.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis' },
      legend: { textStyle: { color: '#94a3b8' } },
      xAxis: { type: 'value', name: '并发梯度', splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      yAxis: { type: 'value', name: 'GB', splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      series
    }, true)
  }

  // 4. Pareto 前沿散点图 (Throughput vs TTFT Latency)
  if (paretoChartRef.value) {
    if (!paretoChart) paretoChart = echarts.init(paretoChartRef.value, 'dark')
    const allScatter = comparisonRows.value.map((r) => [
      r.throughput_tokens_s ?? 0,
      r.ttft_p95_ms ?? 0,
      r.experiment_name || r.experiment_id
    ])
    const paretoScatter = paretoFrontier.value.map((r) => [
      r.throughput_tokens_s ?? 0,
      r.ttft_p95_ms ?? 0,
      r.experiment_name || r.experiment_id
    ])

    paretoChart.setOption({
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'item',
        formatter: (p: any) => `${p.data[2]}<br/>吞吐: ${p.data[0]} tokens/s<br/>TTFT P95: ${p.data[1]} ms`
      },
      legend: { textStyle: { color: '#94a3b8' } },
      xAxis: { type: 'value', name: '吞吐 (Tokens/s)', splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      yAxis: { type: 'value', name: 'TTFT (ms)', inverse: true, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } } },
      series: [
        { name: '测试样本点', type: 'scatter', symbolSize: 10, itemStyle: { color: '#64748b' }, data: allScatter },
        { name: 'Pareto 效率前沿', type: 'scatter', symbolSize: 16, itemStyle: { color: '#06b6d4' }, data: paretoScatter }
      ]
    }, true)
  }
}

async function exportCSV() {
  if (!analyzedIds.value.length) return
  exporting.value = true
  try {
    const r = await api.get('/analysis/export/csv', {
      params: { experiment_ids: analyzedIds.value.join(',') },
      responseType: 'blob',
    })
    const url = URL.createObjectURL(new Blob([r.data]))
    const a = document.createElement('a')
    a.href = url
    a.download = `wqbench_comparison_${Date.now()}.csv`
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success('已导出 CSV 报表')
  } catch (e) {
    ElMessage.error('导出 CSV 失败')
  } finally {
    exporting.value = false
  }
}

const statusTag = (s: string): 'success' | 'warning' | 'danger' | 'info' =>
  ({ Done: 'success', Running: 'warning', Failed: 'danger', Pending: 'info' }[s] as any || 'info')

const formatTime = (t: string) => (t ? new Date(t).toLocaleString('zh-CN') : '-')

function recTitle(key: string) {
  const map: Record<string, string> = {
    max_throughput: '🚀 最高吞吐推荐',
    low_latency: '⚡ 最低首字延迟推荐',
    memory_efficient: '💾 最低显存占用推荐',
    best_efficiency: '💎 最佳性价比/效率推荐'
  }
  return map[key] || key
}
</script>

<style scoped lang="scss">
.comparison-page {
  padding: 0;
  
  .header-card {
    margin-bottom: 20px;
    .header-content {
      display: flex;
      justify-content: space-between;
      align-items: center;
      h2 { margin: 0; font-size: 22px; font-weight: 800; color: #f8fafc; }
      .subtitle { margin: 4px 0 0; color: var(--text-muted); font-size: 13px; }
    }
  }

  .block-card {
    margin-bottom: 20px;
    .card-head {
      display: flex;
      align-items: baseline;
      gap: 12px;
      &.between { justify-content: space-between; align-items: center; }
      .head-title { font-size: 15px; font-weight: 700; color: #f8fafc; }
      .head-sub { font-size: 12px; color: var(--text-muted); }
    }
  }

  .chart-card {
    .head-title { font-size: 14px; font-weight: 700; color: #f8fafc; }
    .echart-box { height: 280px; width: 100%; }
  }

  .rec-card {
    background: linear-gradient(135deg, rgba(30, 41, 59, 0.8), rgba(15, 23, 42, 0.9));
    border: 1px solid var(--border-color);
    border-radius: 12px;
    padding: 16px;
    height: 100%;
    
    .rec-badge {
      font-size: 13px;
      font-weight: 700;
      color: var(--accent-cyan);
      margin-bottom: 10px;
    }
    .rec-exp {
      font-size: 14px;
      font-weight: 700;
      color: #f8fafc;
      margin-bottom: 6px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .rec-val {
      font-size: 22px;
      font-weight: 800;
      color: var(--accent-emerald);
      margin-bottom: 6px;
      small { font-size: 12px; font-weight: 400; color: var(--text-muted); }
    }
    .rec-desc {
      font-size: 11px;
      color: var(--text-muted);
    }
  }

  .empty-holder {
    padding: 60px 0;
  }

  .mt-20 { margin-top: 20px; }
}
</style>
