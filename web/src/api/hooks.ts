import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, apiFetch, authHeader } from './client'
import type { CaseCreated, CaseDetail, CaseSummary, Draft, LoginResult, SystemStats, TimelineEvent } from './types'

const REVIEWING = new Set(['queued', 'running'])
const LIVE_MS = 2500 // while a review runs, check for its result this often

export const keys = {
  cases: ['cases'] as const,
  case: (id: string) => ['case', id] as const,
  timeline: (id: string) => ['timeline', id] as const,
}

export function useCases() {
  return useQuery({
    queryKey: keys.cases,
    queryFn: () => apiFetch<CaseSummary[]>('/cases'),
    refetchInterval: (q) =>
      q.state.data?.some((c) => c.job_status && REVIEWING.has(c.job_status)) ? LIVE_MS : 30_000,
  })
}

export function useCase(id: string) {
  return useQuery({
    queryKey: keys.case(id),
    queryFn: () => apiFetch<CaseDetail>(`/cases/${id}`),
    refetchInterval: (q) => {
      const status = q.state.data?.latest_job?.status
      return status && REVIEWING.has(status) ? LIVE_MS : false
    },
  })
}

export function useTimeline(id: string, enabled = true) {
  return useQuery({
    queryKey: keys.timeline(id),
    queryFn: () => apiFetch<TimelineEvent[]>(`/cases/${id}/timeline`),
    enabled,
  })
}

export function useLogin() {
  return useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      apiFetch<LoginResult>('/auth/login', { method: 'POST', body: JSON.stringify(body) }),
  })
}

function useRefreshCase(caseId: string) {
  const qc = useQueryClient()
  return () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: keys.case(caseId) }),
      qc.invalidateQueries({ queryKey: keys.timeline(caseId) }),
      qc.invalidateQueries({ queryKey: keys.cases }),
    ])
}

export function useApproveTask(caseId: string) {
  const refresh = useRefreshCase(caseId)
  return useMutation({
    mutationFn: (taskId: string) => apiFetch(`/tasks/${taskId}/approve`, { method: 'POST' }),
    onSettled: refresh, // also after a 409: show the up-to-date state
  })
}

export function useRejectTask(caseId: string) {
  const refresh = useRefreshCase(caseId)
  return useMutation({
    mutationFn: ({ taskId, reason }: { taskId: string; reason?: string }) =>
      apiFetch(`/tasks/${taskId}/reject`, { method: 'POST', body: JSON.stringify({ reason: reason || null }) }),
    onSettled: refresh,
  })
}

/** An AI draft of the message to the applicant for an approved task. Nothing is stored. */
export function useDraftMessage() {
  return useMutation({
    mutationFn: (taskId: string) => apiFetch<Draft>(`/tasks/${taskId}/draft-message`, { method: 'POST' }),
  })
}

/** The original PDF, fetched with the sign-in token; cached while the page is open. */
export function useDocumentPdf(documentId: string | undefined) {
  return useQuery({
    queryKey: ['pdf', documentId],
    enabled: !!documentId,
    staleTime: Infinity,
    queryFn: async () => {
      const response = await fetch(`/api/documents/${documentId}/file`, { headers: authHeader() })
      if (!response.ok) throw new ApiError(response.status, 'Could not load the document')
      return response.blob()
    },
  })
}

export type UploadFile = { file: File; docType: string }

function formData(files: UploadFile[], extra: Record<string, string> = {}) {
  const fd = new FormData()
  for (const [k, v] of Object.entries(extra)) fd.append(k, v)
  for (const { file, docType } of files) {
    fd.append('files', file)
    fd.append('doc_types', docType)
  }
  return fd
}

export function useCreateCase() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: { fields: Record<string, string>; files: UploadFile[] }) =>
      apiFetch<CaseCreated>('/cases', {
        method: 'POST',
        body: formData(input.files, { application_fields: JSON.stringify(input.fields) }),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.cases }),
  })
}

export function useUploadDocuments(caseId: string) {
  const refresh = useRefreshCase(caseId)
  return useMutation({
    mutationFn: (files: UploadFile[]) =>
      apiFetch<CaseCreated>(`/cases/${caseId}/documents`, { method: 'POST', body: formData(files) }),
    onSuccess: refresh,
  })
}

export function useSystemStats() {
  return useQuery({
    queryKey: ['system-stats'],
    queryFn: () => apiFetch<SystemStats>('/system/stats'),
    refetchInterval: 10_000,
  })
}
