<template>
  <div class="experiments-page">
    <div class="page-header">
      <h1>跑分任务调度队列</h1>
      <p>查看排队、运行和已完成的测试；任务状态每 5 秒自动更新。</p>
    </div>

    <!-- 筛选工具栏 -->
    <el-card shadow="never" class="toolbar-card">
      <el-row :gutter="16">
        <el-col :xs="24" :md="6">
          <el-select v-model="filters.status" placeholder="按任务状态筛选" clearable @change="handleFilterChange">
            <el-option label="Pending (排队中)" value="Pending" />
            <el-option label="Running (执行中)" value="Running" />
            <el-option label="Done (完成)" value="Done" />
            <el-option label="Failed (失败)" value="Failed" />
            <el-option label="Cancelled (已取消)" value="Cancelled" />
          </el-select>
        </el-col>
        
        <el-col :xs="24" :md="8">
          <el-input
            v-model="searchText"
            placeholder="输入实验 ID 或名称过滤"
            clearable
            @input="handleSearch"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
        </el-col>
        
        <el-col :xs="24" :md="10" class="toolbar-actions">
          <el-button type="primary" @click="$router.push('/experiments/create')">
            <el-icon><Plus /></el-icon> 发起新跑分
          </el-button>
          <el-button @click="() => loadExperiments()">
            <el-icon><Refresh /></el-icon> 刷新
          </el-button>
        </el-col>
      </el-row>
    </el-card>

    <!-- 任务列表 -->
    <div v-loading="loading" class="experiments-list mt-16">
      <el-card
        v-for="exp in experiments"
        :key="exp.id"
        shadow="hover"
        class="experiment-card mb-16"
      >
        <div class="card-header">
          <div class="exp-id">
            <code>{{ exp.id }}</code>
            <el-tag :type="getStatusType(exp.status)" class="status-tag" effect="dark">
              {{ exp.status }}
            </el-tag>
          </div>
          
          <div class="exp-actions">
            <el-button
              v-if="['Pending', 'Running'].includes(exp.status)"
              link
              type="danger"
              @click="handleCancel(exp)"
            >
              <el-icon><Close /></el-icon> 取消任务
            </el-button>
            
            <el-button
              link
              type="info"
              @click="showLogModal(exp)"
            >
              <el-icon><Monitor /></el-icon> 控制台日志
            </el-button>

            <el-button
              link
              type="primary"
              @click="reuseExperiment(exp)"
            >
              <el-icon><CopyDocument /></el-icon> 复用配置
            </el-button>
            
            <el-button
              v-if="exp.status === 'Done'"
              link
              type="success"
              @click="viewResult(exp)"
            >
              <el-icon><View /></el-icon> 查看报告
            </el-button>
            
            <el-button
              v-if="['Done', 'Failed', 'Cancelled'].includes(exp.status)"
              link
              type="danger"
              @click="handleDelete(exp)"
            >
              <el-icon><Delete /></el-icon> 删除
            </el-button>
          </div>
        </div>

        <div class="card-body">
          <div class="exp-name">{{ exp.name }}</div>
          
          <!-- 进度条 -->
          <div v-if="exp.status === 'Running' || exp.status === 'Pending'" class="progress-section">
            <el-progress
              :percentage="exp.progress ?? 0"
              :status="exp.progress === 100 ? 'success' : undefined"
              :stroke-width="8"
            />
            <div class="progress-message">{{ exp.progress_message || '任务已就绪' }}</div>
          </div>
          
          <!-- 错误信息 -->
          <div v-if="exp.error" class="error-section">
            <el-alert type="error" :closable="false">
              <template #title>
                <div class="error-title">执行错误 Stack Trace</div>
              </template>
              <pre class="err-pre">{{ exp.error }}</pre>
            </el-alert>
          </div>
          
          <!-- 元信息 -->
          <div class="meta-info">
            <div class="meta-item">
              <span class="meta-label">创建时间:</span>
              <span>{{ formatTime(exp.created_at) }}</span>
            </div>
            
            <div v-if="exp.started_at" class="meta-item">
              <span class="meta-label">开始时间:</span>
              <span>{{ formatTime(exp.started_at) }}</span>
            </div>
            
            <div v-if="exp.finished_at" class="meta-item">
              <span class="meta-label">完成时间:</span>
              <span>{{ formatTime(exp.finished_at) }}</span>
            </div>
            
            <div v-if="exp.duration_seconds" class="meta-item">
              <span class="meta-label">运行耗时:</span>
              <span>{{ formatDuration(exp.duration_seconds) }}</span>
            </div>
          </div>
        </div>
      </el-card>

      <div v-if="experiments.length === 0" class="empty-state">
        <el-empty description="暂无符合条件的测试任务">
          <el-button type="primary" @click="$router.push('/experiments/create')">
            发起首个跑分矩阵
          </el-button>
        </el-empty>
      </div>

      <!-- 分页 -->
      <div v-if="experiments.length > 0" class="pagination">
        <el-pagination
          v-model:current-page="pagination.page"
          v-model:page-size="pagination.page_size"
          :total="pagination.total"
          :page-sizes="[10, 20, 50]"
          layout="total, sizes, prev, pager, next"
          @size-change="() => loadExperiments()"
          @current-change="() => loadExperiments()"
        />
      </div>
    </div>

    <!-- 控制台 Terminal 日志对话框 -->
    <el-dialog
      v-model="logModalVisible"
      :title="`控制台日志 · ${currentExpLog?.id || ''}`"
      width="800px"
    >
      <div class="terminal-modal-box">
        <pre>{{ currentExpLog?.log_text || '暂无控制台日志输出' }}</pre>
      </div>
      <template #footer>
        <el-button @click="logModalVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Search,
  Refresh,
  Close,
  View,
  Delete,
  Plus,
  Monitor,
  CopyDocument,
} from '@element-plus/icons-vue'
import { experimentApi, type ExperimentSummary } from '@/api/experiments'

const router = useRouter()

const loading = ref(false)
const experiments = ref<ExperimentSummary[]>([])
const searchText = ref('')
const filters = reactive({
  status: '',
})

const pagination = reactive({
  page: 1,
  page_size: 20,
  total: 0,
})

const logModalVisible = ref(false)
const currentExpLog = ref<ExperimentSummary | null>(null)

let refreshTimer: number | null = null
let searchTimer: number | null = null
let requestSequence = 0

const loadExperiments = async (silent = false) => {
  const sequence = ++requestSequence
  if (!silent) loading.value = true
  try {
    const response = await experimentApi.list({
      page: pagination.page,
      page_size: pagination.page_size,
      status: filters.status || undefined,
      search: searchText.value || undefined,
    })
    
    if (sequence === requestSequence) {
      experiments.value = response.data.items
      pagination.total = response.data.total
    }
  } catch (error) {
    console.error('Failed to load experiments:', error)
  } finally {
    if (sequence === requestSequence && !silent) loading.value = false
  }
}

const handleSearch = () => {
  pagination.page = 1
  if (searchTimer !== null) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => loadExperiments(), 300)
}

const handleFilterChange = () => {
  pagination.page = 1
  loadExperiments()
}

// 列表瘦身（契约 3.6）后列表不再带 log_text，这里按需拉详情。
const showLogModal = async (exp: ExperimentSummary) => {
  currentExpLog.value = exp
  logModalVisible.value = true
  try {
    const r = await experimentApi.get(exp.id)
    currentExpLog.value = r.data
  } catch (error) {
    console.error('Failed to load experiment log:', error)
  }
}

const reuseExperiment = (exp: ExperimentSummary) => {
  router.push({
    path: '/experiments/create',
    query: { reuse_id: exp.id, model_id: exp.model_id }
  })
}

const handleCancel = async (exp: ExperimentSummary) => {
  try {
    await ElMessageBox.confirm(
      `确定要取消任务 "${exp.id}" 吗？`,
      '确认取消',
      {
        confirmButtonText: '确定取消',
        cancelButtonText: '暂不取消',
        type: 'warning',
      }
    )
    
    await experimentApi.cancel(exp.id)
    ElMessage.success('任务已成功取消')
    loadExperiments()
  } catch (error) {
    if (error !== 'cancel') {
      console.error('Failed to cancel:', error)
    }
  }
}

const handleDelete = async (exp: ExperimentSummary) => {
  try {
    await ElMessageBox.confirm(
      `确定要删除实验记录 "${exp.id}" 吗？此操作不可撤销。`,
      '确认删除',
      {
        confirmButtonText: '确定删除',
        cancelButtonText: '取消',
        type: 'warning',
      }
    )
    
    await experimentApi.delete(exp.id)
    ElMessage.success('实验记录已删除')
    loadExperiments()
  } catch (error) {
    if (error !== 'cancel') {
      console.error('Failed to delete:', error)
    }
  }
}

const viewResult = (exp: ExperimentSummary) => {
  router.push(`/experiments/${exp.id}`)
}

const getStatusType = (status: string): 'success' | 'warning' | 'danger' | 'info' => {
  const map: Record<string, 'success' | 'warning' | 'danger' | 'info'> = {
    Pending: 'info',
    Running: 'warning',
    Done: 'success',
    Failed: 'danger',
    Cancelled: 'info',
  }
  return map[status] || 'info'
}

const formatTime = (time: string) => (time ? new Date(time).toLocaleString('zh-CN') : '-')

const formatDuration = (seconds: number) => {
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = Math.floor(seconds % 60)
  
  if (h > 0) return `${h}小时 ${m}分 ${s}秒`
  if (m > 0) return `${m}分 ${s}秒`
  return `${s}秒`
}

onMounted(() => {
  loadExperiments()
  refreshTimer = window.setInterval(() => loadExperiments(true), 5000)
})

onUnmounted(() => {
  if (refreshTimer) {
    clearInterval(refreshTimer)
  }
  if (searchTimer !== null) window.clearTimeout(searchTimer)
})
</script>

<style scoped lang="scss">
.experiments-page {
  .page-header {
    margin-bottom: 24px;
    
    h1 {
      margin: 0 0 8px;
      font-size: 26px;
      font-weight: 800;
      color: #f8fafc;
    }
    
    p {
      margin: 0;
      color: var(--text-muted);
      font-size: 14px;
    }
  }

  .toolbar-card {
    border-radius: 12px;
    :deep(.el-row) { row-gap: 12px; align-items: center; }
    :deep(.el-select) { width: 100%; }
    .toolbar-actions { display: flex; justify-content: flex-end; gap: 8px; }
    .toolbar-actions :deep(.el-button) { margin-left: 0; }
  }

  .experiments-list {
    .experiment-card {
      border-radius: 12px;
      
      .card-header {
        display: flex;
        justify-content: space-between;
        align-items: flex-start;
        gap: 14px;
        flex-wrap: wrap;
        margin-bottom: 16px;
        
        .exp-id {
          display: flex;
          align-items: center;
          gap: 12px;
          
          code {
            padding: 3px 8px;
            background-color: var(--bg-surface);
            border-radius: 6px;
            font-family: 'Fira Code', monospace;
            font-size: 13px;
            color: var(--accent-cyan);
          }
        }
        
        .exp-actions {
          display: flex;
          flex-wrap: wrap;
          gap: 4px 12px;
          margin-left: auto;
          :deep(.el-button) { margin-left: 0; }
        }

      }
      
      .card-body {
        .exp-name {
          font-size: 15px;
          font-weight: 700;
          color: #f8fafc;
          margin-bottom: 12px;
        }
        
        .progress-section {
          margin-bottom: 12px;
          
          .progress-message {
            margin-top: 6px;
            font-size: 12px;
            color: var(--text-muted);
          }
        }
        
        .error-section {
          margin-bottom: 12px;
          
          .error-title {
            font-weight: 700;
            margin-bottom: 4px;
          }
          .err-pre {
            margin: 0;
            font-family: 'Fira Code', monospace;
            font-size: 12px;
            white-space: pre-wrap;
          }
        }
        
        .meta-info {
          display: flex;
          flex-wrap: wrap;
          gap: 20px;
          font-size: 13px;
          color: var(--text-muted);
          
          .meta-item {
            .meta-label {
              font-weight: 600;
              margin-right: 4px;
            }
          }
        }
      }
    }
    
    .empty-state {
      padding: 60px 0;
    }
    
    .pagination {
      margin-top: 24px;
      display: flex;
      justify-content: center;
    }
  }

  .terminal-modal-box {
    background-color: #050811;
    border-radius: 8px;
    padding: 16px;
    max-height: 450px;
    overflow-y: auto;
    
    pre {
      margin: 0;
      font-family: 'Fira Code', monospace;
      font-size: 12px;
      color: #38bdf8;
      white-space: pre-wrap;
    }
  }

  .mt-16 { margin-top: 16px; }
  .mb-16 { margin-bottom: 16px; }
  @media (max-width: 760px) {
    .toolbar-card .toolbar-actions { justify-content: flex-start; }
    .experiments-list .experiment-card .card-header .exp-actions { width: 100%; margin-left: 0; }
    .experiments-list .experiment-card .card-header .exp-id { flex-wrap: wrap; }
  }
}
</style>
