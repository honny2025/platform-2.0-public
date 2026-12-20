import { api } from './client'

export interface HardwareStatus {
  timestamp: number
  cpu: {
    util_pct: number
    cores: number
    freq_mhz: number | null
  }
  memory: {
    total_gb: number
    used_gb: number
    util_pct: number
  }
  gpu: {
    gpu_count: number
    gpus: Array<{
      index: number
      name: string
      util_pct: number
      vram_used_gb: number
      vram_total_gb: number
      power_w: number
      temp_c: number
    }>
    source: string
  }
}

export const hardwareApi = {
  // 获取当前硬件状态，silent: true 避免后台轮询弹出网络报错
  getStatus: (silent = true) => {
    return api.get<HardwareStatus>('/hardware/status', { silent })
  },

  // 获取实验的硬件采样数据
  getExperimentSamples: (experimentId: string) => {
    return api.get(`/hardware/experiments/${experimentId}/hardware-samples`)
  },
}
