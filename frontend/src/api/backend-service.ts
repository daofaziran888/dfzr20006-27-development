import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  values: Record<string, unknown> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, ...values }),
  })
  return await response.json()
}

export type ReopenItem = {
  id: number
  reason: string
  原因?: string
  source: string
  status: string
  pending: boolean
  verified: boolean
  hazard_id?: number | null
  verify_id?: number | null
  conclusion?: string
}

export type ReopenReceipt = {
  id: number
  receipt_no: string
  status: string
  reason: string
  conclusion?: string
  return_reason?: string
  operator?: string
  created_at?: string
}

export type AccidentReopenSnapshot = {
  ok: boolean
  accident_id: number
  status: string
  reopen_initiated: boolean
  reopened: boolean
  receipt: ReopenReceipt | null
  receipts: ReopenReceipt[]
  reasons: ReopenItem[]
  pending_reasons: string[]
  verified_reasons: string[]
  unverified_items: ReopenItem[]
  all_verified: boolean
  allowed_actions: string[]
  conclusion?: string
  issues?: string[]
  message?: string
}

export async function loadAccidentReopen(accidentId: number): Promise<AccidentReopenSnapshot> {
  const response = await request(`/api/cross/accident-reopen/${accidentId}`)
  if (!response.ok) throw new Error('事故重开状态读取失败')
  return await response.json()
}

export async function reconcileAccident(accidentId: number): Promise<AccidentReopenSnapshot> {
  const response = await request(`/api/cross/accident-reopen/${accidentId}/reconcile`)
  if (!response.ok) throw new Error('事故重开核对失败')
  return await response.json()
}

export async function loadReceipts(): Promise<{ items: ReopenReceipt[]; total: number }> {
  const response = await request('/api/cross/accident-reopen-receipts')
  if (!response.ok) throw new Error('整改复开回执读取失败')
  return await response.json()
}

export async function loadHazardReopen(hazardId: number): Promise<Record<string, unknown>> {
  const response = await request(`/api/cross/hazard-reopen/${hazardId}`)
  if (!response.ok) throw new Error('隐患复开核对失败')
  return await response.json()
}

export async function progressReopenItem(
  accidentId: number,
  itemId: number,
  reason: string,
): Promise<ReopenItemResult> {
  const response = await request(`/api/cross/accident-reopen/${accidentId}/items/progress`, {
    method: 'POST',
    body: JSON.stringify({ item_id: itemId, reason, operator: '班组' }),
  })
  return await response.json()
}

export async function verifyReopenItem(
  accidentId: number,
  itemId: number,
  reason: string,
): Promise<ReopenItemResult> {
  const response = await request(`/api/cross/accident-reopen/${accidentId}/items/verify`, {
    method: 'POST',
    body: JSON.stringify({ item_id: itemId, reason, operator: '值班员' }),
  })
  return await response.json()
}

export type ReopenItemResult = {
  ok: boolean
  message: string
  item?: ReopenItem
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
