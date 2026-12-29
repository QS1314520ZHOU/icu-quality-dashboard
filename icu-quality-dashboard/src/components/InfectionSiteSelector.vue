<template>
  <div class="infection-site-selector">
    <h4>感染部位选择</h4>
    <div class="form-group">
      <label>主要感染部位</label>
      <div class="site-grid">
        <button v-for="site in VALID_SITES" :key="site.code" class="site-btn"
          :class="{ active: selectedSite === site.code }" @click="selectPrimary(site.code)">{{ site.label }}</button>
      </div>
    </div>
    <div class="form-group">
      <label>证据类型</label>
      <div class="evidence-grid">
        <button v-for="ev in VALID_EVIDENCE" :key="ev.code" class="evidence-btn"
          :class="{ active: selectedEvidence === ev.code }" @click="selectedEvidence = ev.code">{{ ev.label }}</button>
      </div>
    </div>
    <div class="form-group">
      <label>次要感染部位（可选）</label>
      <div class="site-grid">
        <button v-for="site in VALID_SITES" :key="'sec-' + site.code" class="site-btn secondary"
          :class="{ active: secondarySites.includes(site.code) }" :disabled="site.code === selectedSite"
          @click="toggleSecondary(site.code)">{{ site.label }}</button>
      </div>
    </div>
    <div class="form-group">
      <label>确认人</label>
      <input v-model="confirmedBy" type="text" placeholder="必填" />
    </div>
    <div class="form-group">
      <label>证据说明</label>
      <textarea v-model="notes" rows="2" placeholder="可选"></textarea>
    </div>
    <p v-if="message" class="msg">{{ message }}</p>
    <div class="actions">
      <button class="btn-save" @click="handleSave" :disabled="!selectedSite || !selectedEvidence || !confirmedBy.trim() || saving">保存</button>
      <button class="btn-cancel" @click="$emit('cancel')">取消</button>
    </div>
    <div class="history" v-if="existing">
      <h4>当前记录</h4>
      <div class="history-item">
        <span class="site">{{ labelOf(existing.primary_site) }}</span>
        <span class="evidence" v-if="existing.evidence_type">({{ evidenceLabel(existing.evidence_type) }})</span>
        <span class="time">{{ formatTime(existing.confirmed_at) }} {{ existing.confirmed_by || '' }}</span>
        <button class="btn-delete" @click="handleDelete" :disabled="!existing.id">撤销</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue';
import { fetchInfectionSite, addInfectionSite, removeInfectionSite } from '../api/index.js';

// 与后端 config/infection_sites.py 同一份取值表（code 落库，label 显示）
const VALID_SITES = [
  { code: 'lung', label: '肺部' }, { code: 'abdomen', label: '腹腔' },
  { code: 'urinary', label: '泌尿道' }, { code: 'bloodstream_catheter', label: '血流（导管相关）' },
  { code: 'bloodstream_non_catheter', label: '血流（非导管）' }, { code: 'skin_soft_tissue', label: '皮肤软组织' },
  { code: 'cns', label: '中枢神经' }, { code: 'bone_joint', label: '骨与关节' },
  { code: 'surgical_site', label: '手术切口' }, { code: 'other', label: '其他' },
  { code: 'unknown', label: '不明确' },
];
const VALID_EVIDENCE = [
  { code: 'diagnosis', label: '诊断' }, { code: 'imaging', label: '影像' },
  { code: 'microbiology', label: '微生物' }, { code: 'clinical', label: '临床' },
];
const props = defineProps({
  pid: { type: String, required: true },
  exclusionKey: { type: String, default: '' },
  period: { type: String, default: '' },
  patientName: { type: String, default: '' },
});
const emit = defineEmits(['save', 'cancel', 'delete']);
const selectedSite = ref('');
const selectedEvidence = ref('');
const secondarySites = ref([]);
const notes = ref('');
const confirmedBy = ref('');
const existing = ref(null);
const message = ref('');
const saving = ref(false);

function labelOf(code) { return VALID_SITES.find(s => s.code === code)?.label || code || ''; }
function evidenceLabel(code) { return VALID_EVIDENCE.find(s => s.code === code)?.label || code || ''; }
function selectPrimary(code) {
  selectedSite.value = code;
  secondarySites.value = secondarySites.value.filter(c => c !== code);
}
function toggleSecondary(code) {
  if (code === selectedSite.value) return;
  const idx = secondarySites.value.indexOf(code);
  if (idx >= 0) secondarySites.value.splice(idx, 1); else secondarySites.value.push(code);
}
async function loadExisting() {
  if (!props.exclusionKey) return;
  try {
    const res = await fetchInfectionSite(props.exclusionKey);
    existing.value = res?.record || null;
    if (existing.value) {
      selectedSite.value = existing.value.primary_site || '';
      selectedEvidence.value = existing.value.evidence_type || '';
      secondarySites.value = existing.value.secondary_sites || [];
      notes.value = existing.value.evidence_text || '';
      confirmedBy.value = existing.value.confirmed_by || '';
    }
  } catch (e) { message.value = '加载已有记录失败'; }
}
async function handleSave() {
  if (!props.exclusionKey) { message.value = '缺少病例标识，无法保存'; return; }
  saving.value = true; message.value = '';
  try {
    const res = await addInfectionSite({
      exclusion_key: props.exclusionKey, pid: props.pid, period: props.period,
      patient_name: props.patientName, primary_site: selectedSite.value,
      secondary_sites: secondarySites.value, evidence_type: selectedEvidence.value,
      evidence_text: notes.value, confirmed_by: confirmedBy.value.trim(),
    });
    if (res?.ok) { message.value = '已保存'; await loadExisting(); emit('save', res); }
    else message.value = res?.detail || res?.error || '保存失败';
  } catch (e) { message.value = '保存失败'; }
  saving.value = false;
}
async function handleDelete() {
  if (!existing.value?.id) return;
  try {
    const res = await removeInfectionSite(existing.value.id, confirmedBy.value.trim() || 'system');
    if (res?.ok) { existing.value = null; message.value = '已撤销'; emit('delete'); }
    else message.value = res?.detail || res?.error || '撤销失败';
  } catch (e) { message.value = '撤销失败'; }
}
function formatTime(t) { return t ? new Date(t).toLocaleString('zh-CN') : ''; }
onMounted(loadExisting);
</script>

<style scoped>
.infection-site-selector {
  padding: 16px;
}

h4 {
  margin: 0 0 12px;
  font-size: 14px;
  font-weight: 600;
  color: #374151;
}

.form-group {
  margin-bottom: 16px;
}

.form-group label {
  display: block;
  margin-bottom: 6px;
  font-size: 13px;
  font-weight: 500;
  color: #4b5563;
}

.site-grid,
.evidence-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.site-btn,
.evidence-btn {
  padding: 6px 12px;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  background: white;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s;
}

.site-btn:hover,
.evidence-btn:hover {
  border-color: #3b82f6;
  background: #eff6ff;
}

.site-btn.active,
.evidence-btn.active {
  border-color: #3b82f6;
  background: #3b82f6;
  color: white;
}

.site-btn.secondary.active {
  background: #10b981;
  border-color: #10b981;
}

textarea {
  width: 100%;
  padding: 8px;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  font-size: 13px;
  resize: vertical;
}

.actions {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}

.btn-save {
  padding: 8px 16px;
  background: #3b82f6;
  color: white;
  border: none;
  border-radius: 6px;
  font-size: 13px;
  cursor: pointer;
}

.btn-save:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.btn-cancel {
  padding: 8px 16px;
  background: white;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  font-size: 13px;
  cursor: pointer;
}

.history {
  border-top: 1px solid #e5e7eb;
  padding-top: 12px;
}

.history-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px;
  background: #f9fafb;
  border-radius: 6px;
  margin-bottom: 6px;
  font-size: 13px;
}

.history-item .site {
  font-weight: 500;
}

.history-item .evidence {
  color: #6b7280;
}

.history-item .time {
  color: #9ca3af;
  font-size: 12px;
  margin-left: auto;
}

.btn-delete {
  padding: 4px 8px;
  background: #fee2e2;
  color: #991b1b;
  border: none;
  border-radius: 4px;
  font-size: 12px;
  cursor: pointer;
}
</style>
