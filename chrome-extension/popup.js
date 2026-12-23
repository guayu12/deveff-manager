import {originOf, sitePermissions} from "./address.js";

const get = id => document.getElementById(id);
const send = message => chrome.runtime.sendMessage(message);
const time = value => value ? new Date(value).toLocaleString("zh-CN", {timeZone: "Asia/Shanghai"})
  : "";
const statusLabels = {empty: "来源列表为空", failed: "失败", partial: "部分完成", success: "成功"};
const explanations = {
  ADDRESS_INVALID: "请输入 HTTP 或 HTTPS 服务地址，可带端口。",
  ADDRESS_REQUIRED: "请先保存服务端地址。",
  WORKBENCH_PERMISSION_REQUIRED: "工作台授权已撤销，请重新保存地址。",
  SOURCE_PERMISSION_REQUIRED: "缺少神兵站点授权，请重新保存地址。",
  SOURCE_CONFIG_INVALID: "请核对安装配置与工作台项目。",
  WORKBENCH_AUTH_REQUIRED: "请打开看板并登录工作台。",
  PUSH_ACCOUNT_CHANGED: "工作台账号已切换，请重新发起手动同步。",
  MANAGER_REQUIRED: "同步需要工作台管理员权限。",
  PUSH_ORIGIN_DENIED: "工作台拒绝此扩展来源，请核对安装版本。",
  SHENBING_AUTH_REQUIRED: "请登录神兵后再同步。",
  NETWORK_ERROR: "无法连接，约五分钟后再检查。",
  LIST_FETCH_FAILED: "列表读取中断，约五分钟后重试。",
  INCOMPLETE_LIST: "列表不完整，约五分钟后重试。",
  STALE_BATCH: "批次已过期，将重新检查。",
  EMPTY_LIST: "来源列表为空。",
  REQUEST_INVALID: "请求结构错误，请检查扩展版本或配置。",
  SCOPE_MISMATCH: "请核对服务端和扩展配置的作用域。",
  PROJECT_MISMATCH: "列表包含其他项目的条目。",
  PROJECT_COLLISION: "可见单号与其他项目冲突。",
  DUPLICATE_ITEM: "列表中存在重复单号。",
  INVALID_LIST_ROW: "列表中存在无效的业务字段。",
  ACTIVITY_OWNERSHIP_MISMATCH: "动态记录与目标条目不一致。",
  ACTIVITY_RESULTS_MISMATCH: "动态结果与服务端计划不一致。",
  FULL_PROJECT_SCOPE_FILTERED: "来源请求包含限制全量范围的过滤条件。",
  FULL_PROJECT_SCOPE_UNCONFIRMED: "服务端配置尚未确认全项目范围。",
  INCLUDE_COMPLETED_REQUIRED: "来源请求需要包含已完成条目。",
  PUSH_NOT_CONFIGURED: "工作台尚未配置神兵推送。",
  SELECTOR_CONFIG_INVALID: "请检查工作台的神兵配置。",

};
const reason = code => explanations[code] || (code ? "请核对服务端配置及同步记录。" : "");

let siteOrigin;
let grantedOrigins = [];
let notice = "";
let saving = false;
let waiting = false;
let edited = false;

function describe(attempt) {
  if (!attempt) return "暂无";
  const counts = [attempt.total_fetched === undefined ? "" : `${attempt.total_fetched} 条`,
    attempt.unmapped_count ? `${attempt.unmapped_count} 条阶段待核` : "",
    attempt.activity_failed_count ? `${attempt.activity_failed_count} 条动态待补采` : ""];
  return [statusLabels[attempt.status], time(attempt.finished_at ?? attempt.started_at),
    ...counts, reason(attempt.error_code)].filter(Boolean).join(" · ");
}

async function refresh() {
  const [{settings, state, site}, {origins}] = await Promise.all([
    send({type: "view"}), chrome.permissions.getAll(),
  ]);
  siteOrigin = site;
  grantedOrigins = origins ?? [];
  if (!edited) get("address").value = settings?.origin ?? "";
  get("configState").textContent = notice || (settings ? "已保存 " + settings.origin : "尚未保存");
  get("sync").disabled = !settings || waiting || state.phase === "running";
  const duePending = state.due && !state.dueReceived ? time(state.due) + " 定时批次尚未收到" : "";
  const progress = state.phase === "running" ? "同步中…"
    : state.phase === "problem" ? reason(state.code)
    : state.phase === "ready" && !duePending ? "已连接工作台" : "";
  get("syncState").textContent = [progress, duePending].filter(Boolean).join(" · ");
  get("lastAttempt").textContent = describe(state.lastAttempt);
  get("lastSuccess").textContent = describe(state.lastSuccess);
  get("nextDue").textContent = time(state.nextDue) || "待连接";
}

function show(code) {
  notice = reason(code);
  get("configState").textContent = notice;
}

function isGranted(originPattern) {
  const [scheme, host] = originPattern.split("://");
  return grantedOrigins.some(grant => {
    if (grant === "<all_urls>") return true;
    const [grantedScheme, grantedHost] = grant.split("://");
    if (!grantedHost || (grantedScheme !== scheme && grantedScheme !== "*")) return false;
    return grantedHost === host || grantedHost === "*/*"
      || (grantedHost.startsWith("*.") &&
          (host === grantedHost.slice(2) || host.endsWith(grantedHost.slice(1))));
  });
}

get("address").addEventListener("input", () => { edited = true; notice = ""; });
document.querySelector("form").addEventListener("submit", async event => {
  event.preventDefault();
  if (saving) return;
  let origin;
  try {
    origin = originOf(get("address").value);
  } catch {
    show("ADDRESS_INVALID");
    return;
  }
  saving = true;
  get("save").disabled = true;
  const id = crypto.randomUUID();
  // Send the intent before calling the native prompt in the same click. The worker
  // finalizes from permissions.onAdded even if Chrome dismisses this document.
  const intent = send({type: "stage", id, address: origin});
  const origins = sitePermissions(origin, siteOrigin ? {origin: siteOrigin} : null);
  try {
    let saved;
    if (origins.every(isGranted)) {
      const stage = await intent;
      saved = stage.saved || (await chrome.permissions.contains({origins})
        && (await send({type: "view"})).settings?.origin === origin);
    } else {
      // Use the cached grants to decide synchronously and keep the click gesture.
      const answer = chrome.permissions.request({origins}).catch(() => false);
      const [stage, granted] = await Promise.all([intent, answer]);
      const result = await send({type: "permission", id, granted});
      saved = stage.saved || result.saved || granted;
    }
    if (saved) {
      notice = "";
      edited = false;
    } else {
      notice = "未获得授权，原地址已保留。";
    }
    await refresh();
  } finally {
    saving = false;
    get("save").disabled = false;
  }
});

get("save").disabled = true;
get("open").addEventListener("click", async () => {
  const result = await send({type: "open"});
  if (result.code) show(result.code);
});
get("sync").addEventListener("click", async () => {
  waiting = true;
  get("sync").disabled = true;
  const result = await send({type: "manual"});
  if (result.code) show(result.code);
  waiting = false;
  await refresh();
});
chrome.storage.onChanged.addListener(() => void refresh());
chrome.permissions.onAdded.addListener(() => void refresh());
chrome.permissions.onRemoved.addListener(() => void refresh());
void refresh().then(() => { get("save").disabled = false; });
