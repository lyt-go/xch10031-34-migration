<template>
  <section class="page migration-page" data-testid="migration-view">
    <header class="page-head">
      <div>
        <h2>航次迁移与航空线索核实</h2>
        <p class="page-desc">
          把航空巡护存量的旧记录编号（航空巡护N号）与航次业务号（AERI-xxxx）关联到迁移回执与确认批次；
          火情报告凭回执定位原始航次，未确认同号链接只补证、不出无法判明航次的派核凭条。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="switch-toggle" type="button" @click="toggleSwitch">
          {{ state.switch_open ? '关闭切换窗口' : '开启切换窗口' }}
        </button>
        <button class="btn" data-testid="refresh-migration" type="button" @click="loadAll">刷新</button>
        <button class="btn primary" data-testid="migration-run" type="button" :disabled="busy" @click="runMigration">
          {{ busy ? '处理中…' : '执行航次迁移（签发回执）' }}
        </button>
      </div>
    </header>

    <p v-if="notice" class="flash" :class="notice.kind === 'ok' ? 'flash-ok' : 'flash-err'" role="status">
      {{ notice.text }}
    </p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">迁移阶段</span>
        <strong class="stat-value">{{ stageLabel(state.stage) }}</strong>
        <small class="stat-detail">切换窗口：{{ state.switch_open ? '开启中' : '已关闭' }}</small>
      </article>
      <article class="stat-card">
        <span class="stat-label">迁移回执 / 确认批次</span>
        <strong class="stat-value">{{ state.receipt_count }}</strong>
        <small class="stat-detail">{{ state.latest_receipt?.receipt_id ?? '尚未签发' }} · {{ state.latest_receipt?.batch_no ?? '—' }}</small>
      </article>
      <article class="stat-card">
        <span class="stat-label">航次关联</span>
        <strong class="stat-value">{{ state.links_total }}</strong>
        <small class="stat-detail">
          已确认 {{ state.link_counts['已确认'] ?? 0 }} · 待确认 {{ state.link_counts['待确认'] ?? 0 }} · 待核对 {{ state.link_counts['待核对'] ?? 0 }}
        </small>
      </article>
      <article class="stat-card">
        <span class="stat-label">核实派核凭条</span>
        <strong class="stat-value">{{ state.verification_count }}</strong>
        <small class="stat-detail">接报档案记录 {{ state.reception_count }} 条</small>
      </article>
    </div>

    <!-- 回执 -->
    <section v-if="state.latest_receipt" class="panel" data-testid="latest-receipt">
      <h3 class="panel-title">最新航次迁移回执</h3>
      <div class="receipt-grid">
        <div><span class="k">回执号</span><code>{{ state.latest_receipt.receipt_id }}</code></div>
        <div><span class="k">确认批次</span><code>{{ state.latest_receipt.batch_no }}</code></div>
        <div><span class="k">签发时间</span>{{ state.latest_receipt.issued_at }}</div>
        <div><span class="k">办理人</span>{{ state.latest_receipt.actor }}</div>
        <div class="receipt-msg">{{ state.latest_receipt.message }}</div>
      </div>
    </section>

    <!-- 旧链接查证 -->
    <section class="panel" data-testid="resolve-panel">
      <h3 class="panel-title">旧链接查证（按原目标核对，不猜同号）</h3>
      <form class="resolve-bar" @submit.prevent="doResolve">
        <label class="field">
          <span>旧记录编号</span>
          <input v-model="resolveRef" data-testid="resolve-old-ref" placeholder="航空巡护3号 / 3 / #3" />
        </label>
        <label class="field narrow">
          <span>锚定火情 ID</span>
          <input v-model.number="resolveFireId" data-testid="resolve-fire-id" type="number" min="1" placeholder="2" />
        </label>
        <button class="btn primary" data-testid="resolve-submit" type="submit">查证原链接</button>
      </form>

      <div v-if="trace" class="trace-result" data-testid="resolve-result">
        <div class="trace-head">
          <span class="badge" :class="trace.resolved ? 'badge-ok' : 'badge-warn'">{{ resolutionLabel(trace.resolution) }}</span>
          <strong>{{ trace.message }}</strong>
        </div>
        <p v-if="trace.reason" class="trace-reason" data-testid="resolve-reason">{{ trace.reason }}</p>
        <div v-if="trace.target" class="trace-target">
          <dl>
            <dt>原目标任务</dt><dd>{{ trace.target.任务编号 }}（aerial_patrol #{{ trace.target.id }}）</dd>
            <dt>归属单位</dt><dd>{{ trace.target.归属单位 || trace.primary_link?.归属单位 || '—' }}</dd>
            <dt>巡护区域 / 点位</dt><dd>{{ trace.target.巡护区域 }}｜{{ trace.primary_link?.历史点位 || trace.target.备注说明 || '—' }}</dd>
            <dt>机组 / 日期</dt><dd>{{ trace.target.飞行员 }}｜{{ trace.target.飞行日期 }}</dd>
          </dl>
        </div>
        <p v-if="trace.original_target_protected" class="protect-note" data-testid="protect-note">
          ✅ 已按火情档案原始数字引用锁定目标，另一单位同号航次仅并列展示，历史点位未被改指。
        </p>
        <p v-if="trace.warning" class="warn-note">{{ trace.warning }}</p>
        <div v-if="trace.candidates.length" class="candidate-table-wrap">
          <table class="data-table compact">
            <thead>
              <tr><th>关联</th><th>旧记录编号</th><th>归属单位</th><th>航次业务号</th><th>状态</th><th>目标</th><th>批次/回执</th></tr>
            </thead>
            <tbody>
              <tr v-for="c in trace.candidates" :key="c.link_id" :data-testid="`candidate-${c.link_id}`">
                <td>{{ c.link_id }}</td>
                <td>{{ c.旧记录编号 }}</td>
                <td>{{ c.归属单位 || '（单位缺失）' }}</td>
                <td>{{ c.航次业务号 || '—' }}</td>
                <td><span class="badge" :class="statusClass(c.status)">{{ c.status }}</span></td>
                <td>{{ c.target_任务编号 || (c.target_id ? `#${c.target_id}` : '未定位') }}</td>
                <td>{{ c.确认批次 || c.receipt_id || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <div class="two-col">
      <!-- 迁移关联清单 -->
      <section class="panel" data-testid="links-panel">
        <h3 class="panel-title">存量航次关联（{{ links.length }}）</h3>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr>
                <th>关联号</th><th>旧记录编号</th><th>归属单位</th><th>航次业务号</th><th>目标任务</th>
                <th>来源</th><th>状态</th><th>核对原因 / 批次</th><th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="link in links" :key="link.link_id" :data-testid="`link-row-${link.link_id}`">
                <td>{{ link.link_id }}</td>
                <td>{{ link.旧记录编号 }}</td>
                <td>{{ link.归属单位 || '（缺失）' }}</td>
                <td>{{ link.航次业务号 || '—' }}</td>
                <td>{{ link.target_任务编号 || (link.target_id ? `aerial#${link.target_id}` : '—') }}</td>
                <td>{{ link.来源 }}</td>
                <td><span class="badge" :class="statusClass(link.status)">{{ link.status }}</span></td>
                <td class="reason-cell">
                  <span v-if="link.核对原因" class="reason-text">{{ link.核对原因 }}</span>
                  <span v-else>{{ link.确认批次 || link.receipt_id || '—' }}</span>
                </td>
                <td class="row-actions">
                  <button class="link" type="button" :data-testid="`trace-${link.link_id}`" @click="traceLink(link)">查证</button>
                  <button class="link" type="button" :data-testid="`evidence-${link.link_id}`" @click="openEvidence(link)">补证</button>
                  <button class="link" type="button" :data-testid="`confirm-${link.link_id}`" @click="confirmLink(link)">确认</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 切换补报同号关联 -->
        <h4 class="sub-title">切换窗口补报另一单位同号航次</h4>
        <form class="assoc-form" data-testid="assoc-form" @submit.prevent="submitAssociation">
          <div class="form-grid">
            <label class="field"><span>旧记录编号 *</span>
              <input v-model="assoc.旧记录编号" data-testid="assoc-old-ref" placeholder="航空巡护3号" /></label>
            <label class="field"><span>归属单位 *</span>
              <input v-model="assoc.归属单位" data-testid="assoc-unit" placeholder="如：南岭航空护林站" /></label>
            <label class="field"><span>航次业务号</span>
              <input v-model="assoc.航次业务号" data-testid="assoc-voyage-no" placeholder="如：AERI-0004" /></label>
            <label class="field narrow"><span>航空记录 ID</span>
              <input v-model.number="assoc.aerial_patrol_id" data-testid="assoc-target-id" type="number" placeholder="4" /></label>
            <label class="field"><span>机组 / 飞行员</span>
              <input v-model="assoc.飞行员" data-testid="assoc-pilot" placeholder="如：高翔" /></label>
            <label class="field"><span>历史点位</span>
              <input v-model="assoc.历史点位" data-testid="assoc-point" placeholder="如：南岭林区（E117.10, N40.20）" /></label>
            <label class="field"><span>补报人</span>
              <input v-model="assoc.actor" data-testid="assoc-actor" /></label>
          </div>
          <div class="form-actions">
            <button class="btn ghost" type="button" data-testid="fill-scenario" @click="fillScenario">填入场景示例（南岭同号3号）</button>
            <button class="btn primary" type="submit" data-testid="add-association">登记切换补报关联</button>
          </div>
        </form>
      </section>

      <!-- 右列：接报档案 + 发起核实 + 凭条 -->
      <div class="side-col">
        <section class="panel" data-testid="reception-panel">
          <h3 class="panel-title">火情 FR-002 原接报档案</h3>
          <div class="reception-list">
            <article v-for="rec in receptions" :key="rec.rec_id" class="rec-item" :data-testid="`rec-${rec.rec_id}`">
              <div class="rec-head">
                <span class="badge" :class="rec.kind === '原始接报' ? 'badge-ok' : 'badge-info'">{{ rec.kind }}</span>
                <code>{{ rec.rec_id }}</code>
                <span class="rec-time">{{ rec.记录时间 || rec.接报时间 }}</span>
              </div>
              <p class="rec-content">{{ rec.内容 }}</p>
              <p class="rec-meta">记录人：{{ rec.记录人 || rec.接报员 }}</p>
            </article>
          </div>
          <form class="note-form" @submit.prevent="appendNote">
            <label class="field"><span>回填补记内容</span>
              <textarea v-model="noteContent" data-testid="reception-content" rows="3" placeholder="补记仍回填到可查的原接报档案"></textarea>
            </label>
            <label class="field narrow-inline"><span>记录人</span>
              <input v-model="noteRecorder" data-testid="reception-recorder" />
            </label>
            <button class="btn" type="submit" data-testid="append-reception">追加补记</button>
          </form>
        </section>

        <section class="panel" data-testid="verify-panel">
          <h3 class="panel-title">从火情2发起航空线索核实</h3>
          <p class="panel-hint">
            系统用航次迁移回执定位 FR-002 原“航空巡护3号”关联；只有已确认且锚定原火情的航次才生成派核凭条。
          </p>
          <div class="verify-bar">
            <label class="field narrow"><span>办理人</span>
              <input v-model="verifyActor" data-testid="verify-actor" /></label>
            <label class="field narrow"><span>岗位</span>
              <select v-model="verifyRole" data-testid="verify-role">
                <option value="接报员">接报员（原接报人）</option>
                <option value="值守席">值守席</option>
                <option value="值班长">值班长</option>
                <option value="指挥长">指挥长</option>
              </select>
            </label>
            <button class="btn primary" data-testid="aviation-verify-fire-2" type="button" :disabled="busy" @click="runVerify">
              实际发起核实请求
            </button>
          </div>
          <div v-if="verifyResult" class="verify-result" data-testid="verify-result">
            <template v-if="verifyResult.ok">
              <div class="verify-slip">
                <div class="slip-head">
                  <span class="badge badge-ok">{{ verifyResult.duplicate ? '重复请求 · 已去重' : '凭条已生成' }}</span>
                  <strong>派核凭条 {{ verifyResult.verification?.request_id }}（{{ verifyResult.verification?.凭条编号 }}）</strong>
                </div>
                <dl>
                  <dt>火情</dt><dd>{{ verifyResult.verification?.fire_code }}｜{{ verifyResult.verification?.fire_location }}</dd>
                  <dt>旧引用</dt><dd>{{ verifyResult.verification?.old_ref }}</dd>
                  <dt>定位航次</dt>
                  <dd>{{ verifyResult.verification?.voyage_no }}｜{{ verifyResult.verification?.unit }}｜航空巡护 #{{ verifyResult.verification?.aerial_patrol_id }}</dd>
                  <dt>迁移依据</dt>
                  <dd>回执 {{ verifyResult.verification?.receipt_id || '—' }}｜批次 {{ verifyResult.verification?.batch_no }}｜关联 {{ verifyResult.verification?.link_id }}</dd>
                  <dt>历史点位</dt><dd>{{ verifyResult.verification?.history_point || '—' }}</dd>
                  <dt>办理资格</dt><dd>{{ verifyResult.verification?.operator }}（{{ verifyResult.verification?.operator_role }}）：{{ verifyResult.verification?.qualification_basis }}</dd>
                  <dt>接报回填</dt><dd>{{ verifyResult.verification?.reception_note_id }}</dd>
                </dl>
                <p class="slip-message">{{ verifyResult.message }}</p>
              </div>
            </template>
            <template v-else>
              <div class="verify-block" data-testid="verify-block">
                <span class="badge badge-err">已拦截 · {{ verifyResult.reason_code }}</span>
                <p>{{ verifyResult.message }}</p>
              </div>
            </template>
          </div>
        </section>

        <section class="panel" data-testid="verifications-panel">
          <h3 class="panel-title">核实请求（{{ verifications.length }}）</h3>
          <div v-if="!verifications.length" class="empty-inline">暂无核实凭条。</div>
          <article v-for="v in verifications" :key="v.request_id" class="v-item" :data-testid="`verification-${v.request_id}`">
            <div class="rec-head">
              <code>{{ v.request_id }}</code>
              <span class="badge badge-info">{{ v.status }}</span>
              <span class="rec-time">{{ v.created_at }}</span>
            </div>
            <p class="rec-content">{{ v.fire_code }}｜{{ v.old_ref }} → {{ v.voyage_no }}（{{ v.unit }}）</p>
            <p class="rec-meta">凭条 {{ v.凭条编号 }}｜办理人 {{ v.operator }}｜回执 {{ v.receipt_id || v.batch_no }}</p>
          </article>
        </section>

        <section class="panel" data-testid="audit-panel">
          <h3 class="panel-title">迁移操作日志</h3>
          <ul class="audit-list">
            <li v-for="(a, i) in state.audit ?? []" :key="i">
              <span class="audit-time">{{ a.at }}</span>
              <span class="audit-action">{{ a.action }}</span>
              <span class="audit-detail">{{ a.detail }}</span>
            </li>
          </ul>
        </section>
      </div>
    </div>

    <!-- 补证弹窗 -->
    <div v-if="evidenceTarget" class="modal-backdrop" data-testid="evidence-modal">
      <form class="modal" @submit.prevent="submitEvidence">
        <h3>为 {{ evidenceTarget.link_id }} 补证（{{ evidenceTarget.旧记录编号 }}）</h3>
        <p class="panel-hint">未确认的同号链接可补单位、业务号、飞行计划与点位凭证；要素齐全后再点“确认”。</p>
        <label class="create-field"><span>凭证类型</span>
          <input v-model="evForm.evidence_type" data-testid="evidence-type" placeholder="如：单位台账 / 飞行计划凭证 / 坐标比对" /></label>
        <label class="create-field"><span>凭证内容 *</span>
          <textarea v-model="evForm.content" data-testid="evidence-content" rows="3"></textarea></label>
        <div class="form-grid">
          <label class="create-field"><span>补正归属单位</span>
            <input v-model="evForm.fields.归属单位" data-testid="evidence-unit" /></label>
          <label class="create-field"><span>补正航次业务号</span>
            <input v-model="evForm.fields.航次业务号" data-testid="evidence-voyage" /></label>
          <label class="create-field"><span>补正历史点位</span>
            <input v-model="evForm.fields.历史点位" data-testid="evidence-point" /></label>
          <label class="create-field"><span>提供人</span>
            <input v-model="evForm.actor" data-testid="evidence-actor" /></label>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" @click="evidenceTarget = null">取消</button>
          <button class="btn primary" data-testid="evidence-submit" type="submit">提交补证</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { voyageApi, type AnyRecord, type MigrationState, type ResolveResult } from '@/api/voyage'

const route = useRoute()

const state = ref<MigrationState>({} as MigrationState)
const links = ref<AnyRecord[]>([])
const receptions = ref<AnyRecord[]>([])
const verifications = ref<AnyRecord[]>([])
const trace = ref<ResolveResult | null>(null)
const notice = ref<{ kind: 'ok' | 'err'; text: string } | null>(null)
const busy = ref(false)

const operatorName = ref('张守山')
const resolveRef = ref(String(route.query.old ?? '航空巡护3号'))
const resolveFireId = ref<number>(Number(route.query.fire ?? 2) || 2)

const assoc = ref<AnyRecord>({
  旧记录编号: '', 归属单位: '', 航次业务号: '', aerial_patrol_id: null,
  飞行员: '', 历史点位: '', actor: '南岭站补报员',
})
const noteContent = ref('')
const noteRecorder = ref('张守山')
const verifyActor = ref('张守山')
const verifyRole = ref('接报员')
const verifyResult = ref<AnyRecord | null>(null)

const evidenceTarget = ref<AnyRecord | null>(null)
const evForm = ref<{ evidence_type: string; content: string; actor: string; fields: AnyRecord }>({
  evidence_type: '补证材料', content: '', actor: '迁移核对员',
  fields: { 归属单位: '', 航次业务号: '', 历史点位: '' },
})

function flash(kind: 'ok' | 'err', text: string) {
  notice.value = { kind, text }
}

function stageLabel(stage?: string): string {
  return { idle: '未迁移', scanned: '已扫描待应用', applied: '已签发回执' }[stage ?? 'idle'] ?? stage ?? '—'
}

function statusClass(status?: string): string {
  if (status === '已确认') return 'badge-ok'
  if (status === '待确认') return 'badge-warn'
  return 'badge-err'
}

function resolutionLabel(resolution?: string): string {
  const labels: Record<string, string> = {
    anchored_original_confirmed: '火情锚定 · 迁移已确认原关联',
    anchored_original_unconfirmed: '火情锚定 · 关联待确认',
    direct_original_record: '按原数字记录直查（迁移前）',
    anchor_without_link: '锚点与迁移关联不一致 · 需核对',
    unique_confirmed: '唯一已确认关联',
    ambiguous_same_number: '同号歧义 · 需火情锚点或补证',
    unconfirmed_link: '同号链接未确认 · 可补证',
    legacy_source_resolved: '旧台账源唯一匹配',
    legacy_source_unresolved: '旧号无法唯一定位 · 保留原值待核对',
  }
  return (resolution && labels[resolution]) || resolution || '—'
}

async function loadAll() {
  try {
    const [st, linkPage, recPage, verPage] = await Promise.all([
      voyageApi.state(),
      voyageApi.listLinks(),
      voyageApi.fireReception(2),
      voyageApi.listVerifications(2),
    ])
    state.value = st
    links.value = linkPage.items
    receptions.value = recPage.items ?? []
    verifications.value = verPage.items
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '迁移工作台数据读取失败')
  }
}

async function doResolve() {
  try {
    trace.value = await voyageApi.resolveOldLink(resolveRef.value, resolveFireId.value || undefined)
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '查证失败')
  }
}

async function traceLink(link: AnyRecord) {
  resolveRef.value = link.旧记录编号
  resolveFireId.value = link.fire_report_id ? Number(link.fire_report_id) : 2
  await doResolve()
}

async function runMigration() {
  busy.value = true
  try {
    const res = await voyageApi.migrate(operatorName.value)
    flash(res.ok ? 'ok' : 'err', res.message ?? '迁移完成')
    await loadAll()
    await doResolve()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '迁移失败')
  } finally {
    busy.value = false
  }
}

async function toggleSwitch() {
  try {
    const next = !state.value.switch_open
    const res = await voyageApi.setSwitch(next, '值班长')
    flash(res.ok ? 'ok' : 'err', res.message)
    await loadAll()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '切换窗口操作失败')
  }
}

function fillScenario() {
  assoc.value = {
    旧记录编号: '航空巡护3号',
    归属单位: '南岭航空护林站',
    航次业务号: 'AERI-0004',
    aerial_patrol_id: 4,
    飞行员: '高翔',
    历史点位: '南岭林区（E117.10, N40.20）',
    actor: '南岭站补报员',
    remark: '切换中补报归属不同的同号航次',
  }
}

async function submitAssociation() {
  if (!assoc.value.旧记录编号) {
    flash('err', '请填写旧记录编号，如“航空巡护3号”')
    return
  }
  busy.value = true
  try {
    const res = await voyageApi.addAssociation({ ...assoc.value })
    flash(res.ok ? 'ok' : 'err', res.message)
    if (res.ok) {
      assoc.value = { 旧记录编号: '', 归属单位: '', 航次业务号: '', aerial_patrol_id: null, 飞行员: '', 历史点位: '', actor: '南岭站补报员' }
      await loadAll()
    }
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '补报关联失败')
  } finally {
    busy.value = false
  }
}

function openEvidence(link: AnyRecord) {
  evidenceTarget.value = link
  evForm.value = {
    evidence_type: '补证材料',
    content: '',
    actor: operatorName.value || '补证人员',
    fields: {
      归属单位: link.归属单位 && link.归属单位 !== '（缺失）' ? link.归属单位 : '',
      航次业务号: link.航次业务号 || '',
      历史点位: link.历史点位 || '',
    },
  }
}

async function submitEvidence() {
  if (!evidenceTarget.value) return
  if (!evForm.value.content.trim()) {
    flash('err', '补证内容不能为空')
    return
  }
  const linkId = evidenceTarget.value.link_id
  busy.value = true
  try {
    const res = await voyageApi.addEvidence(linkId, {
      evidence_type: evForm.value.evidence_type,
      content: evForm.value.content,
      actor: evForm.value.actor,
      fields: evForm.value.fields,
    })
    flash(res.ok ? 'ok' : 'err', res.message)
    evidenceTarget.value = null
    await loadAll()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '补证失败')
  } finally {
    busy.value = false
  }
}

async function confirmLink(link: AnyRecord) {
  try {
    const res = await voyageApi.confirmLink(link.link_id, { actor: operatorName.value || '迁移值班员' })
    flash(res.ok ? 'ok' : 'err', res.message)
    await loadAll()
    await doResolve()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '确认失败')
  }
}

async function appendNote() {
  if (!noteContent.value.trim()) {
    flash('err', '补记内容不能为空')
    return
  }
  try {
    const res = await voyageApi.appendReception(2, { 内容: noteContent.value, 记录人: noteRecorder.value || '值守席' })
    flash(res.ok ? 'ok' : 'err', res.message)
    noteContent.value = ''
    await loadAll()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '补记失败')
  }
}

async function runVerify() {
  busy.value = true
  verifyResult.value = null
  try {
    const res = await voyageApi.verifyFire(2, {
      actor: verifyActor.value || '张守山',
      actor_role: verifyRole.value,
    })
    verifyResult.value = res
    flash(res.ok ? 'ok' : 'err', res.message ?? '核实请求处理完成')
    await loadAll()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '发起核实失败')
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  await loadAll()
  await doResolve()
})
</script>

<style scoped>
.migration-page { max-width: 1480px; }
.page-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.flash { padding: 10px 14px; border-radius: 8px; font-size: 13px; margin: 10px 0; border: 1px solid; }
.flash-ok { background: #eaf7ef; border-color: #9bd8b4; color: #166534; }
.flash-err { background: #fef0ef; border-color: #f3b4ae; color: #b42318; }
.stat-detail { display: block; font-size: 12px; color: var(--muted); font-weight: normal; margin-top: 4px; }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; margin-bottom: 18px; }
.panel-title { font-size: 16px; font-weight: 700; color: #192e27; margin: 0 0 12px; }
.panel-hint { font-size: 12.5px; color: var(--muted); margin: 0 0 12px; line-height: 1.6; }
.two-col { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(360px, 1fr); gap: 18px; align-items: start; }
.side-col { display: flex; flex-direction: column; gap: 0; }
.side-col .panel { margin-bottom: 18px; }
.receipt-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px 18px; font-size: 13px; }
.receipt-grid .k { display: block; color: var(--muted); font-size: 12px; margin-bottom: 2px; }
.receipt-msg { grid-column: 1 / -1; background: #f2f7f4; border-left: 3px solid #708c70; padding: 8px 12px; border-radius: 4px; line-height: 1.7; }
code { font-family: 'IBM Plex Mono', monospace; background: #eef2ef; padding: 1px 6px; border-radius: 4px; font-size: 12px; }
.resolve-bar, .verify-bar { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; }
.field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); flex: 1; min-width: 180px; }
.field.narrow { flex: 0 0 130px; min-width: 120px; }
.field input, .field select, .note-form textarea, .create-field textarea {
  font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; color: #192e27; background: #fff;
}
.trace-result { margin-top: 14px; border-top: 1px dashed var(--border); padding-top: 12px; }
.trace-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 14px; }
.trace-reason { color: #b42318; font-size: 13px; line-height: 1.7; }
.trace-target dl, .verify-slip dl { display: grid; grid-template-columns: 110px 1fr; gap: 6px 12px; margin: 10px 0; font-size: 13px; }
.trace-target dt, .verify-slip dt { color: var(--muted); }
.trace-target dd, .verify-slip dd { margin: 0; line-height: 1.6; }
.protect-note { color: #166534; background: #eaf7ef; border-radius: 6px; padding: 8px 12px; font-size: 13px; }
.warn-note { color: #9a6700; background: #fff7e6; border-radius: 6px; padding: 8px 12px; font-size: 13px; }
.candidate-table-wrap { margin-top: 10px; overflow-x: auto; }
.data-table.compact th, .data-table.compact td { padding: 6px 8px; font-size: 12px; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-ok { background: #e6f4ea; color: #166534; }
.badge-warn { background: #fff3e0; color: #9a6700; }
.badge-err { background: #fdecea; color: #b42318; }
.badge-info { background: #e8f1fb; color: #175849; }
.reason-cell { max-width: 260px; }
.reason-text { color: #b42318; font-size: 12px; line-height: 1.5; }
.sub-title { font-size: 14px; margin: 18px 0 10px; color: #344e40; }
.assoc-form { border-top: 1px dashed var(--border); padding-top: 14px; }
.form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; }
.form-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
.reception-list { display: flex; flex-direction: column; gap: 10px; max-height: 360px; overflow-y: auto; }
.rec-item, .v-item { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; background: #fafcfb; }
.rec-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12px; }
.rec-time { color: var(--muted); margin-left: auto; }
.rec-content { font-size: 13px; line-height: 1.7; margin: 8px 0 4px; }
.rec-meta { font-size: 12px; color: var(--muted); margin: 0; }
.note-form { margin-top: 12px; display: flex; flex-direction: column; gap: 8px; }
.narrow-inline { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); }
.narrow-inline input { flex: 1; }
.note-form .btn { align-self: flex-start; }
.verify-result { margin-top: 12px; }
.verify-slip { border: 1px solid #9bd8b4; background: #f4fbf6; border-radius: 8px; padding: 12px 14px; }
.slip-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 14px; }
.slip-message { font-size: 13px; color: #166534; margin: 8px 0 0; line-height: 1.7; }
.verify-block { border: 1px solid #f3b4ae; background: #fef0ef; border-radius: 8px; padding: 12px 14px; }
.verify-block p { margin: 8px 0 0; font-size: 13px; color: #8a1c13; line-height: 1.7; }
.empty-inline { color: var(--muted); font-size: 13px; padding: 8px 0; }
.audit-list { list-style: none; margin: 0; padding: 0; max-height: 260px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
.audit-list li { font-size: 12px; line-height: 1.6; border-bottom: 1px solid #eef2ef; padding-bottom: 6px; }
.audit-time { color: var(--muted); margin-right: 8px; font-family: monospace; }
.audit-action { display: inline-block; min-width: 130px; color: #175849; font-weight: 600; }
.audit-detail { color: #445; }
@media (max-width: 1100px) {
  .two-col { grid-template-columns: 1fr; }
}
</style>
