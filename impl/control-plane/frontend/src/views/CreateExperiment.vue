<template>
  <div class="create-experiment-page">
    <div class="page-header">
      <div><span class="page-kicker">NEW BENCHMARK</span><h1>配置一次跑分</h1></div>
      <p>先选评测目标，再选模型与负载，提交后可在任务队列跟踪结果。</p>
    </div>

    <el-alert
      v-if="systemReady === false"
      type="error"
      :closable="false"
      show-icon
      class="mb-16"
      title="平台任务队列尚未就绪"
      :description="queueIssue"
    />
    <el-alert
      v-else-if="systemReady && queueChecks.worker === false"
      type="warning"
      :closable="false"
      show-icon
      class="mb-16"
      title="Celery worker 暂未响应"
      description="任务仍可排队；worker 可能正在执行跑分。若队列长时间不动，请检查 worker 进程。"
    />

    <el-card shadow="never" class="form-card">
      <el-form
        ref="formRef"
        :model="formData"
        label-width="140px"
        size="default"
      >
        <!-- 复用历史配置提示 -->
        <el-alert
          v-if="reusedExpId"
          type="info"
          show-icon
          class="mb-16"
          :closable="false"
        >
          已成功导入历史实验 <code>{{ reusedExpId }}</code> 的测试配置参数
        </el-alert>

        <!-- 1. 评测目标 -->
        <el-divider content-position="left">
          <span class="divider-title">1. 选择评测目标</span>
        </el-divider>

        <el-form-item label="评测目标" required>
          <el-select
            v-model="formData.target_id"
            placeholder="请选择本次跑分使用的目标"
            style="width: 100%"
            @change="onTargetChange"
          >
            <el-option
              v-for="t in enabledTargets"
              :key="t.id"
              :label="`${t.name} · ${TARGET_KIND_LABEL[t.kind] || t.kind}`"
              :value="t.id"
            />
          </el-select>
          <div v-if="enabledTargets.length === 0" class="no-model-hint">
            <span>还没有可用的评测目标，请先在「评测目标」页新增并启用</span>
            <el-button type="primary" link @click="$router.push('/targets')">+ 前往评测目标</el-button>
          </div>
          <div v-else class="form-hint">
            目标决定后端用哪个驱动执行压测（契约 3.2）。当前：
            <strong>{{ selectedTarget ? TARGET_KIND_LABEL[selectedTarget.kind] : '未选择' }}</strong>
          </div>
        </el-form-item>

        <!-- 2. 目标模型 -->
        <el-divider content-position="left">
          <span class="divider-title">2. 选择目标模型</span>
        </el-divider>

        <el-form-item label="目标模型" required>
          <div class="model-select-wrapper">
            <el-select
              v-model="formData.model_id"
              placeholder="请选择要跑分的模型（已按目标过滤）"
              style="width: 100%"
              filterable
              :disabled="!formData.target_id"
              @change="syncSelectedModel"
            >
              <el-option
                v-for="model in filteredModels"
                :key="model.id"
                :label="modelLabel(model)"
                :value="model.id"
              />
            </el-select>
            <div v-if="formData.target_id && filteredModels.length === 0" class="no-model-hint">
              <span>该目标下暂无匹配的模型资产</span>
              <el-button type="primary" link @click="$router.push('/models')">+ 前往模型台账添加</el-button>
            </div>
            <div v-else-if="selectedModel?.served_model_id" class="form-hint">
              目标侧模型标识 served_model_id：<code>{{ selectedModel.served_model_id }}</code>
            </div>
          </div>
        </el-form-item>

        <!-- 3. 部署方式（仅 edge_cluster） -->
        <template v-if="isEdgeCluster">
          <el-divider content-position="left">
            <span class="divider-title">3. 集群服务部署方式</span>
          </el-divider>

          <el-form-item label="部署方式">
            <el-radio-group v-model="deploymentMode">
              <el-radio label="reuse">复用已有服务（集群里已跑着该模型时优先复用）</el-radio>
              <el-radio label="redeploy">重新部署（按需下发模型与启动服务）</el-radio>
            </el-radio-group>
            <div class="form-hint">
              复用模式下不会重复占用集群显存；重新部署会按目标配置的节点策略挑选节点。
            </div>
          </el-form-item>
        </template>

        <!-- 4. 基础配置 -->
        <el-divider content-position="left">
          <span class="divider-title">4. 架构与量化配置</span>
        </el-divider>

        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="任务类型">
              <el-select v-model="formData.task_type" style="width: 100%">
                <el-option label="LLM (文本大模型)" value="LLM" />
                <el-option label="VLM (多模态视觉)" value="VLM" />
                <el-option label="CV (传统视觉/OCR)" value="CV" />
              </el-select>
            </el-form-item>
          </el-col>

          <el-col :span="8">
            <el-form-item label="推理后端">
              <el-select v-model="formData.engine" style="width: 100%">
                <el-option label="vLLM 引擎" value="vllm" />
                <el-option label="SGLang 引擎" value="sglang" />
                <el-option label="llama.cpp 引擎" value="llama_cpp" />
                <el-option label="Native PyTorch" value="native_torch" />
              </el-select>
            </el-form-item>
          </el-col>

          <el-col :span="8">
            <el-form-item label="量化方式">
              <el-select v-model="formData.quantization" style="width: 100%">
                <el-option label="None (未量化/原精度)" value="none" />
                <el-option label="AWQ" value="awq" />
                <el-option label="GPTQ" value="gptq" />
                <el-option label="FP8" value="fp8" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>

        <!-- 并发配置 -->
        <el-divider content-position="left">
          <span class="divider-title">5. 并发扫参矩阵 (Concurrency Gradient)</span>
        </el-divider>

        <el-form-item label="并发梯度数组" required>
          <el-select
            v-model="formData.concurrency_gradients"
            multiple
            placeholder="请选择并发扫参点"
            style="width: 100%"
          >
            <el-option :value="1" label="1 并发" />
            <el-option :value="2" label="2 并发" />
            <el-option :value="4" label="4 并发" />
            <el-option :value="8" label="8 并发" />
            <el-option :value="16" label="16 并发" />
            <el-option :value="32" label="32 并发" />
          </el-select>
        </el-form-item>

        <!-- Workload 场景 -->
        <el-divider content-position="left">
          <span class="divider-title">6. Workload 测试场景配置</span>
        </el-divider>

        <div class="scenario-section">
          <el-form-item label="测试提示词 (Prompt)">
            <el-input
              v-model="scenario.prompt"
              type="textarea"
              :rows="3"
              placeholder="请输入基准测试 Prompt"
            />
          </el-form-item>

          <el-row :gutter="16">
            <el-col :span="12">
              <el-form-item label="输入 Token 长度">
                <el-input-number
                  v-model="scenario.input_length"
                  :min="1"
                  :max="32768"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>

            <el-col :span="12">
              <el-form-item label="最大输出 Token 长度">
                <el-input-number
                  v-model="scenario.max_tokens"
                  :min="1"
                  :max="4096"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
          </el-row>
        </div>

        <!-- 高级参数 -->
        <el-divider content-position="left">
          <span class="divider-title">7. 高级性能与服务参数</span>
        </el-divider>

        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="重复测算轮数">
              <el-input-number
                v-model="formData.repeat_count"
                :min="1"
                :max="100"
                style="width: 100%"
              />
            </el-form-item>
          </el-col>

          <el-col :span="8">
            <el-form-item label="Warmup 预热轮数">
              <el-input-number
                v-model="formData.warmup_count"
                :min="0"
                :max="20"
                style="width: 100%"
              />
            </el-form-item>
          </el-col>

          <el-col :span="8">
            <el-form-item label="Batch Size">
              <el-input-number
                v-model="formData.batch_size"
                :min="1"
                :max="256"
                style="width: 100%"
              />
            </el-form-item>
          </el-col>
        </el-row>

        <div class="submit-summary">
          <div><span>评测目标</span><strong>{{ selectedTarget?.name || '尚未选择目标' }}</strong></div>
          <div><span>即将测试</span><strong>{{ selectedModel?.name || '尚未选择模型' }}</strong></div>
          <div><span>并发梯度</span><strong>{{ [...formData.concurrency_gradients].sort((a, b) => a - b).join(' / ') || '未选择' }}</strong></div>
          <div><span>正式测算</span><strong>{{ formData.concurrency_gradients.length * formData.repeat_count }} 轮</strong></div>
        </div>

        <!-- 提交按钮 -->
        <el-form-item class="submit-actions mt-24">
          <el-button
            type="primary"
            size="large"
            :loading="submitting"
            :disabled="systemReady === false || !formData.target_id || filteredModels.length === 0"
            @click="handleSubmit"
          >
            <el-icon><Check /></el-icon>
            提交评测任务
          </el-button>
          <el-button size="large" @click="router.push('/experiments')">
            返回任务队列
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Check } from '@element-plus/icons-vue'
import { modelApi, type Model } from '@/api/models'
import { experimentApi, type DeploymentMode, type ExperimentCreate } from '@/api/experiments'
import { TARGET_KIND_LABEL, targetApi, type Target } from '@/api/targets'
import { api } from '@/api/client'

const router = useRouter()
const route = useRoute()

const targets = ref<Target[]>([])
const allModels = ref<Model[]>([])
const submitting = ref(false)
const reusedExpId = ref<string>('')
const deploymentMode = ref<DeploymentMode>('reuse')
const systemReady = ref<boolean | null>(null)
const queueChecks = ref<Record<string, boolean>>({})

const enabledTargets = computed(() => targets.value.filter((t) => t.enabled))
const selectedTarget = computed(() => targets.value.find((t) => t.id === formData.target_id) || null)
const isEdgeCluster = computed(() => selectedTarget.value?.kind === 'edge_cluster')
const selectedModel = computed(() => allModels.value.find((m) => m.id === formData.model_id) || null)

/** 模型按目标过滤：绑定该目标的模型 + 尚未绑定目标的模型（可用于任意目标）。 */
const filteredModels = computed(() => {
  if (!selectedTarget.value) return []
  const targetId = selectedTarget.value.id
  return allModels.value.filter(
    (m) => m.target_id === targetId || m.target_id === null || m.target_id === undefined
  )
})

const queueIssue = computed(() => {
  const missing = Object.entries(queueChecks.value).filter(([name, ok]) => name !== 'worker' && !ok).map(([name]) => ({
    database: '数据库', redis: 'Redis',
  }[name] || name))
  return `请启动 ${missing.join('、') || '平台服务'}，然后刷新页面重试。`
})

const modelLabel = (model: Model): string => {
  const parts = [model.name, model.model_type]
  if (model.served_model_id) parts.push(`served: ${model.served_model_id}`)
  if (selectedTarget.value && model.target_id !== selectedTarget.value.id) parts.push('未绑定目标')
  return parts.join(' · ')
}

const formData = reactive({
  target_id: 0,
  model_id: 0,
  task_type: 'LLM',
  engine: 'vllm',
  quantization: 'none',
  concurrency_gradients: [1, 2, 4, 8],
  batch_size: 1,
  repeat_count: 3,
  warmup_count: 1,
})

const scenario = reactive({
  scenario_name: 'Short_Input_Long_Output',
  prompt: '请详细解释 AI 大模型推理性能评测中 TTFT、TPOT、系统总吞吐与并发梯度之间的数学关系。',
  input_length: 512,
  max_tokens: 256,
})

const loadSystemStatus = async () => {
  try {
    const r = await api.get('/system/status', { silent: true })
    systemReady.value = !!r.data.ready
    queueChecks.value = r.data.checks || {}
  } catch {
    systemReady.value = null
  }
}

const loadTargets = async () => {
  try {
    targets.value = await targetApi.list()
  } catch (error) {
    console.error('Failed to load targets:', error)
    targets.value = []
  }
}

const loadModels = async () => {
  try {
    const response = await modelApi.list({ page_size: 200 })
    allModels.value = response.data.items || []
  } catch (error) {
    console.error('Failed to load models:', error)
    allModels.value = []
  }
}

const onTargetChange = () => {
  // 换目标后原模型可能不再适用，清空并按新目标重新选择
  formData.model_id = 0
  syncSelectedModel()
}

const syncSelectedModel = () => {
  const model = selectedModel.value
  if (!model) return
  formData.quantization = model.quantization || 'none'
  formData.engine = model.engine || 'vllm'
  formData.task_type = model.model_type === 'VLM' ? 'VLM' : model.model_type === 'LLM' ? 'LLM' : 'CV'
}

const checkReuseConfig = async () => {
  const reuseId = route.query.reuse_id as string
  if (!reuseId) return

  try {
    const r = await experimentApi.get(reuseId)
    const t = r.data.task_json
    if (t) {
      reusedExpId.value = reuseId
      // 历史任务里的目标优先复用（契约 3.5：task_config 新增 target 快照）
      const historicalTarget = r.data.target_id ?? t.target_id ?? t.target?.id
      if (historicalTarget && targets.value.some((x) => x.id === historicalTarget)) {
        formData.target_id = historicalTarget
      }
      const matchingModel = allModels.value.find((model) => model.path && model.path === t.model_path)
      if (matchingModel) formData.model_id = matchingModel.id
      else if (route.query.model_id) formData.model_id = Number(route.query.model_id)
      if (t.task_type) formData.task_type = t.task_type
      if (t.engine) formData.engine = t.engine
      if (t.quantization) formData.quantization = t.quantization
      if (t.concurrency_gradients) formData.concurrency_gradients = t.concurrency_gradients
      if (t.batch_size) formData.batch_size = t.batch_size
      if (t.repeat_count) formData.repeat_count = t.repeat_count
      if (t.warmup_count) formData.warmup_count = t.warmup_count
      if (t.server?.deployment_mode) deploymentMode.value = t.server.deployment_mode
      if (t.workload_scenarios && t.workload_scenarios.length > 0) {
        const sc = t.workload_scenarios[0]
        if (sc.scenario_name) scenario.scenario_name = sc.scenario_name
        if (sc.prompt) scenario.prompt = sc.prompt
        if (sc.input_length) scenario.input_length = sc.input_length
        if (sc.max_tokens) scenario.max_tokens = sc.max_tokens
      }
    }
  } catch (e) {
    console.error('Failed to load reuse config:', e)
  }
}

const handleSubmit = async () => {
  await loadSystemStatus()
  if (systemReady.value === false) {
    ElMessage.error(queueIssue.value)
    return
  }
  if (!formData.target_id) {
    ElMessage.error('请选择评测目标')
    return
  }
  if (!formData.model_id) {
    ElMessage.error('请选择目标模型，若没有模型请先前往模型台账添加')
    return
  }
  if (formData.concurrency_gradients.length === 0) {
    ElMessage.error('请选择至少一个并发梯度')
    return
  }

  submitting.value = true
  try {
    const payload: ExperimentCreate = {
      target_id: formData.target_id,
      model_id: formData.model_id,
      task_type: formData.task_type,
      engine: formData.engine,
      quantization: formData.quantization,
      server: {
        gpu_memory_utilization: 0.9,
        max_model_len: 4096,
        tensor_parallel_size: 1,
        ...(isEdgeCluster.value ? { deployment_mode: deploymentMode.value } : {}),
      },
      concurrency_gradients: [...formData.concurrency_gradients],
      workload_scenarios: [{ ...scenario }],
      batch_size: formData.batch_size,
      repeat_count: formData.repeat_count,
      warmup_count: formData.warmup_count,
    }
    await experimentApi.create(payload)

    ElMessage.success('评测任务已成功创建并派发至队列')
    router.push('/experiments')
  } catch (error) {
    console.error('Failed to create experiment:', error)
  } finally {
    submitting.value = false
  }
}

onMounted(async () => {
  await loadSystemStatus()
  await loadTargets()
  await loadModels()

  // 优先使用 URL 指定的目标 / 模型，否则默认第一个可用目标
  const queryTarget = Number(route.query.target_id)
  if (queryTarget && enabledTargets.value.some((t) => t.id === queryTarget)) {
    formData.target_id = queryTarget
  } else if (route.query.target_id != null) {
    ElMessage.warning('指定的评测目标不可用，请重新选择')
    return
  } else if (enabledTargets.value.length > 0) {
    formData.target_id = enabledTargets.value[0].id
  }

  await checkReuseConfig()

  if (route.query.model_id != null || !formData.model_id) {
    const queryModel = Number(route.query.model_id)
    if (queryModel && filteredModels.value.some((m) => m.id === queryModel)) {
      formData.model_id = queryModel
    } else if (route.query.model_id != null) {
      formData.model_id = 0
      ElMessage.warning('指定的模型不适用于当前目标，请重新选择')
    } else if (filteredModels.value.length > 0) {
      formData.model_id = filteredModels.value[0].id
    }
  }
  syncSelectedModel()
})
</script>

<style scoped lang="scss">
.create-experiment-page {
  max-width: 1040px;
  margin: 0 auto;

  .page-header {
    margin-bottom: 20px;

    .page-kicker { display: block; margin-bottom: 8px; color: var(--accent-cyan); font-size: 10px; font-weight: 800; letter-spacing: .15em; }

    h1 {
      margin: 0 0 8px;
      font-size: 30px;
      font-weight: 800;
      color: #f8fafc;
    }

    p {
      margin: 0;
      color: var(--text-muted);
      font-size: 14px;
    }
  }

  .form-card {
    border-radius: 12px;
    border: 1px solid var(--border-color);
    :deep(.el-card__body) { padding: 26px 30px; }
  }

  .model-select-wrapper {
    width: 100%;

    .no-model-hint {
      margin-top: 6px;
      font-size: 13px;
      color: var(--text-muted);
      display: flex;
      align-items: center;
      gap: 10px;
    }
  }

  .divider-title {
    font-size: 14px;
    font-weight: 700;
    color: var(--accent-cyan);
  }

  .form-hint {
    font-size: 12px;
    color: var(--text-muted);
    margin-top: 4px;
    line-height: 1.5;
  }

  code {
    padding: 2px 6px;
    background-color: var(--bg-surface);
    border-radius: 4px;
    font-family: 'Fira Code', monospace;
    font-size: 12px;
    color: var(--accent-cyan);
  }

  .submit-summary {
    display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px;
    padding: 17px; margin-top: 10px; border: 1px solid rgba(57, 205, 218, .27);
    border-radius: 12px; background: linear-gradient(110deg, rgba(29, 112, 134, .13), rgba(24, 40, 64, .38));
    > div { display: flex; flex-direction: column; min-width: 0; }
    span { color: var(--text-muted); font-size: 11px; }
    strong { overflow: hidden; margin-top: 5px; color: #eaf6fb; font-size: 13px; white-space: nowrap; text-overflow: ellipsis; }
  }

  .submit-actions :deep(.el-form-item__content) { display: flex; gap: 10px; }
  .submit-actions :deep(.el-button) { margin-left: 0; }

  .scenario-section {
    padding: 20px;
    background-color: var(--bg-surface, #1e293b);
    border: 1px solid var(--border-color);
    border-radius: 10px;
    margin-bottom: 16px;
  }

  .mb-16 { margin-bottom: 16px; }
  .mt-24 { margin-top: 24px; }

  @media (max-width: 760px) {
    .form-card :deep(.el-card__body) { padding: 20px 16px; }
    .submit-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .page-header h1 { font-size: 25px; }
  }
  @media (max-width: 540px) {
    :deep(.el-form-item) { display: block; }
    :deep(.el-form-item__label) { display: block; width: auto !important; text-align: left; }
    :deep(.el-form-item__content) { margin-left: 0 !important; }
    .submit-actions :deep(.el-form-item__content) { flex-wrap: wrap; }
  }
}
</style>
