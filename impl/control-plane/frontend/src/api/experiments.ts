import { api } from './client'

export type ExperimentStatus = 'Pending' | 'Running' | 'Done' | 'Failed' | 'Cancelled'

/** edge_cluster 目标下的服务策略：复用集群已有服务，或重新下发部署。 */
export type DeploymentMode = 'reuse' | 'redeploy'

export interface WorkloadScenario {
  scenario_name: string
  prompt: string
  image_url?: string | null
  input_length: number
  max_tokens: number
}

/** 目标侧服务参数（契约 3.5：edge_cluster 下忽略 host/port）。 */
export interface ServerConfig {
  host?: string
  port?: number
  gpu_memory_utilization?: number
  max_model_len?: number
  tensor_parallel_size?: number
  /** 仅 edge_cluster 目标有意义：复用已有服务 / 重新部署。 */
  deployment_mode?: DeploymentMode
}

/**
 * 列表瘦身后的实验摘要（契约 3.6：不含 result_json / log_text）。
 * 详情接口才返回 result_json / log_text。
 */
export interface ExperimentSummary {
  id: string
  model_id: number
  name: string
  status: ExperimentStatus
  task_json: any
  error: string
  celery_task_id: string | null
  progress: number
  progress_message: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  duration_seconds: number | null
  target_id?: number | null
  /** 列表接口不返回；详情接口返回。 */
  result_json?: any
  /** 列表接口不返回；详情接口返回。 */
  log_text?: string
}

/** 实验详情（全量）。 */
export interface Experiment extends ExperimentSummary {
  result_json: any
  log_text: string
}

export interface ExperimentCreate {
  /** 必填：本次跑分使用的评测目标（契约 3.5）。 */
  target_id: number
  model_id: number
  name?: string
  task_type?: string
  engine?: string
  quantization?: string
  server?: ServerConfig
  concurrency_gradients: number[]
  workload_scenarios: WorkloadScenario[]
  batch_size?: number
  image_resolution?: string
  repeat_count?: number
  warmup_count?: number
}

export interface ExperimentListResponse {
  items: ExperimentSummary[]
  total: number
  page: number
  page_size: number
}

export const experimentApi = {
  // 获取实验列表（瘦身，不含 result_json / log_text）
  list: (params?: {
    page?: number
    page_size?: number
    status?: string
    model_id?: number
    search?: string
  }) => {
    return api.get<ExperimentListResponse>('/experiments', { params })
  },

  // 获取实验详情（全量）
  get: (id: string) => {
    return api.get<Experiment>(`/experiments/${id}`)
  },

  // 创建实验
  create: (data: ExperimentCreate) => {
    return api.post<Experiment>('/experiments', data)
  },

  // 取消实验（运行中可取消，契约 3.6）
  cancel: (id: string) => {
    return api.post(`/experiments/${id}/cancel`)
  },

  // 删除实验
  delete: (id: string) => {
    return api.delete(`/experiments/${id}`)
  },

  // 获取统计信息
  stats: () => {
    return api.get('/experiments/stats/summary')
  },

  /** 导出下载地址（契约 3.6：需鉴权）。 */
  exportUrl: (id: string, format: 'json' | 'csv') => `/experiments/${id}/export?format=${format}`,
}

const HYDRATE_CONCURRENCY = 8

async function runPool<T>(items: T[], worker: (item: T) => Promise<void>): Promise<void> {
  let cursor = 0
  const runners = Array.from(
    { length: Math.min(HYDRATE_CONCURRENCY, items.length) },
    async () => {
      while (cursor < items.length) {
        const index = cursor++
        await worker(items[index])
      }
    }
  )
  await Promise.all(runners)
}

/**
 * 列表瘦身（契约 3.6）后，列表不再返回 result_json / log_text。
 * 需要结果内容的页面（Dashboard 吞吐曲线、横向对比）按需补齐详情：
 * 只有「已完成且确实缺 result_json」的条目才会额外请求一次详情。
 */
export async function hydrateExperimentResults(
  items: ExperimentSummary[]
): Promise<ExperimentSummary[]> {
  const pending = items.filter(
    (item) => item.status === 'Done' && (item.result_json === undefined || item.result_json === null)
  )
  if (pending.length === 0) return items

  await runPool(pending, async (item) => {
    try {
      const r = await api.get<Experiment>(item.id ? `/experiments/${item.id}` : '', { silent: true })
      item.result_json = r.data?.result_json ?? null
      item.log_text = r.data?.log_text ?? ''
    } catch {
      item.result_json = null
    }
  })
  return items
}
