<template>
  <div class="detail-page">
    <el-page-header @back="backToQueue" class="header-nav">
      <template #content>
        <div class="nav-content">
          <span class="nav-title">实验跑分报告明细</span>
          <el-tag v-if="exp" :type="statusTag(exp.status)" size="small" effect="dark">
            {{ exp.status }}
          </el-tag>
          <div class="nav-actions">
            <el-button size="small" :loading="exporting === 'json'" @click="exportResult('json')">
              <el-icon><Download /></el-icon> 导出 JSON
            </el-button>
            <el-button size="small" :loading="exporting === 'csv'" @click="exportResult('csv')">
              <el-icon><Download /></el-icon> 导出 CSV
            </el-button>
            <el-button
              size="small"
              type="danger"
              plain
              :disabled="exp?.status !== 'Running'"
              :loading="cancelling"
              @click="cancelExperiment"
            >
              <el-icon><CircleClose /></el-icon> 取消实验
            </el-button>
          </div>
        </div>
      </template>
    </el-page-header>

    <div v-loading="loading">
      <template v-if="exp">
        <!-- 基本信息卡片 -->
        <el-card shadow="never" class="info-card mt-16">
          <template #header><span class="card-title">基本信息与元数据</span></template>
          <el-descriptions :column="2" border>
            <el-descriptions-item label="实验 ID"><code>{{ exp.id }}</code></el-descriptions-item>
            <el-descriptions-item label="实验名称">{{ exp.name || '-' }}</el-descriptions-item>
            <el-descriptions-item label="目标模型">{{ task?.model_name || '-' }}</el-descriptions-item>
            <el-descriptions-item label="结果来源">
              {{ result?.result_source === 'simulation' || result?.hardware?.gpu_model?.includes('Simulation') ? '模拟数据' : result?.result_source === 'remote_gpu' ? 'legacy 真实 GPU' : '历史结果（来源未标记）' }}
            </el-descriptions-item>
            <el-descriptions-item label="推理后端后端">{{ task?.engine || '-' }}</el-descriptions-item>
            <el-descriptions-item label="任务类型">{{ task?.task_type || '-' }}</el-descriptions-item>
            <el-descriptions-item label="精度/量化">{{ task?.quantization || 'none' }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ formatTime(exp.created_at) }}</el-descriptions-item>
            <el-descriptions-item label="完成时间">{{ formatTime(exp.finished_at) }}</el-descriptions-item>
            <el-descriptions-item label="持续耗时">{{ exp.duration_seconds != null ? formatDuration(exp.duration_seconds) : '-' }}</el-descriptions-item>
            <el-descriptions-item label="调度进度">{{ exp.progress ?? 0 }}% - {{ exp.progress_message || '完成' }}</el-descriptions-item>
          </el-descriptions>
        </el-card>

        <!-- 任务配置快照卡片 -->
        <el-card shadow="never" class="info-card mt-16">
          <template #header><span class="card-title">测试矩阵与 Sweeps 配置</span></template>
          <el-descriptions :column="2" border>
            <el-descriptions-item label="显存预分配比例 (VRAM Utilization)">
              {{ ((task?.server?.gpu_memory_utilization ?? 0.9) * 100).toFixed(0) }}%
            </el-descriptions-item>
            <el-descriptions-item label="最大上下文长度 (Max Model Len)">
              {{ task?.server?.max_model_len ?? 4096 }}
            </el-descriptions-item>
            <el-descriptions-item label="张量并行数 (Tensor Parallel)">
              {{ task?.server?.tensor_parallel_size ?? 1 }}
            </el-descriptions-item>
            <el-descriptions-item label="并发梯度矩阵 (Concurrency)">
              {{ (task?.concurrency_gradients ?? []).join(', ') || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="Batch Size">
              {{ task?.batch_size ?? 1 }}
            </el-descriptions-item>
            <el-descriptions-item label="重复测算轮数">
              {{ task?.repeat_count ?? 1 }}
            </el-descriptions-item>
            <el-descriptions-item label="Warmup 预热轮数">
              {{ task?.warmup_count ?? 1 }}
            </el-descriptions-item>
            <el-descriptions-item label="场景数量">
              {{ (task?.workload_scenarios ?? []).length }}
            </el-descriptions-item>
          </el-descriptions>
        </el-card>

        <!-- 硬件与框架快照卡片 -->
        <el-card shadow="never" class="info-card mt-16" v-if="result">
          <template #header><span class="card-title">物理环境与软件栈快照</span></template>
          <el-descriptions :column="2" border>
            <el-descriptions-item label="GPU 型号">
              {{ result.hardware?.gpu_model || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="GPU 数量">
              {{ result.hardware?.gpu_count ?? '-' }} 张
            </el-descriptions-item>
            <el-descriptions-item label="总显存">
              {{ (result.hardware?.total_vram_gb ?? 0).toFixed(1) }} GB
            </el-descriptions-item>
            <el-descriptions-item label="NVIDIA 驱动版本">
              {{ result.hardware?.nvidia_driver_version || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="操作系统 OS">
              {{ result.platform?.os || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="Python 版本">
              {{ result.platform?.python_version || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="CUDA Runtime">
              {{ result.software_frameworks?.cuda_runtime_version || '-' }}
            </el-descriptions-item>
            <el-descriptions-item label="PyTorch 版本">
              {{ result.software_frameworks?.torch_version || '-' }}
            </el-descriptions-item>
          </el-descriptions>
        </el-card>

        <!-- 性能分位数与指标展示卡片 -->
        <el-card shadow="never" class="info-card mt-16" v-if="scenarios.length > 0">
          <template #header>
            <div class="card-head-flex">
              <span class="card-title">性能跑分测量数据 (Benchmarking Results)</span>
            </div>
          </template>

          <el-tabs v-model="activeTab" type="border-card">
            <el-tab-pane
              v-for="(sc, i) in scenarios"
              :key="i"
              :label="sc.scenario_name"
              :name="String(i)"
            >
              <p v-if="sc.actual_prompt_text_tokens != null" class="metric-note">
                输入正文 {{ sc.actual_prompt_text_tokens }} tokens；每个并发点重复 {{ task?.repeat_count ?? 1 }} 轮，表格显示逐轮指标中位数。
              </p>
              <!-- ECharts 动态折线图 -->
              <div class="chart-wrapper mb-16">
                <div :ref="el => setChartRef(i, el)" class="chart-box"></div>
              </div>

              <!-- 硬件指标曲线：hardware_metrics 允许为 null，此处保留断点而非补 0 -->
              <div class="chart-wrapper mb-16">
                <div :ref="el => setHwChartRef(i, el)" class="chart-box hw-chart-box"></div>
              </div>

              <!-- 明细数据表格 -->
              <el-table :data="sc.benchmarks ?? []" border stripe size="small" style="width: 100%">
                <el-table-column prop="concurrency" label="并发数" width="75" align="center" />
                <el-table-column label="状态" width="85" align="center">
                  <template #default="{ row }">
                    <el-tag :type="row.status === 'success' ? 'success' : 'danger'" size="small">
                      {{ row.status === 'success' ? '成功' : '失败' }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="吞吐(tokens/s)" width="130" align="right">
                  <template #default="{ row }">
                    <b>{{ (row.system_throughput_tokens_s ?? 0).toFixed(2) }}</b>
                  </template>
                </el-table-column>
                <el-table-column label="QPS" width="90" align="right">
                  <template #default="{ row }">{{ (row.requests_per_second ?? 0).toFixed(2) }}</template>
                </el-table-column>
                <el-table-column label="TTFT P95(ms)" width="125" align="right">
                  <template #default="{ row }">{{ (row.latency_metrics?.prefill_ttft_p95_ms ?? 0).toFixed(2) }}</template>
                </el-table-column>
                <el-table-column label="TPOT P95(ms)" width="125" align="right">
                  <template #default="{ row }">{{ (row.latency_metrics?.decode_tpot_p95_ms ?? 0).toFixed(2) }}</template>
                </el-table-column>
                <el-table-column label="E2E P95(ms)" width="125" align="right">
                  <template #default="{ row }">{{ (row.latency_metrics?.e2e_latency_p95_ms ?? 0).toFixed(2) }}</template>
                </el-table-column>
                <el-table-column label="峰值显存(GB)" width="115" align="right">
                  <template #default="{ row }">{{ fmtMetric(row.hardware_metrics?.peak_vram_gb, 2) }}</template>
                </el-table-column>
                <el-table-column label="GPU利用率(%)" width="115" align="right">
                  <template #default="{ row }">{{ fmtMetric(row.hardware_metrics?.avg_gpu_util_pct, 1) }}</template>
                </el-table-column>
                <el-table-column label="功耗(W)" width="95" align="right">
                  <template #default="{ row }">{{ fmtMetric(row.hardware_metrics?.avg_gpu_power_w, 1) }}</template>
                </el-table-column>
              </el-table>
            </el-tab-pane>
          </el-tabs>
        </el-card>

        <!-- 终端日志 -->
        <el-card shadow="never" class="info-card mt-16" v-if="exp.log_text">
          <template #header><span class="card-title">Console Output Terminal</span></template>
          <div class="terminal-box">
            <pre>{{ exp.log_text }}</pre>
          </div>
        </el-card>

        <!-- 错误信息 -->
        <el-card shadow="never" class="info-card mt-16" v-if="exp.error">
          <template #header><span class="card-title">错误堆栈 Traceback</span></template>
          <el-alert type="error" :closable="false">
            <pre class="err-text">{{ exp.error }}</pre>
          </el-alert>
        </el-card>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { CircleClose, Download } from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import { api } from '@/api/client'
import { experimentApi } from '@/api/experiments'

const route = useRoute()
const router = useRouter()
const loading = ref(false)
const exp = ref<any>(null)
const activeTab = ref('0')

const chartDomMap = ref<Record<number, HTMLDivElement>>({})
const hwChartDomMap = ref<Record<number, HTMLDivElement>>({})
const chartInstances: Record<number, echarts.ECharts> = {}
const hwChartInstances: Record<number, echarts.ECharts> = {}
const exporting = ref<'json' | 'csv' | null>(null)
const cancelling = ref(false)

const task = computed(() => exp.value?.task_json ?? null)
const result = computed(() => exp.value?.result_json ?? null)
const scenarios = computed(() => result.value?.scenarios_results ?? [])

// 实验详情可能由收藏、刷新或新标签页直接打开；此时浏览器历史不一定有队列页。
// 固定回到调度队列，确保用户始终能继续创建或查看其他任务。
const backToQueue = () => router.push('/experiments')

const loadExperiment = async () => {
  loading.value = true
  try {
    const r = await api.get(`/experiments/${route.params.id}`)
    exp.value = r.data
    await nextTick()
    renderCharts()
  } catch (e) {
    ElMessage.error('获取实验详情失败')
  } finally {
    loading.value = false
  }
}

onMounted(loadExperiment)

function setChartRef(index: number, el: any) {
  if (el) chartDomMap.value[index] = el
}

function setHwChartRef(index: number, el: any) {
  if (el) hwChartDomMap.value[index] = el
}

/**
 * 契约 3.3/3.4：hardware_metrics 允许为 null。
 * 这里保持 null（ECharts 会画成断点），不要用 0 冒充缺失值。
 */
function numberOrNull(value: any): number | null {
  if (value === null || value === undefined || value === '') return null
  const num = Number(value)
  return Number.isNaN(num) ? null : num
}

/** 表格里的指标格式化：null 显示为 '-'，不补 0。 */
function fmtMetric(value: any, digits = 2): string {
  const num = numberOrNull(value)
  return num === null ? '-' : num.toFixed(digits)
}

function renderCharts() {
  scenarios.value.forEach((sc: any, index: number) => {
    const dom = chartDomMap.value[index]
    const benchmarks = sc.benchmarks || []
    const xData = benchmarks.map((b: any) => b.concurrency)

    if (dom) {
      if (!chartInstances[index]) {
        chartInstances[index] = echarts.init(dom, 'dark')
      }

      const yThroughput = benchmarks.map((b: any) => numberOrNull(b.system_throughput_tokens_s))
      const yLatency = benchmarks.map((b: any) => numberOrNull(b.latency_metrics?.prefill_ttft_p95_ms))

      chartInstances[index].setOption({
        backgroundColor: 'transparent',
        tooltip: { trigger: 'axis' },
        legend: { textStyle: { color: '#94a3b8' } },
        grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
        xAxis: { type: 'category', data: xData, name: '并发数', axisLine: { lineStyle: { color: '#334155' } } },
        yAxis: [
          { type: 'value', name: 'Tokens/s', axisLine: { lineStyle: { color: '#06b6d4' } } },
          { type: 'value', name: 'TTFT P95 (ms)', axisLine: { lineStyle: { color: '#f59e0b' } } }
        ],
        series: [
          { name: '吞吐 (Tokens/s)', type: 'line', smooth: true, connectNulls: false, data: yThroughput, lineStyle: { color: '#06b6d4', width: 3 } },
          { name: 'TTFT P95 (ms)', type: 'line', yAxisIndex: 1, smooth: true, connectNulls: false, data: yLatency, lineStyle: { color: '#f59e0b', width: 3 } }
        ]
      }, true)
    }

    // 硬件指标曲线：缺测点保留断点
    const hwDom = hwChartDomMap.value[index]
    if (hwDom) {
      if (!hwChartInstances[index]) {
        hwChartInstances[index] = echarts.init(hwDom, 'dark')
      }

      hwChartInstances[index].setOption({
        backgroundColor: 'transparent',
        tooltip: { trigger: 'axis' },
        legend: { textStyle: { color: '#94a3b8' } },
        grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
        xAxis: { type: 'category', data: xData, name: '并发数', axisLine: { lineStyle: { color: '#334155' } } },
        yAxis: [
          { type: 'value', name: '显存 GB', axisLine: { lineStyle: { color: '#10b981' } } },
          { type: 'value', name: 'GPU 利用率 %', axisLine: { lineStyle: { color: '#f59e0b' } } },
          { type: 'value', name: '功耗 W', axisLine: { lineStyle: { color: '#f43f5e' } } }
        ],
        series: [
          { name: '峰值显存 (GB)', type: 'line', smooth: true, connectNulls: false, data: benchmarks.map((b: any) => numberOrNull(b.hardware_metrics?.peak_vram_gb)), lineStyle: { color: '#10b981', width: 2 } },
          { name: 'GPU 利用率 (%)', type: 'line', yAxisIndex: 1, smooth: true, connectNulls: false, data: benchmarks.map((b: any) => numberOrNull(b.hardware_metrics?.avg_gpu_util_pct)), lineStyle: { color: '#f59e0b', width: 2 } },
          { name: '功耗 (W)', type: 'line', yAxisIndex: 2, smooth: true, connectNulls: false, data: benchmarks.map((b: any) => numberOrNull(b.hardware_metrics?.avg_gpu_power_w)), lineStyle: { color: '#f43f5e', width: 2 } }
        ]
      }, true)
    }
  })
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

/** 后端导出接口不可用时的浏览器端 CSV 兜底。 */
function buildCsv(experiment: any): string {
  const header = [
    'scenario_name', 'concurrency', 'status', 'system_throughput_tokens_s',
    'requests_per_second', 'ttft_p95_ms', 'tpot_p95_ms', 'e2e_p95_ms',
    'peak_vram_gb', 'avg_gpu_util_pct', 'avg_gpu_power_w',
  ]
  const rows: string[][] = [header]
  const list = experiment?.result_json?.scenarios_results || []
  list.forEach((sc: any) => {
    ;(sc.benchmarks || []).forEach((b: any) => {
      rows.push([
        sc.scenario_name ?? '',
        b.concurrency ?? '',
        b.status ?? '',
        b.system_throughput_tokens_s ?? '',
        b.requests_per_second ?? '',
        b.latency_metrics?.prefill_ttft_p95_ms ?? '',
        b.latency_metrics?.decode_tpot_p95_ms ?? '',
        b.latency_metrics?.e2e_latency_p95_ms ?? '',
        b.hardware_metrics?.peak_vram_gb ?? '',
        b.hardware_metrics?.avg_gpu_util_pct ?? '',
        b.hardware_metrics?.avg_gpu_power_w ?? '',
      ])
    })
  })
  return rows
    .map((row) => row.map((cell) => {
      const value = String(cell)
      return /[",\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value
    }).join(','))
    .join('\n')
}

/** 导出实验结果（契约 3.6：GET /experiments/{id}/export?format=json|csv）。 */
async function exportResult(format: 'json' | 'csv') {
  if (!exp.value) return
  exporting.value = format
  try {
    const { blob, filename } = await api.download(experimentApi.exportUrl(exp.value.id, format), { silent: true })
    downloadBlob(blob, filename || `${exp.value.id}_result.${format}`)
    ElMessage.success(`已导出 ${format.toUpperCase()} 文件`)
  } catch (error: any) {
    const status = error?.response?.status
    if (status === 404) {
      const blob = format === 'json'
        ? new Blob([JSON.stringify(exp.value, null, 2)], { type: 'application/json' })
        : new Blob(['\uFEFF' + buildCsv(exp.value)], { type: 'text/csv;charset=utf-8' })
      downloadBlob(blob, `${exp.value.id}_result.${format}`)
      ElMessage.warning('后端导出接口尚未就绪，已改用浏览器端生成导出文件')
    }
  } finally {
    exporting.value = null
  }
}

/** 取消运行中的实验（契约 3.6：Celery revoke + 驱动 teardown）。 */
async function cancelExperiment() {
  if (!exp.value) return
  try {
    await ElMessageBox.confirm(
      '确认取消这个正在运行的实验？集群侧的租约会被释放，已下发的服务会按目标策略停止。',
      '取消实验',
      { type: 'warning', confirmButtonText: '确认取消', cancelButtonText: '返回' }
    )
  } catch {
    return
  }
  cancelling.value = true
  try {
    await experimentApi.cancel(exp.value.id)
    ElMessage.success('已请求取消实验')
    await loadExperiment()
  } catch (error) {
    console.error('Failed to cancel experiment:', error)
  } finally {
    cancelling.value = false
  }
}

const statusTag = (s: string): 'success' | 'warning' | 'danger' | 'info' =>
  ({ Done: 'success', Running: 'warning', Failed: 'danger', Pending: 'info', Cancelled: 'info' }[s] as any || 'info')

const formatTime = (t: string) => (t ? new Date(t).toLocaleString('zh-CN') : '-')
const formatDuration = (sec: number) => {
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  return m > 0 ? `${m}分 ${s}秒` : `${s}秒`
}
</script>

<style scoped lang="scss">
.detail-page {
  padding: 0;
  .metric-note { color: var(--text-muted); font-size: 12px; }
  
  .header-nav {
    margin-bottom: 16px;
    .nav-content {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      .nav-title { font-size: 18px; font-weight: 800; color: #f8fafc; }
      .nav-actions { display: flex; align-items: center; gap: 8px; margin-left: 8px; }
    }
  }

  .info-card {
    .card-title { font-size: 15px; font-weight: 700; color: #f8fafc; }
    .card-head-flex { display: flex; justify-content: space-between; align-items: center; }
  }

  code {
    padding: 2px 6px;
    background-color: var(--bg-surface);
    border-radius: 4px;
    font-family: 'Fira Code', monospace;
    font-size: 12px;
    color: var(--accent-cyan);
  }

  .chart-wrapper {
    background-color: rgba(255, 255, 255, 0.02);
    border-radius: 8px;
    padding: 12px;
    .chart-box { height: 300px; width: 100%; }
  }

  .terminal-box {
    background-color: #050811;
    border-radius: 8px;
    padding: 16px;
    max-height: 400px;
    overflow-y: auto;
    
    pre {
      margin: 0;
      font-family: 'Fira Code', monospace;
      font-size: 12px;
      color: #38bdf8;
      white-space: pre-wrap;
    }
  }

  .err-text {
    margin: 0;
    font-family: 'Fira Code', monospace;
    font-size: 12px;
    white-space: pre-wrap;
  }

  .mt-16 { margin-top: 16px; }
  .mb-16 { margin-bottom: 16px; }
}
</style>
