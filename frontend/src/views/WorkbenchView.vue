<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <section v-if="isAccident" class="reopen-panel" data-testid="reopen-panel">
      <header class="reopen-head">
        <h3>事故重开 · 整改复开回执</h3>
        <p class="page-desc">
          已撤回事故由值班员凭新材料办理重开，回执须带理由；重开保持同一笔真实事故，
          已核验的排查不会退回未办。
        </p>
      </header>
      <p class="status-legend">
        <span v-for="receipt in receipts" :key="receipt.id" class="legend-item" :data-testid="`receipt-${receipt.receipt_no}`">
          {{ receipt.receipt_no }} · {{ receipt.status }} · {{ receipt.reason }}
        </span>
      </p>
      <article v-for="snapshot in reopenSnapshots" :key="snapshot.accident_id" class="reopen-card" :data-testid="`reopen-${snapshot.accident_id}`">
        <div class="reopen-summary">
          <strong>事故 #{{ snapshot.accident_id }}</strong>
          <span>当前状态：{{ snapshot.status }}</span>
          <span>重开：{{ snapshot.reopened ? '已生效' : snapshot.reopen_initiated ? '办理中' : '未发起' }}</span>
          <span>待排查：{{ snapshot.pending_reasons.length }} 项</span>
          <span>已核验：{{ snapshot.verified_reasons.length }} 项</span>
          <button class="link" type="button" @click="reconcileSnapshot(snapshot)">核对回执与验收</button>
        </div>
        <p v-if="snapshot.receipt" class="reopen-receipt">
          回执 {{ snapshot.receipt.receipt_no }}：{{ snapshot.receipt.conclusion || snapshot.receipt.reason }}
          <span v-if="snapshot.receipt.return_reason">（退回理由：{{ snapshot.receipt.return_reason }}）</span>
        </p>
        <ul class="reopen-items">
          <li v-for="item in snapshot.reasons" :key="item.id" :data-testid="`reopen-item-${item.id}`">
            <span class="tag">{{ item.source }}</span>
            <span>{{ item.reason }}</span>
            <span class="muted">{{ item.status }}</span>
            <button class="link" type="button" :disabled="item.status !== '待排查'" @click="progressItem(snapshot.accident_id, item)">着手排查</button>
            <button class="link" type="button" :disabled="item.status === '已核验' || item.status === '已撤销'" @click="verifyItem(snapshot.accident_id, item)">核验</button>
          </li>
        </ul>
      </article>
    </section>

    <div v-if="actionDialog" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ actionDialog.action }} · {{ meta.entity }} #{{ actionDialog.row.id }}</h3>
        <p class="page-desc">{{ actionHint(actionDialog.action) }}</p>
        <label v-if="actionNeedsReason(actionDialog.action)" class="create-field">
          <span>理由（必填）</span>
          <textarea v-model="actionDialog.reason" data-testid="action-reason" rows="3" required />
        </label>
        <label v-if="actionDialog.action === '事故重开' || actionDialog.action === '补报新原因'" class="create-field">
          <span>新材料带来的遗漏原因（每行一项，可留空）</span>
          <textarea v-model="actionDialog.newReasons" data-testid="action-new-reasons" rows="3" />
        </label>
        <label v-if="actionDialog.action === '复核通过'" class="create-field">
          <span>复核结论</span>
          <input v-model="actionDialog.conclusion" data-testid="action-conclusion" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="actionDialog = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="acting">确认办理</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadAccidentReopen,
  loadReceipts,
  moduleMeta,
  progressReopenItem,
  reconcileAccident,
  runAction as applyAction,
  verifyReopenItem,
} from '@/api/backend-service'
import type { AccidentReopenSnapshot, ReopenItem, ReopenReceipt } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

type ActionDialog = {
  action: string
  row: EntryRow
  reason: string
  newReasons: string
  conclusion: string
}

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const isAccident = meta.key === 'accident_log'
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const receipts = ref<ReopenReceipt[]>([])
const reopenSnapshots = ref<AccidentReopenSnapshot[]>([])
const actionDialog = ref<ActionDialog | null>(null)
const acting = ref(false)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter(
      (row) => row.status === (isAccident ? '已结案' : meta.statuses[meta.statuses.length - 1]),
    ).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  if (isAccident && ACTION_WITH_INPUT.has(action)) {
    actionDialog.value = { action, row, reason: '', newReasons: '', conclusion: '' }
    return
  }
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

const ACTION_WITH_INPUT = new Set(['事故重开', '补报新原因', '复核通过', '退回复核', '结案'])

function actionNeedsReason(action: string) {
  return action === '事故重开' || action === '补报新原因' || action === '退回复核'
}

function actionHint(action: string) {
  if (action === '事故重开') return '已撤回事故凭新材料重开，理由会写入整改复开回执；同一理由重试不会重复生成待办。'
  if (action === '补报新原因') return '复核中补报新材料带来的遗漏原因，单独形成复开责任，旧排查状态不受影响。'
  if (action === '复核通过') return '回执生效后事故进入已重开，班组从待排查的原因实际着手续办。'
  if (action === '退回复核') return '退回后事故仍在复核环节，退回者可按实际状态续办。'
  if (action === '结案') return '有未核验原因时不能结案，会返回实际状态与可续办动作。'
  return ''
}

async function submitAction() {
  if (!actionDialog.value) return
  const dialog = actionDialog.value
  acting.value = true
  errorMessage.value = ''
  try {
    const values: Record<string, unknown> = { operator: '值班员' }
    if (dialog.reason) values.reason = dialog.reason
    if (dialog.action === '复核通过') values.conclusion = dialog.conclusion
    values.new_reasons = dialog.newReasons
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
    const result = await applyAction(meta.key, Number(dialog.row.id), dialog.action, values)
    if (!result.ok) throw new Error(result.message)
    actionDialog.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    acting.value = false
  }
}

async function reconcileSnapshot(snapshot: AccidentReopenSnapshot) {
  errorMessage.value = ''
  try {
    const payload = await reconcileAccident(snapshot.accident_id)
    if (!payload.ok) throw new Error(payload.message)
    snapshot.reasons = payload.reasons
    snapshot.pending_reasons = payload.pending_reasons
    snapshot.verified_reasons = payload.verified_reasons
    snapshot.reopened = payload.reopened
    snapshot.conclusion = payload.conclusion
    await loadReopenPanel()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核对失败'
  }
}

async function progressItem(accidentId: number, item: ReopenItem) {
  await submitItem(() => progressReopenItem(accidentId, item.id, item.reason))
}

async function verifyItem(accidentId: number, item: ReopenItem) {
  await submitItem(() => verifyReopenItem(accidentId, item.id, item.reason))
}

async function submitItem(call: () => Promise<{ ok: boolean; message: string }>) {
  errorMessage.value = ''
  try {
    const payload = await call()
    if (!payload.ok) throw new Error(payload.message)
    await loadReopenPanel()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '原因待办办理失败'
  }
}

async function loadReopenPanel() {
  if (!isAccident) return
  try {
    const receiptPayload = await loadReceipts()
    receipts.value = receiptPayload.items
    // 只展示发生过重开办理的事故，避免把所有普通事故都铺成重开卡片。
    const candidates = rows.value.filter((row) => Boolean(row['复开回执']))
    const snapshots = await Promise.all(
      candidates.map((row) => loadAccidentReopen(Number(row.id))),
    )
    reopenSnapshots.value = snapshots.filter((snapshot) => snapshot.ok)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '事故重开面板读取失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    await loadReopenPanel()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
