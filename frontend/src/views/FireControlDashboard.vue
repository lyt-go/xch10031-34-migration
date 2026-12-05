<template>
  <section class="page">
    <header class="page-head">
      <div>
        <h2>防火指挥数据链路</h2>
        <p class="page-desc">跨模块数据全景视图，展示监测→发现→扑救→灾后的完整业务链路。</p>
      </div>
      <button class="btn" @click="reload" :disabled="state === 'loading'">刷新</button>
    </header>

    <p v-if="state === 'error'" role="alert">数据链路暂时无法读取。 <button class="btn" @click="reload">重试</button></p>
    <p v-else-if="state === 'loading'" role="status">正在加载数据链路…</p>

    <!-- 概览卡片 -->
    <div v-if="state === 'ready'" class="stat-row">
      <article v-for="card in overviewCards" :key="card.label" class="stat-card">
        <span class="stat-label">{{ card.label }}</span>
        <strong class="stat-value">{{ card.value }}</strong>
        <small class="stat-detail">{{ card.detail }}</small>
      </article>
    </div>

    <!-- 链路详情 -->
    <div v-if="state === 'ready'" class="chains-grid">
      <section v-for="chain in chains" :key="chain.name" class="chain-card">
        <h3 class="chain-title">{{ chain.name }}</h3>
        <p class="chain-desc">{{ chain.desc }}</p>
        <div class="chain-steps">
          <div
            v-for="(step, i) in chain.steps"
            :key="step.module"
            class="chain-step"
            :class="{ 'step-active': step.pending > 0, 'step-abnormal': step.abnormal > 0 }"
          >
            <div class="step-connector" v-if="i > 0">
              <span class="connector-line"></span>
              <span class="connector-arrow">→</span>
            </div>
            <div class="step-box">
              <div class="step-label">{{ step.label }}</div>
              <div class="step-stats">
                <span class="step-total">共{{ step.total }}</span>
                <span v-if="step.pending" class="step-pending">待{{ step.pending }}</span>
                <span v-if="step.abnormal" class="step-abnormal-tag">异{{ step.abnormal }}</span>
              </div>
              <div v-if="step.cross_ref_count" class="step-cross">🔗 跨模块引用: {{ step.cross_ref_count }}</div>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- 跨模块引用详情 -->
    <div v-if="state === 'ready'" class="cross-ref-section">
      <h3 class="section-title">跨模块数据引用详情</h3>
      <div v-for="(value, key) in crossRefs" :key="key" class="cross-module">
        <h4 class="cross-module-title">{{ value.label }}（引用数: {{ value.ref_count }}）</h4>
        <div class="cross-items">
          <div v-for="item in value.items.slice(0, 5)" :key="item.id" class="cross-item">
            <span class="cross-item-id">#{item.id}</span>
            <span class="cross-item-status" :class="item.status">{{ item.status }}</span>
            <div class="cross-item-refs">
              <span v-for="(refIds, refModule) in item.cross_refs" :key="refModule" class="cross-ref-tag">
                {{ moduleLabel(refModule) }} × {{ refIds.length }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 航次迁移定位：火情的航空来源原链接状态 -->
    <div v-if="state === 'ready'" class="cross-ref-section" data-testid="dashboard-aviation-section">
      <h3 class="section-title">航空链路 · 航次迁移定位</h3>
      <p class="section-desc">
        火情报告上的“航空巡护N号”旧引用按原目标查证；同号但归属不同单位的补报航次并列提示，不改指原始历史点位。
      </p>
      <div v-if="aviationItems.length" class="aviation-cards">
        <article v-for="item in aviationItems" :key="item.fire_report_id" class="aviation-card" :data-testid="`dashboard-aviation-${item.fire_report_id}`">
          <div class="aviation-head">
            <span class="cross-item-id">{{ item.fire_code }}</span>
            <span class="cross-item-status" :class="item.fire_status">{{ item.fire_status }}</span>
            <span class="aviation-old-ref">看板原链接：{{ item.old_ref }}</span>
            <span class="aviation-badge" :class="aviationBadgeClass(item)">
              {{ aviationBadgeText(item) }}
            </span>
          </div>
          <p class="aviation-location">火点：{{ item.fire_location }}</p>
          <div v-if="item.target" class="aviation-target">
            原航空目标：{{ item.target.任务编号 }}（#{{ item.target.id }}）· {{ item.target.归属单位 || '单位未登记' }}
            <template v-if="item.primary_link?.历史点位">｜历史点位 {{ item.primary_link.历史点位 }}</template>
          </div>
          <p v-if="item.reason" class="aviation-reason">{{ item.reason }}</p>
          <p v-if="item.other_same_number?.length" class="aviation-other">
            ⚠ 另有 {{ item.other_same_number.length }} 条同号他单位关联（如
            {{ item.other_same_number.map((c: any) => `${c.link_id}·${c.归属单位 || '单位缺失'}·${c.status}`).join('；') }}），仅并列展示，未改指本火情原链接。
          </p>
          <div class="aviation-actions">
            <button class="btn" type="button" :data-testid="`dashboard-trace-${item.fire_report_id}`" @click="openMigrationTrace(item)">
              查证原链接 / 迁移工作台
            </button>
            <button class="btn ghost" type="button" @click="router.push('/aerial_patrol')">打开航空巡护清单</button>
          </div>
        </article>
      </div>
      <p v-else class="empty-state">暂无带航空来源引用的火情。</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchJson } from '@/api/client'
import { voyageApi, type AnyRecord } from '@/api/voyage'
import { MODULE_BY_KEY } from '@/data/modules'

const router = useRouter()

interface StepInfo {
  module: string
  label: string
  total: number
  pending: number
  abnormal: number
  cross_ref_count: number
}

interface ChainInfo {
  name: string
  desc: string
  step_count: number
  cross_refs: number
  steps: StepInfo[]
}

interface LinkOverview {
  chains: ChainInfo[]
}

interface CrossRefItem {
  id: number
  status: string
  label: string
  cross_refs: Record<string, number[]>
}

interface CrossRefModule {
  label: string
  ref_count: number
  items: CrossRefItem[]
}

interface CrossRefs {
  [module: string]: CrossRefModule
}

const state = ref<'loading' | 'ready' | 'error'>('loading')
const chains = ref<ChainInfo[]>([])
const crossRefs = ref<CrossRefs>({})
const aviationItems = ref<AnyRecord[]>([])

function openMigrationTrace(item: AnyRecord) {
  void router.push({
    path: '/migration',
    query: { old: String(item.old_ref ?? '航空巡护3号'), fire: String(item.fire_report_id ?? 2) },
  })
}

function aviationBadgeText(item: AnyRecord): string {
  if (item.primary_link?.status === '已确认') return '迁移回执已定位原航次'
  if (item.resolved) return '原数字记录可查·待迁移关联'
  return '待核对/未确认'
}

function aviationBadgeClass(item: AnyRecord): string {
  return item.primary_link?.status === '已确认' || item.resolved ? 'aviation-ok' : 'aviation-warn'
}

const overviewCards = computed(() => {
  const totalChains = chains.value.length
  const totalCrossRefs = chains.value.reduce((sum, c) => sum + c.cross_refs, 0)
  const totalPending = chains.value.reduce((sum, c) => sum + c.steps.reduce((s, step) => s + step.pending, 0), 0)
  const totalAbnormal = chains.value.reduce((sum, c) => sum + c.steps.reduce((s, step) => s + step.abnormal, 0), 0)
  return [
    { label: '数据链路', value: totalChains, detail: '组跨模块业务链' },
    { label: '跨模块引用', value: totalCrossRefs, detail: '条数据关联' },
    { label: '待处理事项', value: totalPending, detail: '项待处理任务' },
    { label: '异常记录', value: totalAbnormal, detail: '条异常需要关注' },
  ]
})

function moduleLabel(key: string): string {
  const meta = MODULE_BY_KEY.get(key)
  return meta ? meta.name : key
}

async function reload() {
  state.value = 'loading'
  try {
    const [overviewData, crossData, aviationData] = await Promise.all([
      fetchJson<LinkOverview>('/api/dashboard/link-overview'),
      fetchJson<CrossRefs>('/api/dashboard/cross-refs'),
      voyageApi.dashboardAviation().catch(() => ({ items: [] as AnyRecord[] })),
    ])
    chains.value = overviewData.chains
    crossRefs.value = crossData
    aviationItems.value = aviationData.items ?? []
    state.value = 'ready'
  } catch {
    state.value = 'error'
  }
}
onMounted(reload)
</script>

<style scoped>
.chains-grid {
  display: flex;
  flex-direction: column;
  gap: 24px;
  margin-top: 24px;
}

.chain-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 16px 20px;
}

.chain-title {
  font-size: 16px;
  font-weight: 600;
  color: #1a1a2e;
  margin: 0 0 4px;
}

.chain-desc {
  font-size: 13px;
  color: #666;
  margin: 0 0 16px;
}

.chain-steps {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 0;
}

.chain-step {
  display: flex;
  align-items: flex-start;
}

.step-connector {
  display: flex;
  flex-direction: column;
  align-items: center;
  margin: 0 8px;
  padding-top: 20px;
}

.connector-line {
  width: 2px;
  height: 16px;
  background: var(--border);
}

.connector-arrow {
  font-size: 18px;
  font-weight: bold;
  color: var(--primary);
}

.step-box {
  background: #f5f7fa;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 10px 14px;
  min-width: 120px;
}

.step-active {
  .step-box {
    background: #fff7e6;
    border-color: #faad14;
  }
}

.step-abnormal {
  .step-box {
    background: #fff1f0;
    border-color: #ff4d4f;
  }
}

.step-label {
  font-size: 13px;
  font-weight: 600;
  color: #333;
  margin-bottom: 6px;
}

.step-stats {
  display: flex;
  gap: 8px;
  font-size: 12px;
}

.step-total { color: #666; }
.step-pending { color: #faad14; }
.step-abnormal-tag { color: #ff4d4f; }

.step-cross {
  font-size: 11px;
  color: var(--primary);
  margin-top: 4px;
}

.stat-detail {
  display: block;
  font-size: 12px;
  color: #888;
  font-weight: normal;
  margin-top: 2px;
}

.cross-ref-section {
  margin-top: 32px;
}

.section-title {
  font-size: 16px;
  font-weight: 600;
  color: #1a1a2e;
  margin-bottom: 16px;
}

.cross-module {
  margin-bottom: 16px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 16px;
}

.cross-module-title {
  font-size: 14px;
  font-weight: 600;
  margin: 0 0 8px;
  color: #333;
}

.cross-items {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cross-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  background: #fafafa;
  border-radius: 4px;
  font-size: 13px;
}

.cross-item-id {
  color: var(--primary);
  font-weight: 600;
}

.cross-item-status {
  padding: 1px 6px;
  border-radius: 3px;
  font-size: 12px;
  background: #e8f4fd;
  color: #096dd9;
}

.cross-item-refs {
  display: flex;
  gap: 6px;
  margin-left: auto;
  flex-wrap: wrap;
}

.cross-ref-tag {
  padding: 2px 8px;
  border-radius: 10px;
  background: #e6f7ff;
  color: var(--primary);
  font-size: 11px;
}

.section-desc {
  font-size: 13px;
  color: #666;
  margin: -8px 0 14px;
  line-height: 1.6;
}

.aviation-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
  gap: 12px;
}

.aviation-card {
  background: #fff;
  border: 1px solid var(--border);
  border-left: 4px solid #175849;
  border-radius: 8px;
  padding: 12px 16px;
}

.aviation-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13px;
}

.aviation-old-ref {
  color: #333;
  font-weight: 600;
}

.aviation-badge {
  margin-left: auto;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
}

.aviation-ok {
  background: #e6f4ea;
  color: #166534;
}

.aviation-warn {
  background: #fff3e0;
  color: #9a6700;
}

.aviation-location,
.aviation-target,
.aviation-reason,
.aviation-other {
  font-size: 13px;
  line-height: 1.7;
  margin: 8px 0 0;
  color: #333;
}

.aviation-reason {
  color: #b42318;
}

.aviation-other {
  color: #9a6700;
  background: #fff7e6;
  border-radius: 6px;
  padding: 6px 10px;
}

.aviation-actions {
  display: flex;
  gap: 8px;
  margin-top: 12px;
  flex-wrap: wrap;
}
</style>