import type {
  BadCaseReason,
  DefectSeverity,
  DefectStageFound,
  DifficultyBucket,
  ReworkTagCode,
  StageName,
} from '../../api/types';

export const NO_SAMPLE = '样本不足';
export const NO_DATA = '暂无数据';
export const NO_PROD_DEPLOYMENTS = '待登记生产部署记录';

export const SEVERITIES: DefectSeverity[] = ['P0', 'P1', 'P2', 'P3'];
export const TAG_CODES: ReworkTagCode[] = ['cross_test', 'code_review', 'uat_test', 'uat_acceptance'];

export const TAG_LABELS: Record<ReworkTagCode, string> = {
  cross_test: '交叉测试',
  code_review: '代码评审',
  uat_test: 'UAT测试',
  uat_acceptance: 'UAT验收',
};

export const STAGE_LABELS: Record<StageName, string> = {
  new: '新建',
  tech_review: '技术方案评审中',
  development: '研发中',
  uat_test: 'UAT测试中',
  uat_acceptance: 'UAT验收中',
  completed: '完成',
};

export const REASON_LABELS: Record<BadCaseReason, string> = {
  multi_reopen: '多次打回',
  multi_rework_tags: '返工标签≥2',
  prod_escape: '线上逃逸缺陷',
  hotfix: '热修关联',
};

export const DEFECT_STAGE_LABELS: Record<DefectStageFound, string> = {
  ...TAG_LABELS,
  prod_7d: '线上7天',
  prod_14d: '线上14天',
  prod_30d: '线上30天',
};

export const CREDIT_TYPE_LABELS: Record<string, string> = {
  defect_detection: '缺陷检出',
  uat_support: 'UAT 支持',
  code_review: '代码评审',
  cross_test: '交叉测试',
};

export const DIFFICULTY_LABELS: Record<DifficultyBucket, string> = {
  XS: 'XS', S: 'S', M: 'M', L: 'L', XL: 'XL', unassessed: '未评估',
};

export function formatPercent(value: number | null, empty = NO_SAMPLE): string {
  return value === null ? empty : `${(value * 100).toFixed(1)}%`;
}

export function formatNumber(value: number | null, digits = 1, empty = NO_SAMPLE): string {
  return value === null ? empty : String(Number(value.toFixed(digits)));
}

export function stageLabel(stage: string): string {
  return STAGE_LABELS[stage as StageName] ?? (stage || '未知');
}

export function creditTypeLabel(code: string): string {
  return CREDIT_TYPE_LABELS[code] ?? code;
}

export function issueNumber(externalId: string): string {
  return externalId.startsWith('#') ? externalId : `#${externalId}`;
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString('zh-CN', { hour12: false });
}

export function formatBeijing(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' });
}
