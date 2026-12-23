import {permissionFor} from "./address.js";
import {getPath} from "./projection.js";

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

export async function openSource(site, guard) {
  const origin = site.origin;
  if (!await chrome.permissions.contains({origins: [permissionFor(origin)]})) {
    throw Error("SOURCE_PERMISSION_REQUIRED");
  }
  await guard();
  const entry = new URL(site.entry, origin);
  const matches = await chrome.tabs.query({url: permissionFor(origin), status: "complete"});
  const existing = matches.find(tab => tab.url && new URL(tab.url).origin === origin
    && new URL(tab.url).pathname === entry.pathname && new URL(tab.url).search === entry.search);
  if (existing) return {origin, tabId: existing.id};
  const opened = await chrome.tabs.create({url: entry.href, active: false});
  try {
    for (let attempt = 0; attempt < 40; attempt += 1) {
      await guard();
      const tab = await chrome.tabs.get(opened.id);
      if (tab.status === "complete") {
        if (!tab.url || new URL(tab.url).origin !== origin) throw Error("SHENBING_AUTH_REQUIRED");
        return {origin, tabId: opened.id, opened: opened.id};
      }
      await pause(300);
    }
    throw Error("LIST_FETCH_FAILED");
  } catch (error) {
    await closeSource({opened: opened.id});
    throw error;
  }
}

export async function closeSource(session) {
  if (session?.opened !== undefined) await chrome.tabs.remove(session.opened).catch(() => {});
}

// Runs in the authorized source tab. Authentication responses never leave the tab.
async function requestPage(origin, config, path, params) {
  const url = new URL(path, origin);
  if (location.origin !== origin || url.origin !== origin || url.username || url.password) {
    return {code: "SHENBING_AUTH_REQUIRED"};
  }
  const headers = config.xhr_header ? {"X-Requested-With": "XMLHttpRequest"} : {};
  const options = {method: config.method, headers, credentials: "include", redirect: "manual",
    cache: "no-store", signal: AbortSignal.timeout(15000)};
  const encoded = new URLSearchParams(Object.entries(params).map(([key, value]) => [
    key, typeof value === "object" ? JSON.stringify(value) : String(value),
  ]));
  if (config.method === "GET") {
    for (const [key, value] of encoded) url.searchParams.set(key, value);
  } else if (config.content_type === "json") {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(params);
  } else {
    headers["Content-Type"] = "application/x-www-form-urlencoded;charset=UTF-8";
    options.body = encoded;
  }
  const response = await fetch(url, options);
  if (response.type === "opaqueredirect" || [401, 403].includes(response.status)) {
    return {code: "SHENBING_AUTH_REQUIRED"};
  }
  if (!response.ok) return {code: "LIST_FETCH_FAILED"};
  if ((response.headers.get("content-type") || "").includes("text/html")) {
    return {code: "SHENBING_AUTH_REQUIRED"};
  }
  const raw = await response.text();
  if (raw.trimStart().startsWith("<")) return {code: "SHENBING_AUTH_REQUIRED"};
  try {
    return {data: JSON.parse(raw)};
  } catch {
    return {code: "LIST_FETCH_FAILED"};
  }
}

function substitute(value, target, encode = false) {
  if (!target) return value;
  if (Array.isArray(value)) return value.map(item => substitute(item, target));
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, substitute(item, target)]));
  }
  if (typeof value !== "string") return value;
  const format = item => encode ? encodeURIComponent(item) : item;
  return value.replaceAll("{source_internal_id}", format(target.source_internal_id))
    .replaceAll("{id}", format(target.source_internal_id))
    .replaceAll("{external_id}", format(target.external_id));
}

export async function fetchPages(session, config, project, limit, guard, target) {
  const pages = [];
  const size = config.page_size;
  for (let page = 1; page <= limit; page += 1) {
    await guard();
    const params = substitute(config.params, target);
    const requestParams = {...params};
    if (config.paginate) {
      requestParams[config.page_param] = page;
      requestParams[config.page_size_param] = size;
    }
    const path = substitute(config.path, target, true);
    const [injection] = await chrome.scripting.executeScript({
      target: {tabId: session.tabId}, func: requestPage,
      args: [session.origin, config, path, requestParams],
    }).catch(async () => {
      await guard();
      const tab = await chrome.tabs.get(session.tabId).catch(() => null);
      if (tab && (!tab.url || new URL(tab.url).origin !== session.origin)) {
        throw Error("SHENBING_AUTH_REQUIRED");
      }
      throw Error("LIST_FETCH_FAILED");
    });
    await guard();
    const result = injection?.result;
    if (!result || result.code) throw Error(result?.code || "LIST_FETCH_FAILED");
    const {data} = result;
    const rows = config.items_path ? getPath(data, config.items_path) : data;
    const total = getPath(data, config.total_path);
    if (!Array.isArray(rows) || rows.some(row => !row || typeof row !== "object" || Array.isArray(row))
      || !Number.isSafeInteger(total) || total < 0 || (page > 1 && total !== pages[0].total)
      || rows.length !== Math.min(size, Math.max(0, total - (page - 1) * size))) {
      throw Error("INCOMPLETE_LIST");
    }
    pages.push({page, page_size: size, total, rows: rows.map(project)});
    if (page * size >= total) return pages;
    if (!config.paginate) throw Error("INCOMPLETE_LIST");
  }
  if (target && pages.length) return pages;
  throw Error("INCOMPLETE_LIST");
}
