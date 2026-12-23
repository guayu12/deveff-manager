import {activityProjector, listProjector} from "./projection.js";

const PUSH = "/api/v1/sync/push";
const REPORTABLE = new Set([
  "SHENBING_AUTH_REQUIRED", "LIST_FETCH_FAILED", "EMPTY_LIST", "INCOMPLETE_LIST",
  "PROJECT_MISMATCH", "PROJECT_COLLISION", "DUPLICATE_ITEM", "INVALID_LIST_ROW",
  "ACTIVITY_OWNERSHIP_MISMATCH", "ACTIVITY_RESULTS_MISMATCH",
]);
export const RETRYABLE = new Set([
  "SHENBING_AUTH_REQUIRED", "WORKBENCH_AUTH_REQUIRED", "NETWORK_ERROR",
  "LIST_FETCH_FAILED", "INCOMPLETE_LIST", "STALE_BATCH",
]);

export class PushError extends Error {
  constructor(code, runId) {
    super(code);
    this.runId = runId;
  }
}

export const batchKey = batch => batch.due_at ? "scheduled/" + batch.due_at
  : "manual/" + batch.manual_id;

function checkResponse(status, body) {
  if (status === 401) throw new PushError("WORKBENCH_AUTH_REQUIRED");
  if (status === 403) {
    throw new PushError(body?.detail?.code === "PUSH_ORIGIN_DENIED"
      ? "PUSH_ORIGIN_DENIED" : "MANAGER_REQUIRED");
  }
  if (status >= 500) throw new PushError("NETWORK_ERROR");
  if (status === 422 && Array.isArray(body?.detail)) throw new PushError("REQUEST_INVALID");
  if (status >= 400) throw new PushError(body?.detail?.code || "PUSH_ERROR", body?.detail?.run_id);
  if (!body || typeof body !== "object") throw new PushError("PUSH_ERROR");
  return body;
}

export function pushClient(origin, signal, guard, fetcher = fetch) {
  async function request(path, payload) {
    await guard();
    let response;
    let body;
    try {
      response = await fetcher(origin + PUSH + path, {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
        credentials: "include", redirect: "manual", cache: "no-store",
        signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
      });
      if (response.type === "opaqueredirect" || response.redirected) throw Error("redirect");
      body = await response.json().catch(() => null);
    } catch {
      await guard();
      throw new PushError("NETWORK_ERROR");
    }
    await guard();
    return checkResponse(response.status, body);
  }
  return {
    context(scope, pending) {
      const payload = {scope_id: scope};
      if (pending) payload.pending_key = batchKey(pending.batch);
      return request("/context", payload);
    },
    plan: payload => request("/activity-plan", payload),
    submit: payload => request("", payload),
  };
}

export async function pushBatch(client, source, site, context, batch, guard) {
  const envelope = {scope_id: site.scope_id, base_rev: context.base_rev, batch};
  if (batch.manual_id) envelope.expected_account_id = context.account_id;
  const report = code => client.submit({...envelope, error_code: code});
  let session;
  try {
    let listPages;
    let plan;
    try {
      session = await source.openSource(site, guard);
      listPages = await source.fetchPages(session, site.list, listProjector(context.field_keys),
        site.list.max_pages, guard);
      plan = await client.plan({...envelope, list_pages: listPages});
    } catch (error) {
      if (!REPORTABLE.has(error.message)) throw error;
      return await report(error.message);
    }
    const activities = [];
    const projectActivity = activityProjector(context.field_keys);
    for (const target of plan.targets) {
      let pages;
      try {
        pages = await source.fetchPages(session, site.activity, projectActivity,
          plan.activity_max_pages, guard, target);
      } catch (error) {
        if (error.message === "SHENBING_AUTH_REQUIRED") return await report(error.message);
        if (!["LIST_FETCH_FAILED", "INCOMPLETE_LIST"].includes(error.message)) throw error;
        activities.push({...target, pages: [], error_code: "ACTIVITY_FETCH_FAILED"});
        continue;
      }
      activities.push({...target, pages});
    }
    return await client.submit({...envelope, list_pages: listPages, activities});
  } finally {
    await source.closeSource(session);
  }
}
