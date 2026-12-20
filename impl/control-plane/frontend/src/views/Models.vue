<template>
  <div class="models-page">
    <div class="page-header">
      <h1>模型资产台账</h1>
      <p>legacy 权重资产与当前服务状态。已下载仅代表磁盘上有权重；只有“服务已加载”可直接发起当前复用模式跑分。</p>
    </div>
    <el-alert
      type="info"
      :closable="false"
      show-icon
      class="active-model-hint"
      :title="activeModelName ? `legacy 当前服务已加载：${activeModelName}` : '尚未确认 legacy 当前加载的模型，请点击“同步 legacy 权重”'"
      description="其它条目是磁盘权重或训练检查点，暂不能使用当前 vLLM 服务直接跑分。"
    />
    <el-alert v-if="activationMessage" type="warning" :closable="false" show-icon class="active-model-hint" :title="activationMessage" />

    <!-- 操作栏 -->
    <el-card shadow="never" class="toolbar-card">
      <div class="toolbar-grid">
        <div class="search-control">
          <el-input
            v-model="searchText"
            placeholder="搜索模型名称或路径"
            clearable
            @input="handleSearch"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
        </div>
        
        <div>
          <el-select v-model="filters.model_type" placeholder="模型类型" clearable @change="loadModels">
            <el-option label="LLM" value="LLM" />
            <el-option label="VLM" value="VLM" />
            <el-option label="OCR" value="OCR" />
            <el-option label="目标检测" value="ObjectDetection" />
            <el-option label="分类" value="Classification" />
          </el-select>
        </div>
        
        <div>
          <el-select v-model="filters.priority" placeholder="优先级" clearable @change="loadModels">
            <el-option label="P0" value="P0" />
            <el-option label="P1" value="P1" />
            <el-option label="P2" value="P2" />
            <el-option label="Baseline" value="Baseline" />
          </el-select>
        </div>
        
        <div>
          <el-select v-model="filters.status" placeholder="状态" clearable @change="loadModels">
            <el-option label="Ready" value="Ready" />
            <el-option label="Pending" value="Pending" />
            <el-option label="Loaded" value="Loaded" />
          </el-select>
        </div>
        
        <div class="toolbar-actions">
          <el-button :loading="syncing" @click="syncRemoteModels">同步 legacy 权重</el-button>
          <el-button @click="router.push('/models/candidates')">每日新模型</el-button>
          <el-button type="primary" @click="showCreateDialog">
            <el-icon><Plus /></el-icon>
            新增模型
          </el-button>
        </div>
      </div>
    </el-card>

    <!-- 模型列表 -->
    <el-card shadow="never" class="mt-16">
      <el-table
        v-loading="loading"
        :data="models"
        stripe
        style="width: 100%"
      >
        <el-table-column label="模型 / 路径" min-width="320">
          <template #default="{ row }">
            <strong class="model-name">{{ row.name }}</strong>
            <div class="model-path" :title="row.path">{{ row.path }}</div>
          </template>
        </el-table-column>
        <el-table-column label="类型 / 配置" width="150">
          <template #default="{ row }">
            <el-tag size="small">{{ row.model_type }}</el-tag>
            <div class="model-meta">{{ row.params || '参数未知' }} · {{ row.quantization || 'none' }}</div>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="105">
          <template #default="{ row }">{{ row.metadata_json?.source === 'legacy-scan' ? 'legacy 扫描' : row.metadata_json?.source === 'modelscope' ? '魔搭下载' : '手动录入' }}</template>
        </el-table-column>
        <el-table-column label="加载状态" width="140">
          <template #default="{ row }">
            <el-tag :type="getStatusType(row.status)" size="small">
              {{ row.status === 'Loaded' ? '服务已加载' : row.status === 'Pending' ? '切换中' : row.status === 'Ready' ? '磁盘有权重' : row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="245">
          <template #default="{ row }">
            <el-button v-if="row.status === 'Loaded'" link type="success" size="small" @click="createExperiment(row)">发起评测</el-button>
            <el-button v-else-if="row.model_type === 'LLM' && row.engine === 'vllm' && isRemoteWeight(row)" link type="primary" size="small" :disabled="!!activationMessage" @click="activateModel(row)">加载到 legacy</el-button>
            <span v-else class="model-meta">需专用评测器</span>
            <el-button link type="primary" size="small" @click="showEditDialog(row)">编辑</el-button>
            <el-button link type="danger" size="small" @click="handleDelete(row)">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <!-- 空状态引导 -->
      <div v-if="models.length === 0 && !loading" class="empty-holder">
        <el-empty description="模型台账暂无记录">
          <el-button type="primary" @click="showCreateDialog">
            录入首个模型资产
          </el-button>
          <el-button type="success" plain :loading="syncing" @click="syncRemoteModels">
            从 legacy 同步实际权重
          </el-button>
        </el-empty>
      </div>

      <!-- 分页 -->
      <div v-if="models.length > 0" class="pagination">
        <el-pagination
          v-model:current-page="pagination.page"
          v-model:page-size="pagination.page_size"
          :total="pagination.total"
          :page-sizes="[10, 20, 50, 100]"
          layout="total, sizes, prev, pager, next, jumper"
          @size-change="loadModels"
          @current-change="loadModels"
        />
      </div>
    </el-card>

    <!-- 创建/编辑对话框 -->
    <el-dialog
      v-model="dialogVisible"
      :title="dialogMode === 'create' ? '新增模型资产' : '编辑模型资产'"
      width="640px"
    >
      <el-form
        ref="formRef"
        :model="formData"
        :rules="formRules"
        label-width="130px"
      >
        <el-form-item label="模型名称" prop="name">
          <el-input v-model="formData.name" placeholder="例如: Qwen2.5-14B-Instruct" />
        </el-form-item>
        
        <el-form-item label="模型类型" prop="model_type">
          <el-select v-model="formData.model_type" style="width: 100%">
            <el-option label="LLM (文本大模型)" value="LLM" />
            <el-option label="VLM (多模态大模型)" value="VLM" />
            <el-option label="OCR (光学字符识别)" value="OCR" />
            <el-option label="目标检测 (ObjectDetection)" value="ObjectDetection" />
            <el-option label="分类 (Classification)" value="Classification" />
          </el-select>
        </el-form-item>
        
        <el-form-item label="模型厂商/组织">
          <el-input v-model="formData.vendor" placeholder="例如: Qwen, OpenBMB, StepFun" />
        </el-form-item>
        
        <el-form-item label="参数量">
          <el-input v-model="formData.params" placeholder="例如: 1B, 7B, 14B" />
        </el-form-item>
        
        <el-form-item label="服务器物理路径" prop="path">
          <el-input v-model="formData.path" placeholder="/root/.cache/modelscope/models/qwen/Qwen2.5-14B-Instruct 或 D:/models/..." />
        </el-form-item>
        
        <el-row :gutter="16">
          <el-col :span="12">
            <el-form-item label="精度">
              <el-select v-model="formData.precision" style="width: 100%">
                <el-option label="FP16" value="FP16" />
                <el-option label="BF16" value="BF16" />
                <el-option label="INT8" value="INT8" />
                <el-option label="INT4" value="INT4" />
              </el-select>
            </el-form-item>
          </el-col>
          
          <el-col :span="12">
            <el-form-item label="量化方式">
              <el-select v-model="formData.quantization" style="width: 100%">
                <el-option label="None (未量化)" value="none" />
                <el-option label="AWQ" value="awq" />
                <el-option label="GPTQ" value="gptq" />
                <el-option label="FP8" value="fp8" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        
        <el-row :gutter="16">
          <el-col :span="12">
            <el-form-item label="推理后端">
              <el-select v-model="formData.engine" style="width: 100%">
                <el-option label="vLLM" value="vllm" />
                <el-option label="SGLang" value="sglang" />
                <el-option label="Transformers" value="transformers" />
                <el-option label="TensorRT" value="tensorrt" />
              </el-select>
            </el-form-item>
          </el-col>
          
          <el-col :span="12">
            <el-form-item label="准入优先级">
              <el-select v-model="formData.priority" style="width: 100%">
                <el-option label="P0 (必测核心池)" value="P0" />
                <el-option label="P1 (观察池)" value="P1" />
                <el-option label="P2 (常规)" value="P2" />
                <el-option label="Baseline (基线对比)" value="Baseline" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        
        <el-form-item label="开源许可证">
          <el-input v-model="formData.license" placeholder="Apache-2.0, MIT, Llama" />
        </el-form-item>
        
        <el-form-item label="版本 Revision">
          <el-input v-model="formData.revision" placeholder="main" />
        </el-form-item>
      </el-form>
      
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">
          确定保存
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox, FormInstance, FormRules } from 'element-plus'
import { Search, Plus } from '@element-plus/icons-vue'
import { modelApi, type Model, type ModelCreate } from '@/api/models'

const router = useRouter()

const loading = ref(false)
const syncing = ref(false)
const models = ref<Model[]>([])
const activeModelName = ref('')
const activationMessage = ref('')
let activationTimer: number | undefined
const searchText = ref('')
const filters = reactive({
  model_type: '',
  priority: '',
  status: '',
})

const pagination = reactive({
  page: 1,
  page_size: 20,
  total: 0,
})

const dialogVisible = ref(false)
const dialogMode = ref<'create' | 'edit'>('create')
const submitting = ref(false)
const formRef = ref<FormInstance>()
const editingId = ref<number | null>(null)

const formData = reactive<ModelCreate>({
  name: '',
  model_type: 'LLM',
  vendor: '',
  params: '',
  precision: 'FP16',
  quantization: 'none',
  path: '',
  engine: 'vllm',
  license: 'Apache-2.0',
  revision: 'main',
  priority: 'P1',
})

const formRules: FormRules = {
  name: [{ required: true, message: '请输入模型名称', trigger: 'blur' }],
  model_type: [{ required: true, message: '请选择模型类型', trigger: 'change' }],
  path: [{ required: true, message: '请输入模型物理路径', trigger: 'blur' }],
}

const loadModels = async () => {
  loading.value = true
  try {
    const response = await modelApi.list({
      page: pagination.page,
      page_size: pagination.page_size,
      search: searchText.value || undefined,
      model_type: filters.model_type || undefined,
      priority: filters.priority || undefined,
      status: filters.status || undefined,
    })
    
    models.value = response.data.items || []
    pagination.total = response.data.total || 0
  } catch (error) {
    console.error('Failed to load models:', error)
    models.value = []
  } finally {
    loading.value = false
  }
}

const loadActiveModel = async () => {
  try {
    const response = await modelApi.list({ page_size: 1, status: 'Loaded' })
    activeModelName.value = response.data.items?.[0]?.name || ''
  } catch {
    activeModelName.value = ''
  }
}

const handleSearch = () => {
  pagination.page = 1
  loadModels()
}

const showCreateDialog = () => {
  dialogMode.value = 'create'
  dialogVisible.value = true
  editingId.value = null
  resetForm()
}

const showEditDialog = (row: any) => {
  const item = row as Model
  dialogMode.value = 'edit'
  dialogVisible.value = true
  editingId.value = item.id
  Object.assign(formData, {
    name: item.name,
    model_type: item.model_type,
    vendor: item.vendor,
    params: item.params,
    precision: item.precision,
    quantization: item.quantization,
    path: item.path,
    engine: item.engine,
    license: item.license,
    revision: item.revision,
    priority: item.priority,
  })
}

const resetForm = () => {
  Object.assign(formData, {
    name: '',
    model_type: 'LLM',
    vendor: '',
    params: '',
    precision: 'FP16',
    quantization: 'none',
    path: '',
    engine: 'vllm',
    license: 'Apache-2.0',
    revision: 'main',
    priority: 'P1',
  })
  formRef.value?.resetFields()
}

const handleSubmit = async () => {
  if (!formRef.value) return
  
  await formRef.value.validate(async (valid) => {
    if (!valid) return
    
    submitting.value = true
    try {
      if (dialogMode.value === 'create') {
        await modelApi.create(formData)
        ElMessage.success('模型资产添加成功')
      } else {
        await modelApi.update(editingId.value!, formData)
        ElMessage.success('模型资产更新成功')
      }
      
      dialogVisible.value = false
      loadModels()
    } catch (error) {
      console.error('Failed to submit:', error)
    } finally {
      submitting.value = false
    }
  })
}

const handleDelete = async (row: any) => {
  const item = row as Model
  try {
    await ElMessageBox.confirm(
      `确定要删除模型 "${item.name}" 吗？关联的实验记录将保留快照。`,
      '确认删除',
      {
        confirmButtonText: '确定删除',
        cancelButtonText: '取消',
        type: 'warning',
      }
    )
    
    await modelApi.delete(item.id)
    ElMessage.success('模型已从台账移除')
    loadModels()
  } catch (error) {
    if (error !== 'cancel') {
      console.error('Failed to delete:', error)
    }
  }
}

const syncRemoteModels = async () => {
  syncing.value = true
  try {
    const response = await modelApi.syncRemote()
    ElMessage.success(`legacy 同步完成：新增 ${response.data.created}，跳过 ${response.data.skipped.length} 个不完整目录`)
    await loadModels()
    await loadActiveModel()
  } finally {
    syncing.value = false
  }
}

const pollActivation = async () => {
  try {
    const response = await modelApi.latestActivation()
    const activation = response.data
    if (!activation || !['queued', 'running'].includes(activation.status)) {
      if (activationTimer) window.clearInterval(activationTimer)
      activationTimer = undefined
      if (activationMessage.value && activation?.status === 'failed') ElMessage.error(activation.error || 'legacy 模型加载失败')
      if (activationMessage.value && activation?.status === 'done') ElMessage.success('legacy 模型已加载，可以发起评测')
      activationMessage.value = ''
      await loadModels()
      await loadActiveModel()
      return
    }
    activationMessage.value = activation.message || 'legacy 正在切换模型服务'
    if (!activationTimer) activationTimer = window.setInterval(pollActivation, 4000)
  } catch { /* keep the current progress message until the next poll */ }
}

const activateModel = async (row: any) => {
  try {
    await ElMessageBox.confirm(
      `加载 ${row.name} 会停止当前 legacy 上的 ${activeModelName.value || 'vLLM'} 服务。已有任务完成后才能切换，加载失败会尝试恢复原服务。`,
      '确认切换 legacy 模型', { type: 'warning', confirmButtonText: '确认加载', cancelButtonText: '取消' }
    )
    await modelApi.activate(row.id)
    activationMessage.value = '已提交模型切换任务'
    await pollActivation()
  } catch (error) {
    if (error !== 'cancel') console.error('Failed to activate model:', error)
  }
}

const createExperiment = (row: any) => {
  const item = row as Model
  router.push({
    path: '/experiments/create',
    query: { model_id: item.id },
  })
}

const isRemoteWeight = (model: any) => Boolean(model.metadata_json?.on_309 || model.path?.startsWith('/'))

const getStatusType = (status: string) => {
  const map: Record<string, any> = {
    Ready: 'warning',
    Pending: 'warning',
    Loaded: 'success',
    Error: 'danger',
  }
  return map[status] || ''
}

onMounted(() => {
  loadModels()
  loadActiveModel()
  pollActivation()
})
onUnmounted(() => { if (activationTimer) window.clearInterval(activationTimer) })
</script>

<style scoped lang="scss">
.models-page {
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
  }

  .active-model-hint { margin-bottom: 16px; }
  .toolbar-grid { display: grid; grid-template-columns: minmax(180px, 1.5fr) repeat(3, minmax(110px, 1fr)); gap: 12px; align-items: center; }
  .toolbar-grid .el-select { width: 100%; }
  .toolbar-actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
  .toolbar-actions .el-button { margin-left: 0; }
  .model-name { display: block; color: #edf5fb; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .model-path { margin-top: 3px; color: var(--text-muted); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .model-meta { margin-top: 4px; color: var(--text-muted); font-size: 11px; }
  @media (max-width: 760px) { .toolbar-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } .search-control { grid-column: 1 / -1; } }
  @media (max-width: 480px) { .toolbar-grid { grid-template-columns: 1fr; } .search-control { grid-column: auto; } .toolbar-actions { justify-content: flex-start; } }

  .empty-holder {
    padding: 60px 0;
  }

  .pagination {
    margin-top: 20px;
    display: flex;
    justify-content: flex-end;
  }

  .mt-16 { margin-top: 16px; }
}
</style>
