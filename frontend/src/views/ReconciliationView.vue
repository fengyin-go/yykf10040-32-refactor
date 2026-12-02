<template>
  <section class="page" data-module="material_reconciliation">
    <header class="page-head">
      <div>
        <h2>材料对账</h2>
        <p class="page-desc">
          按到货编号取对账账页：每张账页冻结一个可追查时点的总量与进退明细，
          业务提交始终回查当前已确认账面，旧账页只读留痕、不作放行依据。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-take" type="button" @click="openTake">取对账文件</button>
        <button class="btn" data-testid="open-receipt" type="button" @click="openReceipt">补传签收回执</button>
        <button class="btn" data-testid="export" type="button" @click="exportList">导出账页清单</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">账页总数</span>
        <strong class="stat-value">{{ total }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">当前批次</span>
        <strong class="stat-value">{{ batchCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">外端实领合计</span>
        <strong class="stat-value">{{ releasedTotal }}</strong>
      </article>
    </div>

    <form class="filter-bar" @submit.prevent="reload(1)">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in fields" :key="column">{{ column }}</th>
          <th>复核操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row['账页编号']" :data-testid="'row-' + row['账页编号']">
          <td v-for="column in fields" :key="column">{{ row[column as keyof ReconciliationRow] ?? '—' }}</td>
          <td class="row-actions">
            <button class="link" type="button" :data-testid="'review-' + row['账页编号']" @click="review(row)">
              复核明细
            </button>
            <button class="link" type="button" :data-testid="'download-' + row['账页编号']" @click="downloadOne(row)">
              下载账页
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="fields.length + 1" class="empty-state">暂无对账账页，可先按到货编号取对账文件</td>
        </tr>
      </tbody>
    </table></div>

    <footer class="page-foot">
      <span>共 {{ total }} 张账页，第 {{ page }} / {{ totalPages }} 页</span>
      <span class="pager">
        <button class="btn" type="button" :disabled="page <= 1" data-testid="prev-page" @click="reload(page - 1)">
          上一页
        </button>
        <button
          class="btn"
          type="button"
          :disabled="page >= totalPages"
          data-testid="next-page"
          @click="reload(page + 1)"
        >
          下一页
        </button>
      </span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <div v-if="showTake" class="modal-backdrop" data-testid="take-modal">
      <form class="modal" @submit.prevent="submitTake">
        <h3>取对账文件</h3>
        <label class="create-field">
          <span>到货编号</span>
          <input v-model="takeForm.到货编号" list="batch-options" data-testid="take-batch" required />
          <datalist id="batch-options">
            <option v-for="batch in batches" :key="batch.批次" :value="batch.批次">
              {{ batch.材料名称 }}｜账面余 {{ batch.账面余量 }}｜可另领 {{ batch.可另领量 }}
            </option>
          </datalist>
        </label>
        <p v-if="takeHint" class="page-desc">{{ takeHint }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showTake = false">取消</button>
          <button class="btn primary" data-testid="submit-take" type="submit" :disabled="busy">
            {{ busy ? '提交中…' : '生成账页' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showReceipt" class="modal-backdrop" data-testid="receipt-modal">
      <form class="modal" @submit.prevent="submitReceipt">
        <h3>补传外端签收回执</h3>
        <label v-for="field in receiptFields" :key="field.key" class="create-field">
          <span>{{ field.label }}</span>
          <input
            v-model="receiptForm[field.key]"
            :data-testid="'receipt-' + field.key"
            :required="field.required"
            :type="field.type"
          />
        </label>
        <p class="page-desc">同一签收凭证重复提交只落账一次，回执丢失重传不会重复扣量。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showReceipt = false">取消</button>
          <button class="btn primary" data-testid="submit-receipt" type="submit" :disabled="busy">
            {{ busy ? '提交中…' : '回执入账' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="detail" class="modal-backdrop" data-testid="detail-modal" @click.self="detail = null">
      <div class="modal modal-wide">
        <h3>账页 {{ detail.账页编号 }} 复核</h3>
        <p class="page-desc">
          生成时点：{{ detail.生成时点 }}｜账面余量 {{ detail.账面余量 }}｜
          外端实领 {{ detail.外端实领量 }}｜实际可另办 {{ detail.实际可另办量 }}
        </p>
        <h4>实际采用的进场明细</h4>
        <table class="data-table">
          <thead>
            <tr><th>记录id</th><th>登记编号</th><th>材料名称</th><th>进场数量</th><th>状态</th><th>采用</th></tr>
          </thead>
          <tbody>
            <tr v-for="line in detail.进场明细" :key="String(line.记录id)">
              <td>{{ line.记录id }}</td>
              <td>{{ line.登记编号 }}</td>
              <td>{{ line.材料名称 }}</td>
              <td>{{ line.进场数量 }}</td>
              <td>{{ line.状态 }}</td>
              <td>{{ line.采用 ? '是' : '否' }}</td>
            </tr>
          </tbody>
        </table>
        <h4>实际采用的退场明细</h4>
        <table class="data-table">
          <thead>
            <tr><th>记录id</th><th>登记编号</th><th>材料名称</th><th>退场数量</th><th>状态</th><th>采用</th></tr>
          </thead>
          <tbody>
            <tr v-for="line in detail.退场明细" :key="String(line.记录id)">
              <td>{{ line.记录id }}</td>
              <td>{{ line.登记编号 }}</td>
              <td>{{ line.材料名称 }}</td>
              <td>{{ line.退场数量 }}</td>
              <td>{{ line.状态 }}</td>
              <td>{{ line.采用 ? '是' : '否' }}</td>
            </tr>
          </tbody>
        </table>
        <h4>已入账放行回执</h4>
        <table class="data-table">
          <thead>
            <tr><th>签收凭证</th><th>签收数量</th><th>签收时间</th><th>入账时间</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in detail.放行回执" :key="item.签收凭证">
              <td>{{ item.签收凭证 }}</td>
              <td>{{ item.签收数量 }}</td>
              <td>{{ item.签收时间 }}</td>
              <td>{{ item.入账时间 }}</td>
            </tr>
            <tr v-if="!detail.放行回执.length">
              <td colspan="4" class="empty-state">暂无外端回执</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn primary" type="button" @click="detail = null">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  RECONCILIATION_FIELDS,
  downloadSnapshot,
  downloadSnapshotList,
  getSnapshot,
  listBatches,
  listSnapshots,
  recordReceipt,
  takeSnapshot,
} from '@/api/reconciliation-service'
import type { BatchReading, ReconciliationRow } from '@/api/reconciliation-service'

const fields = RECONCILIATION_FIELDS
const filterFields = fields.slice(0, 3)
const pageSize = 20

const rows = ref<ReconciliationRow[]>([])
const batches = ref<BatchReading[]>([])
const total = ref(0)
const page = ref(1)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const batchCount = computed(() => batches.value.length)
const releasedTotal = computed(() =>
  batches.value.reduce((sum, item) => sum + item.外端实领量, 0),
)
const filters = ref<Record<string, string>>({})
const errorMessage = ref('')
const busy = ref(false)
const detail = ref<ReconciliationRow | null>(null)

const showTake = ref(false)
const takeForm = ref({ 到货编号: '' })
const takeHint = ref('')
const showReceipt = ref(false)
const receiptForm = ref<Record<string, string>>({
  登记编号: '',
  签收凭证: '',
  签收数量: '',
  材料名称: '',
  退场单登记编号: '',
  签收时间: '',
})
const receiptFields = [
  { key: '登记编号', label: '到货编号（批次）', required: true, type: 'text' },
  { key: '签收凭证', label: '签收凭证', required: true, type: 'text' },
  { key: '签收数量', label: '签收数量', required: true, type: 'number' },
  { key: '材料名称', label: '材料名称（可选）', required: false, type: 'text' },
  { key: '退场单登记编号', label: '原退场单登记编号（可选）', required: false, type: 'text' },
  { key: '签收时间', label: '签收时间（可选）', required: false, type: 'text' },
]

function resetFilters() {
  filters.value = {}
  void reload(1)
}

async function reload(targetPage = page.value) {
  errorMessage.value = ''
  try {
    const payload = await listSnapshots(filters.value, targetPage, pageSize)
    rows.value = payload.items
    total.value = payload.total
    page.value = payload.page
    batches.value = await listBatches()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '账页读取失败'
  }
}

function openTake() {
  takeForm.value = { 到货编号: '' }
  takeHint.value = ''
  errorMessage.value = ''
  showTake.value = true
  void listBatches()
    .then((items) => {
      batches.value = items
    })
    .catch(() => undefined)
}

async function submitTake() {
  busy.value = true
  errorMessage.value = ''
  try {
    const snapshot = await takeSnapshot(takeForm.value.到货编号.trim())
    takeHint.value = `已生成 ${snapshot.账页编号}（V${snapshot.账页版本}），账面余量 ${snapshot.账面余量}，实际可另办 ${snapshot.实际可另办量}`
    showTake.value = false
    await reload(1)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '账页生成失败'
  } finally {
    busy.value = false
  }
}

function openReceipt() {
  receiptForm.value = {
    登记编号: '',
    签收凭证: '',
    签收数量: '',
    材料名称: '',
    退场单登记编号: '',
    签收时间: '',
  }
  errorMessage.value = ''
  showReceipt.value = true
}

async function submitReceipt() {
  busy.value = true
  errorMessage.value = ''
  try {
    const values = Object.fromEntries(
      Object.entries(receiptForm.value).filter(([, value]) => value.trim() !== ''),
    )
    const result = await recordReceipt({ ...values, 签收数量: Number(values.签收数量) })
    if (!result.ok) throw new Error(result.message)
    showReceipt.value = false
    await reload(page.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执入账失败'
  } finally {
    busy.value = false
  }
}

async function review(row: ReconciliationRow) {
  errorMessage.value = ''
  try {
    detail.value = await getSnapshot(row.账页编号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '账页复核失败'
  }
}

async function downloadOne(row: ReconciliationRow) {
  errorMessage.value = ''
  try {
    await downloadSnapshot(row.账页编号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '账页下载失败'
  }
}

async function exportList() {
  errorMessage.value = ''
  try {
    await downloadSnapshotList(filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '清单导出失败'
  }
}

onMounted(() => void reload(1))
</script>

<style scoped>
.modal-wide {
  width: min(880px, 100%);
  max-height: 88vh;
  overflow: auto;
}
.modal-wide h4 {
  margin: 14px 0 6px;
}
.pager {
  display: inline-flex;
  gap: 6px;
}
.pager .btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
