import {originOf, permissionFor, sitePermissions} from "./address.js";
import {batchKey, pushBatch, pushClient, RETRYABLE} from "./protocol.js";
import * as source from "./source.js";

const DUE = "deveff-due";
const RETRY = "deveff-retry";
const FIVE_MINUTES = 5 * 60_000;
const INTENT_TTL = 10 * 60_000;
const local = chrome.storage.local;
const siteLoad = fetch(chrome.runtime.getURL("site.json")).then(response => response.json());
const stored = (key) => local.get(key).then(value => value[key]);
let mutation = Promise.resolve();
let sync = Promise.resolve();
let controller;
const queued = new Set();

function mutate(action) {
  const work = mutation.then(action);
  mutation = work.catch(() => {});
  return work;
}

function permission(origins) {
  return chrome.permissions.contains({origins});
}

async function commitAddress(intent, site) {
  const old = await stored("settings");
  const next = {origin: intent.origin, generation: crypto.randomUUID()};
  if (old?.origin === next.origin) {
    await local.remove("addressIntent");
    enqueue("tick", old.generation);
    return true;
  }
  controller?.abort();
  await local.set({settings: next, state: {}, addressIntent: null});
  await Promise.all([chrome.alarms.clear(DUE), chrome.alarms.clear(RETRY)]);
  enqueue("tick", next.generation);
  if (old && !sitePermissions(next.origin, site).includes(permissionFor(old.origin))) {
    await chrome.permissions.remove({origins: [permissionFor(old.origin)]});
  }
  return true;
}

function reconcileAddress(id, decision) {
  return mutate(async () => {
    const intent = await stored("addressIntent");
    if (!intent || (id && intent.id !== id)) return false;
    if (decision === false || Date.now() - intent.created > INTENT_TTL) {
      await local.remove("addressIntent");
      return false;
    }
    if (await permission(intent.origins)) return commitAddress(intent, await siteLoad);
    return false;
  });
}

async function stageAddress(id, address) {
  const site = await siteLoad;
  const origin = originOf(address);
  await mutate(async () => {
    await local.set({addressIntent: {id, origin, origins: sitePermissions(origin, site),
      created: Date.now()}});
  });
  // The native prompt may have completed while the intent was being written.
  return reconcileAddress(id);
}

function forSettings(settings, action) {
  return mutate(async () => {
    if ((await stored("settings"))?.generation !== settings.generation) {
      throw Error("SETTINGS_CHANGED");
    }
    return action((await stored("state")) ?? {});
  });
}

async function update(settings, patch) {
  return forSettings(settings, state => local.set({state: {...state, ...patch}}));
}

function enqueue(trigger, generation) {
  const key = trigger + ":" + (generation || "");
  if (queued.has(key)) return false;
  queued.add(key);
  sync = sync.then(async () => {
    // The running tick can have one waiting tick, including a one-shot due alarm.
    if (trigger === "tick") queued.delete(key);
    try {
      await run(trigger, generation);
    } finally {
      if (trigger !== "tick") queued.delete(key);
    }
  }).catch(() => {});
  return true;
}

async function setAlarm(name, time) {
  await chrome.alarms.create(name, {when: Math.max(time + 500, Date.now() + 1000)});
}

async function restoreAlarms() {
  await mutate(async () => {
    const {settings, state} = await local.get(["settings", "state"]);
    if (!settings || !await permission([permissionFor(settings.origin)])) return;
    for (const [name, time] of [[DUE, Date.parse(state?.nextDue)], [RETRY, state?.retryAt]]) {
      if (Number.isFinite(time) && !await chrome.alarms.get(name)) await setAlarm(name, time);
    }
  });
}

async function refreshContext(settings, site, client, pending) {
  const context = await client.context(site.scope_id, pending);
  if (!context.include_completed || context.project_id !== site.project_id) {
    throw Error("SOURCE_CONFIG_INVALID");
  }
  await forSettings(settings, async state => {
    await setAlarm(DUE, Date.parse(context.next_due_at));
    await local.set({state: {...state, nextDue: context.next_due_at, due: context.due_at,
      dueReceived: Boolean(context.receipt), lastAttempt: context.latest_run,
      lastSuccess: context.last_success}});
  });
  return context;
}

async function run(trigger, generation) {
  const settings = await stored("settings");
  if (!settings || (generation && generation !== settings.generation)) return;
  const guard = async () => {
    if ((await stored("settings"))?.generation !== settings.generation) throw Error("SETTINGS_CHANGED");
    if (!await permission([permissionFor(settings.origin)])) throw Error("WORKBENCH_PERMISSION_REQUIRED");
  };
  const site = await siteLoad;
  controller = new AbortController();
  const client = pushClient(settings.origin, controller.signal, guard);
  let needsRetry = false;
  try {
    if (!site) throw Error("SOURCE_CONFIG_INVALID");
    await guard();
    const state = await forSettings(settings, state => state);
    let pending = state.manual ?? state.scheduled;
    let context = await refreshContext(settings, site, client, pending);
    if (state.manual && (state.manual.account !== context.account_id || context.pending_receipt)) {
      await update(settings, {manual: null});
    }
    if (state.scheduled && (state.scheduled.account !== context.account_id
      || state.scheduled.batch.due_at !== context.due_at || context.receipt)) {
      await update(settings, {scheduled: null});
    }
    if (pending?.account !== context.account_id || context.pending_receipt) pending = null;
    await update(settings, {phase: "ready", code: null});

    const manual = trigger === "manual";
    if (manual || pending?.batch.manual_id) {
      const batch = pending?.batch.manual_id ? pending.batch : {manual_id: crypto.randomUUID()};
      const result = await execute(settings, site, client, context, batch, guard);
      needsRetry = result.retry;
      // A manual receipt never consumes the scheduled slot.
      if (manual) {
        needsRetry ||= Boolean(context.due_at && !context.receipt);
        return;
      }
      context = await refreshContext(settings, site, client);
    }
    if (context.due_at && !context.receipt) {
      const batch = {due_at: context.due_at};
      const blocked = await forSettings(settings, state => state.blockedDue);
      if (blocked !== batchKey(batch)) {
        const result = await execute(settings, site, client, context, batch, guard);
        needsRetry ||= result.retry;
      }
    }
  } catch (error) {
    if (error.message === "SETTINGS_CHANGED") return;
    needsRetry ||= RETRYABLE.has(error.message);
    await update(settings, {phase: "problem", code: error.message}).catch(() => {});
  } finally {
    controller = undefined;
    await forSettings(settings, async state => {
      const retryAt = needsRetry ? Date.now() + FIVE_MINUTES : null;
      if (retryAt) await setAlarm(RETRY, retryAt);
      else await chrome.alarms.clear(RETRY);
      await local.set({state: {...state, retryAt}});
    }).catch(() => {});
  }
}

async function execute(settings, site, client, context, batch, guard) {
  const pendingSlot = batch.due_at ? "scheduled" : "manual";
  await update(settings, {phase: "running", code: null,
    [pendingSlot]: {batch, account: context.account_id}});
  let receipt;
  let issue = null;
  let uncertain = false;
  try {
    receipt = await pushBatch(client, source, site, context, batch, guard);
    issue = receipt.error_code;
    if (receipt.ignored) {
      // A concurrent client or a new slot may have advanced the server. Always re-read.
      uncertain = true;
      issue = "STALE_BATCH";
    }
  } catch (error) {
    if (error.message === "SETTINGS_CHANGED") throw error;
    issue = error.message;
    uncertain = ["NETWORK_ERROR", "STALE_BATCH", "WORKBENCH_AUTH_REQUIRED"].includes(issue);
    if (error.runId) {
      // The failed submission already has a server record. Read its exact time
      // without resubmitting the batch or reporting the failure again.
      const refreshed = await refreshContext(settings, site, client).catch(() => null);
      const latest = refreshed?.latest_run;
      receipt = latest?.run_id === error.runId ? latest
        : {run_id: error.runId, status: "failed", error_code: issue};
    }
  }
  const retry = RETRYABLE.has(issue);
  await forSettings(settings, async state => {
    const patch = {phase: issue ? "problem" : "ready", code: issue || null,
      [pendingSlot]: uncertain || retry ? state[pendingSlot] : null};
    if (receipt?.run_id) {
      if (receipt.run_id >= (state.lastAttempt?.run_id ?? 0)) patch.lastAttempt = receipt;
      if (receipt.status === "success" && receipt.run_id >= (state.lastSuccess?.run_id ?? 0)) {
        patch.lastSuccess = receipt;
      }
      if (!issue && batch.due_at && batch.due_at === state.due
        && ["success", "partial"].includes(receipt.status)) patch.dueReceived = true;
    }
    if (batch.due_at && !retry) patch.blockedDue = batchKey(batch);
    await local.set({state: {...state, ...patch}});
  });
  return {retry};
}

async function dispatch(message) {
  switch (message.type) {
    case "stage":
      return {saved: await stageAddress(message.id, message.address)};
    case "permission":
      return {saved: await reconcileAddress(message.id, message.granted)};
    case "view": {
      // Also completes an approved save after a worker restart.
      await reconcileAddress();
      const {settings, state = {}} = await local.get(["settings", "state"]);
      return {settings, state, site: (await siteLoad)?.origin};
    }
    case "open": {
      const settings = await stored("settings");
      if (!settings) return {code: "ADDRESS_REQUIRED"};
      await chrome.tabs.create({url: settings.origin + "/", active: true});
      return {};
    }
    case "manual": {
      const settings = await stored("settings");
      if (!settings) return {code: "ADDRESS_REQUIRED"};
      return {queued: enqueue("manual", settings.generation)};
    }
    default:
      return {code: "REQUEST_INVALID"};
  }
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL("popup.html")) return;
  dispatch(message).then(respond, () => respond({code: "ADDRESS_INVALID"}));
  return true;
});

chrome.permissions.onAdded.addListener(() => void reconcileAddress().catch(() => {}));
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === DUE || alarm.name === RETRY) enqueue("tick");
});
function startup() {
  void reconcileAddress().then(() => enqueue("tick")).catch(() => {});
}
chrome.runtime.onInstalled.addListener(startup);
chrome.runtime.onStartup.addListener(startup);
void restoreAlarms().catch(() => {});
