import { request } from './client'

export type ReconciliationRow = {
  账页编号: string
  到货编号: string
  材料名称: string
  账页版本: number
  生成时点: string
  已确认进场量: number
  账面退场量: number
  账面余量: number
  外端实领量: number
  实际可另办量: number
  进场明细: Array<Record<string, string | number | boolean>>
  退场明细: Array<Record<string, string | number | boolean>>
  放行回执: Array<Record<string, string | number>>
}

export type BatchReading = {
  批次: string
  材料名称: string
  已确认进场量: number
  账面退场量: number
  账面余量: number
  外端实领量: number
  可另领量: number
}

export const RECONCILIATION_FIELDS = [
  '到货编号',
  '材料名称',
  '账页版本',
  '生成时点',
  '账面余量',
  '外端实领量',
  '实际可另办量',
]

async function asJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail ?? '请求失败'
    throw new Error(String(detail))
  }
  return (await response.json()) as T
}

export async function listBatches(keyword = ''): Promise<BatchReading[]> {
  const query = new URLSearchParams()
  if (keyword) query.set('keyword', keyword)
  const response = await request(`/api/material-reconciliation/batches?${query}`)
  const payload = await asJson<{ items: BatchReading[] }>(response)
  return payload.items
}

export async function takeSnapshot(到货编号: string): Promise<ReconciliationRow> {
  const response = await request('/api/material-reconciliation/snapshots', {
    method: 'POST',
    body: JSON.stringify({ 到货编号 }),
  })
  const payload = await asJson<{ ok: boolean; message: string; entry: ReconciliationRow }>(response)
  return payload.entry
}

export async function listSnapshots(
  filters: Record<string, string> = {},
  page = 1,
  size = 20,
): Promise<{ items: ReconciliationRow[]; total: number; page: number; size: number }> {
  const query = new URLSearchParams(filters)
  query.set('page', String(page))
  query.set('size', String(size))
  const response = await request(`/api/material-reconciliation/snapshots?${query}`)
  return asJson(response)
}

export async function getSnapshot(账页编号: string): Promise<ReconciliationRow> {
  const response = await request(`/api/material-reconciliation/snapshots/${encodeURIComponent(账页编号)}`)
  return asJson(response)
}

export async function downloadSnapshot(账页编号: string): Promise<void> {
  const response = await request(
    `/api/material-reconciliation/snapshots/${encodeURIComponent(账页编号)}/export`,
  )
  if (!response.ok) throw new Error('账页导出失败')
  triggerDownload(await response.blob(), `reconciliation-${账页编号}.csv`)
}

export async function downloadSnapshotList(filters: Record<string, string> = {}): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/material-reconciliation/export?${query}`)
  if (!response.ok) throw new Error('账页清单导出失败')
  triggerDownload(await response.blob(), 'material_reconciliation.csv')
}

export async function recordReceipt(values: Record<string, string | number>): Promise<{
  ok: boolean
  message: string
  entry: Record<string, string | number>
}> {
  const response = await request('/api/material-reconciliation/receipts', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return asJson(response)
}

function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}
