import { api } from './client'

export const analysisApi = {
  // 横向对比
  compare: (experimentIds: string[]) => {
    return api.get('/analysis/compare', {
      params: { experiment_ids: experimentIds.join(',') },
    })
  },

  // Pareto 分析
  pareto: (experimentIds: string[]) => {
    return api.get('/analysis/pareto', {
      params: { experiment_ids: experimentIds.join(',') },
    })
  },

  // 部署建议
  recommendations: (experimentIds: string[]) => {
    return api.get('/analysis/recommendations', {
      params: { experiment_ids: experimentIds.join(',') },
    })
  },
}
