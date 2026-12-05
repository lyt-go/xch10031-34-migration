/** 航次迁移与航空线索核实接口封装。业务拦截返回 HTTP 200 + { ok: false }，由调用方判断。 */
import { fetchJson, request } from './client'

export type AnyRecord = Record<string, any>

export interface MigrationState extends AnyRecord {
  ok?: boolean
  stage: 'idle' | 'scanned' | 'applied' | string
  switch_open: boolean
  scan: AnyRecord | null
  latest_receipt: AnyRecord | null
  receipt_count: number
  legacy_source_count: number
  links_total: number
  link_counts: Record<string, number>
  verification_count: number
  reception_count: number
  audit?: AnyRecord[]
}

export interface ResolveResult extends AnyRecord {
  ok: boolean
  resolved: boolean
  resolution: string
  reason: string
  message: string
  anchor: AnyRecord | null
  primary_link: AnyRecord | null
  target: AnyRecord | null
  candidates: AnyRecord[]
  other_same_number_links: AnyRecord[]
  original_target_protected: boolean
  warning: string
}

async function postJson<T = AnyRecord>(path: string, body: unknown = {}): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body ?? {}),
  })
  const data = (await response.json().catch(() => ({}))) as AnyRecord
  if (!response.ok) {
    throw new Error(String(data?.message ?? `请求失败（${response.status}）`))
  }
  return data as T
}

function query(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

export const voyageApi = {
  state: () => fetchJson<MigrationState>('/api/voyage-migration/state'),
  dashboardAviation: () => fetchJson<{ items: AnyRecord[]; state: MigrationState }>(
    '/api/voyage-migration/dashboard/aviation',
  ),

  migrate: (actor = '张守山', remark?: string) =>
    postJson('/api/voyage-migration/migrate', { actor, remark }),
  scan: (actor = '迁移管理员') => postJson('/api/voyage-migration/scan', { actor }),
  apply: (actor = '迁移管理员') => postJson('/api/voyage-migration/apply', { actor }),
  setSwitch: (open: boolean, actor = '值守席') =>
    postJson('/api/voyage-migration/switch', { open, actor }),

  listLinks: (params: { status?: string; old_ref?: string; unit?: string; fire_report_id?: number } = {}) =>
    fetchJson<{ items: AnyRecord[]; total: number }>(`/api/voyage-migration/links${query(params)}`),
  getLink: (linkId: string) =>
    fetchJson<{ link: AnyRecord; target: AnyRecord | null }>(
      `/api/voyage-migration/links/${encodeURIComponent(linkId)}`,
    ),
  addAssociation: (body: AnyRecord) => postJson('/api/voyage-migration/associations', body),
  addEvidence: (linkId: string, body: AnyRecord) =>
    postJson(`/api/voyage-migration/links/${encodeURIComponent(linkId)}/evidence`, body),
  confirmLink: (linkId: string, body: AnyRecord = {}) =>
    postJson(`/api/voyage-migration/links/${encodeURIComponent(linkId)}/confirm`, body),

  listReceipts: () => fetchJson<{ items: AnyRecord[]; total: number }>('/api/voyage-migration/receipts'),
  listVerifications: (fireReportId?: number) =>
    fetchJson<{ items: AnyRecord[]; total: number }>(
      `/api/voyage-migration/verifications${query({ fire_report_id: fireReportId })}`,
    ),
  listReceptions: (fireReportId?: number) =>
    fetchJson<{ items: AnyRecord[]; total: number }>(
      `/api/voyage-migration/receptions${query({ fire_report_id: fireReportId })}`,
    ),

  resolveOldLink: (oldRef: string, fireReportId?: number) =>
    fetchJson<ResolveResult>(
      `/api/voyage-migration/old-link/resolve${query({ old_ref: oldRef, fire_report_id: fireReportId })}`,
    ),

  fireReception: (fireId: number) =>
    fetchJson<AnyRecord>(`/api/fire-report/${fireId}/reception`),
  appendReception: (fireId: number, body: AnyRecord) =>
    postJson(`/api/fire-report/${fireId}/reception`, body),
  verifyFire: (fireId: number, body: AnyRecord) =>
    postJson<AnyRecord>(`/api/fire-report/${fireId}/aviation-verify`, body),
}
