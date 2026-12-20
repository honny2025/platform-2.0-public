import { api } from './client'

export interface Candidate {
  id: number
  source: string
  repo_id: string
  name: string
  task: string
  license: string
  file_size: number
  downloads: number
  gated: boolean
  url: string
  last_modified: string
  status: string
  downloaded_path: string
  error: string
  metadata_json?: { tags?: string[]; compatibility_reason?: string }
}

export const candidateApi = {
  list: (params: { page: number; page_size: number; search?: string; status?: string }) =>
    api.get<{ items: Candidate[]; total: number }>('/candidates', { params }),
  sync: () => api.post<{ added: number; updated: number; generated_at: string; collector_errors: string[] }>('/candidates/sync'),
  download: (id: number) => api.post(`/candidates/${id}/download`),
}
