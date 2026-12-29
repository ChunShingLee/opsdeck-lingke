<script setup lang="ts">
import AppIcon from '@/components/AppIcon.vue'
import { computed, reactive, ref } from 'vue'
import AsyncPanel from '@/components/AsyncPanel.vue'
import PageHeader from '@/components/PageHeader.vue'
import SettingsPanel from '@/components/SettingsPanel.vue'
import SettingsRow from '@/components/SettingsRow.vue'
import { useAsyncData } from '@/composables/useAsyncData'
import { useSession } from '@/composables/useSession'
import { toast } from '@/composables/useToast'
import { api } from '@/services/api'
import { asRecord, formatDate, textOf } from '@/utils'

const {can} = useSession()
const source = useAsyncData(() => api.get<Record<string, any>>('/settings'))
const systemStatus = useAsyncData(() => api.get<Record<string, any>>('/system/status'))
const busy = ref<'save' | ''>('')
const savedSnapshot = ref('')

const form = reactive({
  llm_model_name: '',
  llm_api_base: '',
  llm_api_key: '',
  prompt_role_prompt: '',
  prompt_tone: '',
  prompt_response_style: '',
  prompt_language_policy: '',
  prompt_few_shot_examples: '',
  prompt_instructions: '',
  prompt_forbidden_topics: '',
  agent_backend: 'builtin',
  hermes_endpoint: '',
  hermes_api_key: '',
  hermes_model: '',
  learning_enabled: true,
  ops_enhance: false,
  obsidian_enabled: false,
  obsidian_vault_path: '',
  obsidian_root: 'PDD客服',
  auto_start_all: false,
  auto_diagnosis_enabled: true,
  auto_diagnosis_time: '08:30',
  business_data_auto_sync_enabled: true,
  business_data_sync_interval_minutes: 15,
  daily_report_enabled: true,
  daily_report_time: '09:00',
  instant_reply_enabled: true,
  instant_reply_message: '',
  instant_reply_scope: 'new_session',
  instant_reply_session_gap_minutes: 60,
  auto_triage_enabled: true,
  auto_triage_refund_threshold_yuan: 50,
  auto_triage_after_sales_reasons: '',
  auto_triage_ticket_types: '',
  vision_enabled: false,
  vision_model_name: '',
  vision_api_base: '',
  vision_api_key: '',
  vision_timeout_seconds: 25,
  vision_download_timeout_seconds: 15,
  vision_max_bytes: 8388608,
  vision_classify_prompt: '',
})

type FormKey = keyof typeof form

const configured = reactive({
  llmKey: false,
  hermesKey: false,
  visionKey: false,
})

function join(value: unknown): string {
  return Array.isArray(value) ? value.map(String).join('\n') : ''
}

function lines(value: string): string[] {
  return value.split(/[\n,，]/).map(item => item.trim()).filter(Boolean)
}

function snapshot(): string {
  return JSON.stringify(form)
}

function hydrate(data: Record<string, any>): void {
  const llm = asRecord(data.llm)
  const prompt = asRecord(data.prompt)
  const agent = asRecord(data.agent)
  const learning = asRecord(data.learning)
  const obsidian = asRecord(data.obsidian)
  const automation = asRecord(data.automation)
  const businessData = asRecord(data.business_data)
  const reports = asRecord(data.reports)
  const instant = asRecord(data.instant_reply)
  const triage = asRecord(data.auto_triage)
  const vision = asRecord(data.vision)

  Object.assign(form, {
    llm_model_name: textOf(llm.model_name, ''),
    llm_api_base: textOf(llm.api_base, ''),
    llm_api_key: '',
    prompt_role_prompt: textOf(prompt.role_prompt, ''),
    prompt_tone: textOf(prompt.tone, ''),
    prompt_response_style: textOf(prompt.response_style, ''),
    prompt_language_policy: textOf(prompt.language_policy, ''),
    prompt_few_shot_examples: join(prompt.few_shot_examples),
    prompt_instructions: join(prompt.instructions),
    prompt_forbidden_topics: join(prompt.forbidden_topics),
    agent_backend: textOf(agent.backend, 'builtin'),
    hermes_endpoint: textOf(agent.hermes_endpoint, ''),
    hermes_api_key: '',
    hermes_model: textOf(agent.hermes_model, ''),
    learning_enabled: Boolean(learning.enabled),
    ops_enhance: Boolean(agent.ops_enhance),
    obsidian_enabled: Boolean(obsidian.enabled),
    obsidian_vault_path: textOf(obsidian.vault_path, ''),
    obsidian_root: textOf(obsidian.root, 'PDD客服'),
    auto_start_all: Boolean(automation.auto_start_all),
    auto_diagnosis_enabled: Boolean(automation.auto_diagnosis_enabled),
    auto_diagnosis_time: textOf(automation.auto_diagnosis_time, '08:30'),
    business_data_auto_sync_enabled: Boolean(businessData.auto_sync_enabled ?? true),
    business_data_sync_interval_minutes: Number(businessData.sync_interval_minutes ?? 15),
    daily_report_enabled: Boolean(reports.enabled),
    daily_report_time: textOf(reports.daily_time, '09:00'),
    instant_reply_enabled: Boolean(instant.enabled),
    instant_reply_message: textOf(instant.message, ''),
    instant_reply_scope: textOf(instant.scope, 'new_session'),
    instant_reply_session_gap_minutes: Number(instant.session_gap_minutes ?? 60),
    auto_triage_enabled: Boolean(triage.enabled),
    auto_triage_refund_threshold_yuan: Number(triage.refund_threshold_yuan ?? 50),
    auto_triage_after_sales_reasons: join(triage.after_sales_reasons),
    auto_triage_ticket_types: join(triage.ticket_types),
    vision_enabled: Boolean(vision.enabled),
    vision_model_name: textOf(vision.model_name, ''),
    vision_api_base: textOf(vision.api_base, ''),
    vision_timeout_seconds: Number(vision.timeout_seconds ?? 25),
    vision_download_timeout_seconds: Number(vision.download_timeout_seconds ?? 15),
    vision_max_bytes: Number(vision.max_bytes ?? 8388608),
    vision_classify_prompt: textOf(vision.classify_prompt, ''),
  })

  configured.llmKey = Boolean(llm.api_key_configured)
  configured.hermesKey = Boolean(agent.hermes_api_key_configured)
  configured.visionKey = Boolean(vision.api_key_configured)
  savedSnapshot.value = snapshot()
}

async function load(): Promise<void> {
  await Promise.all([source.load(), systemStatus.load()])
  if (source.data.value) hydrate(source.data.value)
}

void load()

const isDirty = computed(() => Boolean(savedSnapshot.value) && snapshot() !== savedSnapshot.value)
const validTime = (value: string) => /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value)
const validationErrors = computed(() => {
  const errors: string[] = []
  if (!validTime(form.auto_diagnosis_time)) errors.push('自动诊断时间必须是 HH:MM')
  if (!validTime(form.daily_report_time)) errors.push('日报时间必须是 HH:MM')
  if (!Number.isFinite(form.business_data_sync_interval_minutes) || form.business_data_sync_interval_minutes < 5 || form.business_data_sync_interval_minutes > 1440) errors.push('经营数据抓取间隔须为 5–1440 分钟')
  if (!['new_session', 'every_first'].includes(form.instant_reply_scope)) errors.push('即时首响触发范围无效')
  if (!Number.isFinite(form.instant_reply_session_gap_minutes) || form.instant_reply_session_gap_minutes < 5 || form.instant_reply_session_gap_minutes > 1440) errors.push('会话间隔须为 5–1440 分钟')
  if (!Number.isFinite(form.auto_triage_refund_threshold_yuan) || form.auto_triage_refund_threshold_yuan < 0) errors.push('退款阈值不能小于 0')
  if (!Number.isFinite(form.vision_timeout_seconds) || form.vision_timeout_seconds < 1 || form.vision_timeout_seconds > 300) errors.push('视觉识别超时须在 1–300 秒之间')
  if (!Number.isFinite(form.vision_download_timeout_seconds) || form.vision_download_timeout_seconds < 1 || form.vision_download_timeout_seconds > 300) errors.push('视觉下载超时须在 1–300 秒之间')
  if (!Number.isFinite(form.vision_max_bytes) || form.vision_max_bytes < 1024 || form.vision_max_bytes > 52428800) errors.push('视觉图片大小上限须在 1024–52428800 字节之间')
  return errors
})
const canSave = computed(() => isDirty.value && !busy.value && validationErrors.value.length === 0)
const llmReady = computed(() => Boolean(form.llm_model_name.trim()) && (configured.llmKey || Boolean(form.llm_api_key.trim())))
const hermesReady = computed(() => Boolean(form.hermes_endpoint.trim() && form.hermes_model.trim()) && (configured.hermesKey || Boolean(form.hermes_api_key.trim())))
const visionReady = computed(() => Boolean(form.vision_model_name.trim()) && (configured.visionKey || Boolean(form.vision_api_key.trim())))

function requireManage(): boolean {
  if (can('settings.manage')) return true
  toast('当前角色缺少 settings.manage 权限', 'error')
  return false
}

function payload(): Record<string, unknown> {
  const data: Record<string, unknown> = {...form}
  data.prompt_few_shot_examples = lines(form.prompt_few_shot_examples)
  data.prompt_instructions = lines(form.prompt_instructions)
  data.prompt_forbidden_topics = lines(form.prompt_forbidden_topics)
  data.auto_triage_after_sales_reasons = lines(form.auto_triage_after_sales_reasons)
  data.auto_triage_ticket_types = lines(form.auto_triage_ticket_types)
  if (!form.llm_api_key) delete data.llm_api_key
  if (!form.hermes_api_key) delete data.hermes_api_key
  if (!form.vision_api_key) delete data.vision_api_key
  return data
}

async function save(): Promise<void> {
  if (!requireManage()) return
  if (!canSave.value) {
    if (validationErrors.value.length) toast(validationErrors.value[0] ?? '请检查设置', 'error')
    return
  }
  busy.value = 'save'
  try {
    const data = await api.patch<Record<string, any>>('/settings', payload())
    hydrate(data)
    source.data.value = data
    toast('设置已保存并热生效，无需重启服务')
  } catch (error) {
    toast(error instanceof Error ? error.message : '保存失败', 'error')
  } finally {
    busy.value = ''
  }
}

function fieldId(key: FormKey): string {
  return `settings-${key.replaceAll('_', '-')}`
}
</script>
<template>
  <PageHeader title="系统设置" subtitle="LLM 推理 · 视觉识别 · 客服应答 · 自动化调度 · 知识存储 — 保存即热生效">
    <span v-if="isDirty" class="chip chip-amber settings-dirty-chip">有未保存修改</span>
    <button class="btn btn-primary btn-sm" type="button" :disabled="!canSave" @click="save">
      <AppIcon name="check2" />{{ busy === 'save' ? '保存中…' : '保存设置' }}
    </button>
  </PageHeader>

  <AsyncPanel :loading="source.loading.value" :error="source.error.value" @retry="load">
    <form class="settings-form" novalidate @submit.prevent="save">
      <section class="settings-status panel" aria-label="系统运行状态">
        <div class="panel-head">
          <h3>系统运行状态</h3>
          <div class="vue-actions">
            <span class="chip" :class="systemStatus.data.value?.runtime_ready ? 'chip-green' : 'chip-amber'">{{ systemStatus.data.value?.runtime_ready ? '托管就绪' : '存在阻断' }}</span>
            <button class="btn btn-ghost btn-sm" type="button" :disabled="systemStatus.loading.value" @click="systemStatus.load()">{{ systemStatus.loading.value ? '刷新中…' : '刷新状态' }}</button>
          </div>
        </div>
        <div class="settings-status-grid">
          <div class="settings-status-item"><span>LLM 推理</span><b>{{ systemStatus.data.value?.llm_configured ? (systemStatus.data.value?.llm_model || '已配置') : '未配置' }}</b><i :class="systemStatus.data.value?.llm_configured ? 'ok' : 'warn'"></i></div>
          <div class="settings-status-item"><span>Agent 后端</span><b>{{ textOf(systemStatus.data.value?.agent_backend, 'builtin') }}</b><i :class="systemStatus.data.value?.agent_backend === 'hermes' && !systemStatus.data.value?.hermes_configured ? 'warn' : 'ok'"></i></div>
          <div class="settings-status-item"><span>Obsidian 知识库</span><b>{{ systemStatus.data.value?.obsidian_enabled ? (systemStatus.data.value?.obsidian_configured ? '已连接 Vault' : '已启用未配置') : '未启用' }}</b><i :class="systemStatus.data.value?.obsidian_enabled && systemStatus.data.value?.obsidian_configured ? 'ok' : 'warn'"></i></div>
          <div class="settings-status-item"><span>DSR 数据源</span><b>{{ systemStatus.data.value?.dsr_source === 'connected' ? `已连接 · ${formatDate(systemStatus.data.value?.dsr_last_captured_at)}` : '待接入' }}</b><i :class="systemStatus.data.value?.dsr_source === 'connected' ? 'ok' : 'warn'"></i></div>
          <div class="settings-status-item"><span>经营数据抓取</span><b>{{ systemStatus.data.value?.business_data_auto_sync_enabled ? `每 ${systemStatus.data.value?.business_data_sync_interval_minutes || 15} 分钟` : '仅手动抓取' }}</b><i :class="systemStatus.data.value?.business_data_auto_sync_enabled ? 'ok' : ''"></i></div>
          <div class="settings-status-item"><span>自动诊断</span><b>{{ systemStatus.data.value?.auto_diagnosis_enabled ? `每日 ${textOf(systemStatus.data.value?.auto_diagnosis_time, '08:30')}` : '已停用' }}</b><i :class="systemStatus.data.value?.auto_diagnosis_enabled ? 'ok' : ''"></i></div>
          <div class="settings-status-item"><span>运营日报</span><b>{{ systemStatus.data.value?.daily_report_enabled ? `每日 ${textOf(systemStatus.data.value?.daily_report_time, '09:00')}` : '已停用' }}</b><i :class="systemStatus.data.value?.daily_report_enabled ? 'ok' : ''"></i></div>
        </div>
        <div v-if="(systemStatus.data.value?.runtime_blockers ?? []).length" class="settings-status-blockers">
          <b>托管阻断项：</b>
          <span v-for="issue in systemStatus.data.value?.runtime_blockers" :key="issue" class="chip chip-amber">{{ issue }}</span>
        </div>
        <div v-if="systemStatus.data.value?.multi_shop" class="settings-status-policy">
          <span class="mono">{{ systemStatus.data.value.multi_shop.role }}</span>
          <span>授权店铺 {{ systemStatus.data.value.multi_shop.authorized_shop_count ?? 0 }}/{{ systemStatus.data.value.multi_shop.total_shop_count ?? 0 }}</span>
          <span>托管运行 {{ systemStatus.data.value.multi_shop.running_accounts ?? 0 }}/{{ systemStatus.data.value.multi_shop.account_count ?? 0 }}</span>
          <span>就绪 {{ systemStatus.data.value.multi_shop.ready_accounts ?? 0 }} · 阻断 {{ systemStatus.data.value.multi_shop.blocked_accounts ?? 0 }}</span>
        </div>
      </section>

      <section class="settings-section" aria-label="模型与推理">
        <div class="settings-section-head">
          <div><h2>模型与推理</h2><p>客服对话模型 · 买家图片视觉识别 · 远端推理后端</p></div>
        </div>
        <div class="settings-grid">
          <SettingsPanel title="LLM 推理" description="客服对话、建议草稿与运营分析的默认模型">
            <template #status><span class="chip chip-violet mono">{{ form.llm_model_name || '未配置' }}</span></template>
            <SettingsRow label="模型名称" hint="客服对话与建议草稿所用模型" :control-id="fieldId('llm_model_name')">
              <input :id="fieldId('llm_model_name')" v-model="form.llm_model_name" class="set-input" autocomplete="off" placeholder="例如 doubao-pro-32k">
            </SettingsRow>
            <SettingsRow label="API Base" hint="OpenAI 兼容端点地址" :control-id="fieldId('llm_api_base')">
              <input :id="fieldId('llm_api_base')" v-model.trim="form.llm_api_base" class="set-input mono" inputmode="url" autocomplete="off" placeholder="https://…">
            </SettingsRow>
            <SettingsRow label="API Key" :hint="configured.llmKey ? '已配置；留空保持原值' : '尚未配置，请填写密钥'" :control-id="fieldId('llm_api_key')">
              <div class="settings-secret-control">
                <input :id="fieldId('llm_api_key')" v-model="form.llm_api_key" class="set-input mono" type="password" autocomplete="new-password" :placeholder="configured.llmKey ? '●●●●●● 已配置' : 'sk-…'">
                <span class="settings-config-dot" :class="configured.llmKey ? 'ready' : ''" :title="configured.llmKey ? '已配置' : '未配置'"></span>
              </div>
            </SettingsRow>
          </SettingsPanel>

          <SettingsPanel title="视觉识别" description="买家图片/视频分流识别：纯表情维持澄清，有咨询意图拼识别结果，识别失败引导文字描述">
            <template #status><span class="chip" :class="form.vision_enabled ? (visionReady ? 'chip-green' : 'chip-amber') : ''">{{ form.vision_enabled ? (visionReady ? '可用' : '待配置') : '未启用' }}</span></template>
            <SettingsRow label="启用视觉识别" hint="关闭后图片/视频走原文本预处理（不识别内容）">
              <label class="switch" aria-label="启用视觉识别"><input v-model="form.vision_enabled" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="模型名称" hint="视觉模型标识（OpenAI 兼容）" :control-id="fieldId('vision_model_name')">
              <input :id="fieldId('vision_model_name')" v-model="form.vision_model_name" class="set-input" autocomplete="off" placeholder="例如 qwen-vl-plus">
            </SettingsRow>
            <SettingsRow label="API Base" hint="视觉模型端点地址" :control-id="fieldId('vision_api_base')">
              <input :id="fieldId('vision_api_base')" v-model.trim="form.vision_api_base" class="set-input mono" inputmode="url" autocomplete="off" placeholder="https://…">
            </SettingsRow>
            <SettingsRow label="API Key" :hint="configured.visionKey ? '已配置；留空保持原值' : '尚未配置，请填写密钥'" :control-id="fieldId('vision_api_key')">
              <div class="settings-secret-control">
                <input :id="fieldId('vision_api_key')" v-model="form.vision_api_key" class="set-input mono" type="password" autocomplete="new-password" :placeholder="configured.visionKey ? '●●●●●● 已配置' : 'sk-…'">
                <span class="settings-config-dot" :class="configured.visionKey ? 'ready' : ''" :title="configured.visionKey ? '已配置' : '未配置'"></span>
              </div>
            </SettingsRow>
            <div class="settings-list-grid">
              <SettingsRow label="识别超时" hint="秒，范围 1–300" :control-id="fieldId('vision_timeout_seconds')">
                <div class="settings-number-control"><input :id="fieldId('vision_timeout_seconds')" v-model.number="form.vision_timeout_seconds" class="set-input mono" type="number" min="1" max="300"><span>秒</span></div>
              </SettingsRow>
              <SettingsRow label="下载超时" hint="秒，范围 1–300" :control-id="fieldId('vision_download_timeout_seconds')">
                <div class="settings-number-control"><input :id="fieldId('vision_download_timeout_seconds')" v-model.number="form.vision_download_timeout_seconds" class="set-input mono" type="number" min="1" max="300"><span>秒</span></div>
              </SettingsRow>
              <SettingsRow label="图片大小上限" hint="字节，超限按识别失败处理" :control-id="fieldId('vision_max_bytes')">
                <div class="settings-number-control"><input :id="fieldId('vision_max_bytes')" v-model.number="form.vision_max_bytes" class="set-input mono" type="number" min="1024" max="52428800"><span>B</span></div>
              </SettingsRow>
            </div>
            <SettingsRow label="分类提示词" hint="判断纯表情 vs 咨询意图并输出 JSON；留空用内置默认" :control-id="fieldId('vision_classify_prompt')" stacked>
              <textarea :id="fieldId('vision_classify_prompt')" v-model="form.vision_classify_prompt" class="set-input settings-textarea" rows="3"></textarea>
            </SettingsRow>
          </SettingsPanel>

          <SettingsPanel title="Agent 后端" description="选择本机规则链或 Hermes 远端推理">
            <template #status><span class="chip">{{ form.agent_backend === 'hermes' ? 'Hermes 远端' : '内置' }}</span></template>
            <SettingsRow label="推理后端" hint="builtin 本机规则链 / hermes 远端服务" :control-id="fieldId('agent_backend')">
              <select :id="fieldId('agent_backend')" v-model="form.agent_backend" class="set-input">
                <option value="builtin">builtin · 内置</option>
                <option value="hermes">hermes · 远端</option>
              </select>
            </SettingsRow>
            <SettingsRow label="Hermes 端点" hint="远端推理服务地址" :control-id="fieldId('hermes_endpoint')">
              <input :id="fieldId('hermes_endpoint')" v-model.trim="form.hermes_endpoint" class="set-input mono" inputmode="url" autocomplete="off" placeholder="http://127.0.0.1:8123/v1">
            </SettingsRow>
            <SettingsRow label="Hermes 模型" hint="远端模型标识" :control-id="fieldId('hermes_model')">
              <input :id="fieldId('hermes_model')" v-model="form.hermes_model" class="set-input" autocomplete="off" placeholder="模型名">
            </SettingsRow>
            <SettingsRow label="Hermes Key" :hint="configured.hermesKey ? '已配置；留空保持原值' : '远端服务未配置密钥'" :control-id="fieldId('hermes_api_key')">
              <div class="settings-secret-control">
                <input :id="fieldId('hermes_api_key')" v-model="form.hermes_api_key" class="set-input mono" type="password" autocomplete="new-password" :placeholder="configured.hermesKey ? '●●●●●● 已配置' : '可选密钥'">
                <span class="settings-config-dot" :class="configured.hermesKey ? 'ready' : ''"></span>
              </div>
            </SettingsRow>
            <SettingsRow label="Ops 增强" hint="用运营诊断上下文增强推理">
              <label class="switch" aria-label="启用运营增强"><input v-model="form.ops_enhance" type="checkbox"><span></span></label>
            </SettingsRow>
          </SettingsPanel>

          <SettingsPanel title="学习与安全" description="学习提案保留人工审核与发布闸门">
            <template #status><span class="chip chip-green">锁 · 服务端强制</span></template>
            <SettingsRow label="学习捕捉" hint="人工修正自动沉淀为学习提案">
              <label class="switch" aria-label="启用学习捕捉"><input v-model="form.learning_enabled" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="仅提案模式" hint="学习结果必须经过人工审核">
              <select class="set-input settings-locked-control" disabled aria-label="仅提案模式"><option>锁定开启</option></select>
            </SettingsRow>
            <SettingsRow label="自动发布" hint="生产知识与 Prompt 不允许自动发布">
              <select class="set-input settings-locked-control" disabled aria-label="自动发布"><option>永久禁用</option></select>
            </SettingsRow>
            <div class="settings-callout">人工确认前，学习结果不会进入生产回复链路。</div>
          </SettingsPanel>
        </div>
      </section>

      <section class="settings-section" aria-label="客服应答">
        <div class="settings-section-head">
          <div><h2>客服应答</h2><p>即时首响 · 售后自动分诊 · 全局人设与提示词</p></div>
        </div>
        <div class="settings-grid">
          <SettingsPanel title="即时回复 · 欢迎语" description="在完整 AI 回复前先确认收到，守住平台首响预算">
            <template #status><span class="chip" :class="form.instant_reply_enabled ? 'chip-green' : ''">{{ form.instant_reply_enabled ? '已启用' : '未启用' }}</span></template>
            <SettingsRow label="启用即时回复" hint="新会话首条消息秒回，不等待 LLM">
              <label class="switch" aria-label="启用即时回复"><input v-model="form.instant_reply_enabled" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="欢迎语" hint="买家首条消息后立即发送的话术" :control-id="fieldId('instant_reply_message')" stacked>
              <textarea :id="fieldId('instant_reply_message')" v-model="form.instant_reply_message" class="set-input settings-textarea" rows="3"></textarea>
            </SettingsRow>
            <SettingsRow label="触发范围" hint="首次咨询，或超时后重新开聊" :control-id="fieldId('instant_reply_scope')">
              <select :id="fieldId('instant_reply_scope')" v-model="form.instant_reply_scope" class="set-input">
                <option value="new_session">新买家首次咨询</option>
                <option value="every_first">每次超时重新开聊</option>
              </select>
            </SettingsRow>
            <SettingsRow label="会话间隔" hint="every_first 生效，范围 5–1440 分钟" :control-id="fieldId('instant_reply_session_gap_minutes')">
              <div class="settings-number-control"><input :id="fieldId('instant_reply_session_gap_minutes')" v-model.number="form.instant_reply_session_gap_minutes" class="set-input mono" type="number" min="5" max="1440"><span>分钟</span></div>
            </SettingsRow>
          </SettingsPanel>

          <SettingsPanel title="售后自动分诊" description="划分 AI 可处理与必须转人工的售后范围">
            <template #status><span class="chip" :class="form.auto_triage_enabled ? 'chip-green' : ''">{{ form.auto_triage_enabled ? '已启用' : '未启用' }}</span></template>
            <SettingsRow label="启用自动分诊" hint="同步后判定处理队列并备好建议话术">
              <label class="switch" aria-label="启用售后自动分诊"><input v-model="form.auto_triage_enabled" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="退款阈值" hint="超过该金额必须转人工" :control-id="fieldId('auto_triage_refund_threshold_yuan')">
              <div class="settings-number-control"><span>¥</span><input :id="fieldId('auto_triage_refund_threshold_yuan')" v-model.number="form.auto_triage_refund_threshold_yuan" class="set-input mono" type="number" min="0" step="0.01"></div>
            </SettingsRow>
            <SettingsRow label="售后原因白名单" hint="中文逗号或换行分隔；命中才允许 AI 处理" :control-id="fieldId('auto_triage_after_sales_reasons')" stacked>
              <textarea :id="fieldId('auto_triage_after_sales_reasons')" v-model="form.auto_triage_after_sales_reasons" class="set-input settings-textarea" rows="3"></textarea>
            </SettingsRow>
            <SettingsRow label="工单类型白名单" hint="留空时工单全部转人工" :control-id="fieldId('auto_triage_ticket_types')" stacked>
              <textarea :id="fieldId('auto_triage_ticket_types')" v-model="form.auto_triage_ticket_types" class="set-input settings-textarea" rows="3"></textarea>
            </SettingsRow>
          </SettingsPanel>

          <SettingsPanel title="提示词与人设" description="全局默认客服边界、语气、格式与禁答要求" wide>
            <template #status><span class="chip">全局默认</span></template>
            <div class="settings-prompt-grid">
              <SettingsRow label="角色提示词" hint="客服人设与职责边界" :control-id="fieldId('prompt_role_prompt')" stacked>
                <textarea :id="fieldId('prompt_role_prompt')" v-model="form.prompt_role_prompt" class="set-input settings-textarea" rows="4"></textarea>
              </SettingsRow>
              <div class="settings-compact-stack">
                <SettingsRow label="语气" hint="回复口吻" :control-id="fieldId('prompt_tone')">
                  <input :id="fieldId('prompt_tone')" v-model="form.prompt_tone" class="set-input" placeholder="亲切专业">
                </SettingsRow>
                <SettingsRow label="回复风格" hint="长度与结构偏好" :control-id="fieldId('prompt_response_style')">
                  <input :id="fieldId('prompt_response_style')" v-model="form.prompt_response_style" class="set-input" placeholder="简洁直接">
                </SettingsRow>
                <SettingsRow label="语言策略" hint="繁简、方言与跟随买家策略" :control-id="fieldId('prompt_language_policy')">
                  <input :id="fieldId('prompt_language_policy')" v-model="form.prompt_language_policy" class="set-input" placeholder="跟随买家">
                </SettingsRow>
              </div>
            </div>
            <div class="settings-list-grid">
              <SettingsRow label="额外指令" hint="每行一条，按顺序注入 Prompt" :control-id="fieldId('prompt_instructions')" stacked>
                <textarea :id="fieldId('prompt_instructions')" v-model="form.prompt_instructions" class="set-input settings-textarea" rows="3" placeholder="每行一条"></textarea>
              </SettingsRow>
              <SettingsRow label="Few-shot 示例" hint="每行一条，提供回复范式" :control-id="fieldId('prompt_few_shot_examples')" stacked>
                <textarea :id="fieldId('prompt_few_shot_examples')" v-model="form.prompt_few_shot_examples" class="set-input settings-textarea" rows="3" placeholder="每行一条"></textarea>
              </SettingsRow>
              <SettingsRow label="禁答主题" hint="命中时不生成自动答复" :control-id="fieldId('prompt_forbidden_topics')" stacked>
                <textarea :id="fieldId('prompt_forbidden_topics')" v-model="form.prompt_forbidden_topics" class="set-input settings-textarea" rows="3" placeholder="每行一条"></textarea>
              </SettingsRow>
            </div>
          </SettingsPanel>
        </div>
      </section>

      <section class="settings-section" aria-label="自动化与知识">
        <div class="settings-section-head">
          <div><h2>自动化与知识</h2><p>账号托管 · 定时调度 · 知识库存储</p></div>
        </div>
        <div class="settings-grid">
          <SettingsPanel title="自动化调度" description="账号托管、经营数据抓取、每日诊断和运营日报">
            <template #status><span class="chip">持续运行</span></template>
            <SettingsRow label="开机自动托管" hint="服务启动后拉起全部授权账号">
              <label class="switch" aria-label="开机自动托管"><input v-model="form.auto_start_all" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="自动诊断" hint="每日定时体检并生成行动项">
              <label class="switch" aria-label="每日自动诊断"><input v-model="form.auto_diagnosis_enabled" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="诊断时间" hint="HH:MM，24 小时制" :control-id="fieldId('auto_diagnosis_time')">
              <input :id="fieldId('auto_diagnosis_time')" v-model="form.auto_diagnosis_time" class="set-input settings-time" type="time">
            </SettingsRow>
            <SettingsRow label="自动抓取经营数据" hint="定时从拼多多数据中心刷新作战室和经营数据">
              <label class="switch" aria-label="自动抓取经营数据"><input v-model="form.business_data_auto_sync_enabled" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="抓取间隔" hint="范围 5–1440 分钟" :control-id="fieldId('business_data_sync_interval_minutes')">
              <div class="settings-number-control"><input :id="fieldId('business_data_sync_interval_minutes')" v-model.number="form.business_data_sync_interval_minutes" class="set-input mono" type="number" min="5" max="1440"><span>分钟</span></div>
            </SettingsRow>
            <SettingsRow label="运营日报" hint="每日汇总经营数据并产出日报">
              <label class="switch" aria-label="每日日报"><input v-model="form.daily_report_enabled" type="checkbox"><span></span></label>
            </SettingsRow>
            <SettingsRow label="日报时间" hint="HH:MM，24 小时制" :control-id="fieldId('daily_report_time')">
              <input :id="fieldId('daily_report_time')" v-model="form.daily_report_time" class="set-input settings-time" type="time">
            </SettingsRow>
          </SettingsPanel>

          <SettingsPanel title="知识与存储" description="Obsidian 作为权威主存，SQLite 保留兼容历史" wide>
            <template #status><span class="chip">Obsidian 主存</span></template>
            <div class="settings-knowledge-grid">
              <SettingsRow label="Obsidian 同步" hint="与 SQLite 双向同步，不清理历史知识">
                <label class="switch" aria-label="启用 Obsidian 主存"><input v-model="form.obsidian_enabled" type="checkbox"><span></span></label>
              </SettingsRow>
              <SettingsRow label="Vault 路径" hint="本机 Obsidian Vault 目录" :control-id="fieldId('obsidian_vault_path')">
                <input :id="fieldId('obsidian_vault_path')" v-model="form.obsidian_vault_path" class="set-input mono" autocomplete="off" placeholder="~/Documents/pdd-ops-kb">
              </SettingsRow>
              <SettingsRow label="知识库根目录" hint="Vault 内笔记根目录" :control-id="fieldId('obsidian_root')">
                <input :id="fieldId('obsidian_root')" v-model="form.obsidian_root" class="set-input" autocomplete="off" placeholder="PDD客服">
              </SettingsRow>
            </div>
          </SettingsPanel>
        </div>
      </section>

      <div v-if="validationErrors.length" class="settings-validation" role="alert">
        <b>有 {{ validationErrors.length }} 项需要修正</b>
        <span>{{ validationErrors.join('；') }}</span>
      </div>

      <div class="settings-save-bar">
        <div>
          <b>{{ isDirty ? '设置尚未保存' : '当前设置已同步' }}</b>
          <span>{{ isDirty ? '保存后热生效，并写入操作审计。' : '密钥字段不会由读取接口返回。' }}</span>
        </div>
        <button class="btn btn-primary" type="submit" :disabled="!canSave"><AppIcon name="check2" />{{ busy === 'save' ? '保存中…' : '保存全部设置' }}</button>
      </div>
    </form>
  </AsyncPanel>
</template>

<style scoped>
/* ── 设置分区标题：与全局 analytics-section-head 同构 ── */
.settings-section{min-width:0}
.settings-section-head{display:flex;align-items:flex-end;justify-content:space-between;gap:14px;margin:2px 0 10px}
.settings-section-head h2{margin:0;color:var(--ui-text);font-family:var(--font-display);font-size:15px;font-weight:600;letter-spacing:-.01em;line-height:1.3}
.settings-section-head p{margin:3px 0 0;color:var(--ui-text-muted);font-size:10.5px;line-height:1.45}

/* ── 系统运行状态：卡片内部由全局 .panel 体系接管 ── */
.settings-status{overflow:hidden}
.settings-status .panel-head{display:flex;align-items:center;justify-content:space-between;gap:10px}
.settings-status .panel-head .vue-actions{margin-left:auto}
.settings-status-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;background:var(--ui-border-subtle)}
.settings-status-item{position:relative;display:flex;flex-direction:column;gap:4px;padding:12px 14px;background:var(--ui-surface)}
.settings-status-item span{color:var(--ui-text-muted);font-size:10px}
.settings-status-item b{font-size:11.5px;font-weight:600;line-height:1.4;letter-spacing:-.01em}
.settings-status-item i{position:absolute;top:12px;right:12px;width:7px;height:7px;border-radius:50%;background:var(--track,#e8e8ed)}
.settings-status-item i.ok{background:var(--live,#30d158)}
.settings-status-item i.warn{background:var(--ui-warning)}
.settings-status-blockers{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:10px 14px;border-top:1px solid var(--ui-border-subtle);font-size:10.5px;color:var(--ui-text-secondary)}
.settings-status-policy{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:9px 14px;border-top:1px solid var(--ui-border-subtle);color:var(--ui-text-muted);font-size:10px}
@media(max-width:900px){.settings-status-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:620px){.settings-status-grid{grid-template-columns:1fr}}
</style>
