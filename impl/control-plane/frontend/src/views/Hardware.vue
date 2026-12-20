<template>
  <div class="hardware-page">
    <el-card shadow="never" class="header-card">
      <div class="header-content">
        <div>
          <h2>硬件监控</h2>
          <p class="subtitle">实时监控 GPU、CPU、内存状态</p>
        </div>
        <div class="actions">
          <el-switch v-model="autoRefresh" active-text="自动刷新" @change="toggleAutoRefresh" />
          <el-button :loading="loading" @click="fetchStatus">
            <el-icon><Refresh /></el-icon>
            刷新
          </el-button>
        </div>
      </div>
    </el-card>

    <div class="status-grid">
      <!-- CPU -->
      <el-card shadow="never" class="status-card">
        <template #header>
          <div class="card-head">
            <el-icon color="#38bdf8"><Cpu /></el-icon>
            <span>CPU</span>
          </div>
        </template>
        <template v-if="status">
          <div class="metric-main">
            <span class="metric-value">{{ (status.cpu?.util_pct ?? 0).toFixed(1) }}%</span>
            <span class="metric-label">使用率</span>
          </div>
          <div class="detail-row">
            <span>核心数</span>
            <b>{{ status.cpu?.cores ?? '-' }}</b>
          </div>
          <div class="detail-row">
            <span>频率</span>
            <b>{{ status.cpu?.freq_mhz ? (status.cpu.freq_mhz / 1000).toFixed(2) + ' GHz' : '-' }}</b>
          </div>
          <el-progress
            :percentage="status.cpu?.util_pct ?? 0"
            :color="progressColor(status.cpu?.util_pct ?? 0)"
            :stroke-width="8"
          />
        </template>
      </el-card>

      <!-- 内存 -->
      <el-card shadow="never" class="status-card">
        <template #header>
          <div class="card-head">
            <el-icon color="#10b981"><Coin /></el-icon>
            <span>内存</span>
          </div>
        </template>
        <template v-if="status">
          <div class="metric-main">
            <span class="metric-value">{{ (status.memory?.used_gb ?? 0).toFixed(1) }} GB</span>
            <span class="metric-label">已用 / {{ (status.memory?.total_gb ?? 0).toFixed(1) }} GB</span>
          </div>
          <div class="detail-row">
            <span>使用率</span>
            <b>{{ (status.memory?.util_pct ?? 0).toFixed(1) }}%</b>
          </div>
          <div class="detail-row">
            <span>可用</span>
            <b>{{ ((status.memory?.total_gb ?? 0) - (status.memory?.used_gb ?? 0)).toFixed(1) }} GB</b>
          </div>
          <el-progress
            :percentage="status.memory?.util_pct ?? 0"
            :color="progressColor(status.memory?.util_pct ?? 0)"
            :stroke-width="8"
          />
        </template>
      </el-card>

      <!-- GPU -->
      <el-card
        v-for="(gpu, i) in status?.gpu?.gpus ?? []"
        :key="i"
        shadow="never"
        class="status-card gpu-card"
      >
        <template #header>
          <div class="card-head">
            <el-icon color="#f59e0b"><Monitor /></el-icon>
            <span>GPU {{ gpu.index }}</span>
          </div>
        </template>
        <div class="gpu-name">{{ gpu.name }}</div>
        <div class="metric-row">
          <span>利用率</span>
          <b>{{ (gpu.util_pct ?? 0).toFixed(1) }}%</b>
        </div>
        <el-progress :percentage="gpu.util_pct ?? 0" :color="progressColor(gpu.util_pct ?? 0)" :stroke-width="6" />
        <div class="metric-row">
          <span>显存</span>
          <b>{{ (gpu.vram_used_gb ?? 0).toFixed(1) }} / {{ (gpu.vram_total_gb ?? 0).toFixed(1) }} GB</b>
        </div>
        <div class="metric-row">
          <span>功耗</span>
          <b>{{ (gpu.power_w ?? 0).toFixed(1) }} W</b>
        </div>
        <div class="metric-row">
          <span>温度</span>
          <b :style="{ color: tempColor(gpu.temp_c) }">{{ (gpu.temp_c ?? 0).toFixed(0) }}°C</b>
        </div>
      </el-card>
    </div>

    <!-- 无 GPU 提示 -->
    <el-empty
      v-if="status && (status.gpu?.gpus?.length ?? 0) === 0"
      description="未检测到 GPU（nvidia-smi 不可用）"
    />

    <!-- 实验硬件采样历史 -->
    <el-card shadow="never" class="chart-card">
      <template #header>
        <div class="card-head between">
          <span>实验硬件采样历史</span>
          <el-select
            v-model="selectedExperiment"
            placeholder="选择实验"
            clearable
            style="width: 320px"
            @change="fetchSamples"
          >
            <el-option
              v-for="e in experiments"
              :key="e.id"
              :label="`${e.name}（${e.id}）`"
              :value="e.id"
            />
          </el-select>
        </div>
      </template>

      <div v-if="!selectedExperiment">
        <el-empty description="选择实验查看其硬件采样历史" />
      </div>
      <div v-else-if="samples.length === 0">
        <el-empty description="该实验暂无硬件采样数据" />
      </div>
      <div v-else class="samples-grid">
        <div v-for="(s, i) in samples" :key="i" class="sample-row">
          <span class="sample-time">{{ formatTime(s.sampled_at) }}</span>
          <span class="sample-cpu">CPU {{ (s.data?.cpu_util_pct ?? 0).toFixed(0) }}%</span>
          <span class="sample-ram">RAM {{ (s.data?.ram_used_gb ?? 0).toFixed(1) }}GB</span>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Cpu, Coin, Monitor } from '@element-plus/icons-vue'
import { api } from '@/api/client'

const loading = ref(false)
const autoRefresh = ref(true)
const status = ref<any>(null)
const experiments = ref<any[]>([])
const selectedExperiment = ref('')
const samples = ref<any[]>([])

let timer: any = null

onMounted(async () => {
  await fetchStatus()
  await fetchExperiments()
  startTimer()
})

onUnmounted(() => stopTimer())

function startTimer() {
  if (autoRefresh.value && !timer) {
    timer = setInterval(fetchStatus, 5000)
  }
}
function stopTimer() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}
function toggleAutoRefresh() {
  if (autoRefresh.value) startTimer()
  else stopTimer()
}

async function fetchStatus() {
  loading.value = true
  try {
    const r = await api.get('/hardware/status')
    status.value = r.data
  } catch (e) {
    ElMessage.error('获取硬件状态失败')
  } finally {
    loading.value = false
  }
}

async function fetchExperiments() {
  try {
    const r = await api.get('/experiments', { params: { page_size: 50, status: 'Done' } })
    experiments.value = r.data.items ?? []
  } catch (e) {
    /* 忽略 */
  }
}

async function fetchSamples() {
  if (!selectedExperiment.value) {
    samples.value = []
    return
  }
  try {
    const r = await api.get(`/hardware/experiments/${selectedExperiment.value}/hardware-samples`)
    samples.value = r.data.samples ?? []
  } catch (e) {
    ElMessage.error('获取采样数据失败')
    samples.value = []
  }
}

function progressColor(v: number) {
  if (v >= 90) return '#f56c6c'
  if (v >= 70) return '#e6a23c'
  return '#67c23a'
}
function tempColor(t: number) {
  if (t >= 80) return '#f56c6c'
  if (t >= 70) return '#e6a23c'
  return '#67c23a'
}
function formatTime(t: string) {
  return t ? new Date(t).toLocaleTimeString('zh-CN') : '-'
}
</script>

<style scoped lang="scss">
.hardware-page { padding: 20px; }
.header-card { margin-bottom: 20px; }
.header-content { display: flex; justify-content: space-between; align-items: center; }
h2 { margin: 0; font-size: 22px; }
.subtitle { margin: 4px 0 0; color: #94a3b8; font-size: 13px; }
.actions { display: flex; align-items: center; gap: 16px; }

.status-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 16px;
  margin-bottom: 20px;
}
.status-card {
  .card-head {
    display: flex; align-items: center; gap: 8px; font-weight: 600;
    &.between { justify-content: space-between; }
  }
  .metric-main {
    text-align: center; margin: 4px 0 16px;
    .metric-value { display: block; font-size: 30px; font-weight: 700; }
    .metric-label { color: #94a3b8; font-size: 12px; }
  }
  .detail-row, .metric-row {
    display: flex; justify-content: space-between; margin: 8px 0; font-size: 13px;
    color: #64748b;
    b { color: #0f172a; font-family: 'Courier New', monospace; }
  }
  .gpu-name {
    padding: 8px; margin-bottom: 8px; text-align: center; font-size: 13px;
    background: #fef3c7; border-radius: 6px; color: #92400e;
  }
}
.chart-card { .samples-grid { max-height: 400px; overflow: auto; } }
.sample-row {
  display: flex; gap: 24px; padding: 10px 12px; border-bottom: 1px solid #f1f5f9;
  font-size: 13px;
  .sample-time { color: #94a3b8; width: 100px; }
  .sample-cpu { color: #0369a1; }
  .sample-ram { color: #047857; }
}
</style>
